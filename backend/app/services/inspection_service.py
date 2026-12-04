
import csv
import secrets
from datetime import date, datetime, time, timedelta, timezone
from io import StringIO
from typing import Iterator

from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.models import (
    Inspection,
    InspectionReview,
    InspectionStatus,
    RuleResult,
    ReviewDecision,
    ReviewStatus,
    User,
    UserRole,
)
from app.services.audit_service import record_event


class InspectionNotFound(Exception):
    """Raised both when an inspection doesn't exist and when the user may not see it, so the
    API never reveals which inspection ids exist."""


class InspectionLocked(Exception):
    """Raised when an inspection is submitted or finalized and cannot be changed."""


def _new_inspection_number() -> str:
    return f"INS-{datetime.now(timezone.utc):%Y%m%d}-{secrets.token_hex(3).upper()}"


def create_inspection(db: Session, user: User, product_name: str | None) -> Inspection:
    for _attempt in range(5):
        inspection = Inspection(
            inspection_number=_new_inspection_number(),
            product_name=product_name,
            inspector_id=user.id,
        )
        db.add(inspection)
        try:
            db.flush()
            record_event(
                db,
                user_id=user.id,
                inspection_id=inspection.id,
                action="inspection.created",
                details={"inspection_number": inspection.inspection_number},
            )
            db.commit()
            return inspection
        except IntegrityError:
            db.rollback()

    raise RuntimeError("Could not generate a unique inspection number")


def get_accessible_inspection(
    db: Session, user: User, inspection_id: int
) -> Inspection:
    """Owners/Admins may access all records; Senior Officers see submitted records."""
    inspection = db.scalar(
        select(Inspection)
        .options(selectinload(Inspection.inspector))
        .where(Inspection.id == inspection_id)
    )

    if inspection is None:
        raise InspectionNotFound()

    if inspection.inspector_id == user.id or user.role == UserRole.ADMIN:
        return inspection

    if user.role == UserRole.SENIOR_OFFICER and inspection.review_status in (
        ReviewStatus.IN_REVIEW,
        ReviewStatus.REVIEWED,
    ):
        return inspection

    raise InspectionNotFound()


def get_editable_inspection(
    db: Session,
    user: User,
    inspection_id: int,
) -> Inspection:
    """Load an inspection that the current user may change."""
    inspection = get_accessible_inspection(db, user, inspection_id)

    if (
        inspection.inspector_id != user.id
        and user.role != UserRole.ADMIN
    ):
        raise InspectionNotFound()

    if inspection.review_status == ReviewStatus.IN_REVIEW:
        raise InspectionLocked()

    if inspection.review_status == ReviewStatus.REVIEWED:
        latest_decision = db.scalar(
            select(InspectionReview.decision)
            .where(InspectionReview.inspection_id == inspection.id)
            .order_by(
                InspectionReview.created_at.desc(),
                InspectionReview.id.desc(),
            )
            .limit(1)
        )
        if latest_decision != ReviewDecision.NEEDS_CORRECTION:
            raise InspectionLocked()

        # Older records marked every review as REVIEWED. Allow the owner to
        # resume only when the latest recorded decision explicitly requested it.
        inspection.review_status = ReviewStatus.NOT_REVIEWED
        inspection.status = InspectionStatus.IMAGE_UPLOADED
        inspection.overall_result = None
        db.execute(
            delete(RuleResult).where(
                RuleResult.inspection_id == inspection.id
            )
        )
        db.commit()

    return inspection


def _inspection_filters(
    user: User,
    *,
    search: str | None,
    status: str | None,
    inspection_date: date | None,
):
    filters = []
    if user.role == UserRole.ADMIN:
        pass
    elif user.role == UserRole.SENIOR_OFFICER:
        filters.append(
            Inspection.review_status.in_(
                (ReviewStatus.IN_REVIEW, ReviewStatus.REVIEWED)
            )
        )
    else:
        filters.append(Inspection.inspector_id == user.id)

    if search and search.strip():
        search_term = f"%{search.strip()}%"
        filters.append(
            or_(
                Inspection.inspection_number.ilike(search_term),
                Inspection.product_name.ilike(search_term),
            )
        )

    if status:
        filters.append(Inspection.status == status)

    if inspection_date:
        start = datetime.combine(
            inspection_date,
            time.min,
            tzinfo=timezone.utc,
        )
        filters.extend(
            (
                Inspection.inspection_date >= start,
                Inspection.inspection_date < start + timedelta(days=1),
            )
        )

    return filters


def list_inspections(
    db: Session,
    user: User,
    skip: int = 0,
    limit: int = 20,
    search: str | None = None,
    status: str | None = None,
    inspection_date: date | None = None,
) -> list[Inspection]:
    filters = _inspection_filters(
        user,
        search=search,
        status=status,
        inspection_date=inspection_date,
    )
    statement = (
        select(Inspection)
        .options(selectinload(Inspection.inspector))
        .where(*filters)
        .order_by(Inspection.inspection_date.desc(), Inspection.id.desc())
        .offset(skip)
        .limit(limit)
    )

    return list(db.scalars(statement).all())


def count_inspections(
    db: Session,
    user: User,
    *,
    search: str | None = None,
    status: str | None = None,
    inspection_date: date | None = None,
) -> int:
    filters = _inspection_filters(
        user,
        search=search,
        status=status,
        inspection_date=inspection_date,
    )
    return db.scalar(
        select(func.count(Inspection.id)).where(*filters)
    ) or 0


def _csv_line(values: list[object]) -> str:
    buffer = StringIO()
    csv.writer(buffer, lineterminator="\r\n").writerow(values)
    return buffer.getvalue()


def iter_inspection_csv(
    db: Session,
    user: User,
    *,
    search: str | None = None,
    status: str | None = None,
    inspection_date: date | None = None,
) -> Iterator[str]:
    """Stream authorized, filtered inspection rows without loading all rows."""
    filters = _inspection_filters(
        user,
        search=search,
        status=status,
        inspection_date=inspection_date,
    )
    statement = (
        select(Inspection)
        .where(*filters)
        .order_by(Inspection.inspection_date.desc(), Inspection.id.desc())
        .execution_options(yield_per=100)
    )

    yield _csv_line(
        [
            "InspectionID",
            "ProductName",
            "InspectorID",
            "InspectionDate",
            "InspectionStatus",
            "ReviewStatus",
            "OverallResult",
        ]
    )
    for inspection in db.scalars(statement):
        yield _csv_line(
            [
                inspection.inspection_number,
                inspection.product_name or "Unnamed product",
                inspection.inspector_id,
                inspection.inspection_date,
                inspection.status.value,
                inspection.review_status.value,
                inspection.overall_result.value if inspection.overall_result else "Not evaluated",
            ]
        )
