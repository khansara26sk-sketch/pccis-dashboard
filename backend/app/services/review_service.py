
"""Business logic for inspection reviews."""

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.models import (
    ExtractedField,
    ImageEvidence,
    Inspection,
    InspectionReview,
    InspectionStatus,
    OCRStatus,
    PreprocessingStatus,
    RuleResult,
    ReviewDecision,
    ReviewStatus,
    User,
    UserRole,
)
from app.services.audit_service import record_event


class ReviewInspectionNotFound(Exception):
    """Raised when an inspection does not exist."""


class ReviewPermissionError(Exception):
    """Raised when a user is not allowed to review an inspection."""


class ReviewStateConflict(Exception):
    """Raised when a submission or review is not valid for the current state."""


def _require_current_screening_and_evidence(
    db: Session,
    inspection: Inspection,
) -> None:
    if inspection.status != InspectionStatus.ANALYZED or not db.scalar(
        select(RuleResult.id)
        .where(RuleResult.inspection_id == inspection.id)
        .limit(1)
    ):
        raise ReviewStateConflict(
            "Run compliance screening after the latest inspection changes."
        )

    evidence = list(
        db.scalars(
            select(ImageEvidence).where(
                ImageEvidence.inspection_id == inspection.id
            )
        )
    )
    if not evidence:
        raise ReviewStateConflict(
            "Attach at least one evidence image before submission."
        )

    if any(
        item.preprocessing_status != PreprocessingStatus.COMPLETED
        or item.ocr_status != OCRStatus.COMPLETED
        for item in evidence
    ):
        raise ReviewStateConflict(
            "All evidence must finish preprocessing and OCR before submission."
        )

    evidence_ids = {item.id for item in evidence}
    ocr_text_fields = db.scalars(
        select(ExtractedField).where(
            ExtractedField.inspection_id == inspection.id,
            ExtractedField.evidence_id.in_(evidence_ids),
            ExtractedField.field_name == "ocr_text",
        )
    )
    completed_text_ids = {
        field.evidence_id
        for field in ocr_text_fields
        if isinstance(field.extracted_value, str)
        and field.extracted_value.strip()
    }
    if not evidence_ids.issubset(completed_text_ids):
        raise ReviewStateConflict(
            "Completed OCR text is missing for one or more evidence images."
        )


def submit_inspection_for_review(
    db: Session,
    *,
    inspection_id: int,
    submitter: User,
) -> Inspection:
    """Move an analyzed inspection into the officer review queue."""
    inspection = db.scalar(
        select(Inspection).where(Inspection.id == inspection_id)
    )

    if inspection is None:
        raise ReviewInspectionNotFound()

    if (
        submitter.role != UserRole.ADMIN
        and inspection.inspector_id != submitter.id
    ):
        raise ReviewPermissionError(
            "Only the inspection owner or an Admin may submit this inspection."
        )

    if inspection.review_status != ReviewStatus.NOT_REVIEWED:
        raise ReviewStateConflict(
            "This inspection is already submitted or finalized."
        )

    _require_current_screening_and_evidence(db, inspection)

    claimed = db.execute(
        update(Inspection)
        .where(
            Inspection.id == inspection.id,
            Inspection.review_status == ReviewStatus.NOT_REVIEWED,
            Inspection.status == InspectionStatus.ANALYZED,
        )
        .values(review_status=ReviewStatus.IN_REVIEW)
        .execution_options(synchronize_session="fetch")
    )

    if claimed.rowcount != 1:
        db.rollback()
        raise ReviewStateConflict(
            "This inspection was submitted by another request."
        )

    record_event(
        db,
        user_id=submitter.id,
        inspection_id=inspection.id,
        action="inspection.submitted_for_review",
        details={"review_status": ReviewStatus.IN_REVIEW.value},
    )
    db.commit()
    db.refresh(inspection)
    return inspection


def submit_review(
    db: Session,
    *,
    inspection_id: int,
    reviewer: User,
    decision: ReviewDecision,
    comments: str | None = None,
) -> InspectionReview:
    """Submit an authorized review and update inspection review status."""

    if reviewer.role not in (UserRole.SENIOR_OFFICER, UserRole.ADMIN):
        raise ReviewPermissionError("You are not authorized to submit reviews.")

    inspection = db.scalar(
        select(Inspection).where(Inspection.id == inspection_id)
    )

    if inspection is None:
        raise ReviewInspectionNotFound()

    if inspection.inspector_id == reviewer.id:
        raise ReviewPermissionError(
            "An inspector cannot review their own inspection."
        )

    if decision == ReviewDecision.APPROVED:
        _require_current_screening_and_evidence(db, inspection)

    next_status = (
        ReviewStatus.REVIEWED
        if decision == ReviewDecision.APPROVED
        else ReviewStatus.NOT_REVIEWED
    )
    transition_values = {"review_status": next_status}
    if decision == ReviewDecision.NEEDS_CORRECTION:
        transition_values.update(
            status=InspectionStatus.IMAGE_UPLOADED,
            overall_result=None,
        )
    claimed = db.execute(
        update(Inspection)
        .where(
            Inspection.id == inspection.id,
            Inspection.review_status == ReviewStatus.IN_REVIEW,
            Inspection.status == InspectionStatus.ANALYZED,
        )
        .values(**transition_values)
        .execution_options(synchronize_session="fetch")
    )

    if claimed.rowcount != 1:
        db.rollback()
        raise ReviewStateConflict(
            "This inspection is not awaiting review."
        )

    if decision == ReviewDecision.NEEDS_CORRECTION:
        db.execute(
            delete(RuleResult).where(
                RuleResult.inspection_id == inspection.id
            )
        )

    review = InspectionReview(
        inspection_id=inspection.id,
        reviewer_id=reviewer.id,
        decision=decision,
        comments=comments,
    )

    db.add(review)

    record_event(
        db,
        user_id=reviewer.id,
        inspection_id=inspection.id,
        action="inspection.review_submitted",
        details={
            "decision": decision.value,
            "comments": comments,
        },
    )

    db.commit()
    db.refresh(review)

    return review


def get_inspection_reviews(
    db: Session,
    *,
    inspection_id: int,
    user: User,
) -> list[InspectionReview]:
    """Return review history to the inspection owner, reviewer roles, or Admin."""

    inspection = db.scalar(
        select(Inspection).where(Inspection.id == inspection_id)
    )

    if inspection is None:
        raise ReviewInspectionNotFound()

    can_view = inspection.inspector_id == user.id or user.role == UserRole.ADMIN
    if (
        user.role == UserRole.SENIOR_OFFICER
        and inspection.review_status
        in (ReviewStatus.IN_REVIEW, ReviewStatus.REVIEWED)
    ):
        can_view = True

    if not can_view:
        raise ReviewPermissionError(
            "You are not authorized to view these reviews."
        )

    statement = (
        select(InspectionReview)
        .where(InspectionReview.inspection_id == inspection_id)
        .order_by(InspectionReview.created_at.desc())
    )

    return list(db.scalars(statement).all())
