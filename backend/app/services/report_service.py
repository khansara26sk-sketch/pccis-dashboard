
"""Service for generating inspection report data."""

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    ExtractedField,
    ImageEvidence,
    Inspection,
    InspectionReview,
    OCRStatus,
    RuleResult,
    ReviewStatus,
    User,
    UserRole,
)
from app.services.review_service import (
    ReviewInspectionNotFound,
    ReviewPermissionError,
)
from app.services.field_extraction_service import get_field_status


REPORT_DISCLAIMER = (
    "These are automated declaration-presence screening results only. "
    "They do not establish statutory compliance or a legal violation. "
    "Final verification must be performed by an authorized officer."
)


def get_inspection_report(
    db: Session,
    *,
    inspection_id: int,
    user: User,
) -> dict:
    """Collect inspection, evidence, extraction, compliance and review data."""

    inspection = db.scalar(
        select(Inspection)
        .options(selectinload(Inspection.inspector))
        .where(Inspection.id == inspection_id)
    )

    if inspection is None:
        raise ReviewInspectionNotFound()

    can_view = (
        inspection.inspector_id == user.id
        or user.role == UserRole.ADMIN
        or (
            user.role == UserRole.SENIOR_OFFICER
            and inspection.review_status
            in (ReviewStatus.IN_REVIEW, ReviewStatus.REVIEWED)
        )
    )

    if not can_view:
        raise ReviewPermissionError(
            "You are not authorized to view this inspection report."
        )

    evidence = list(
        db.scalars(
            select(ImageEvidence)
            .where(ImageEvidence.inspection_id == inspection_id)
            .order_by(ImageEvidence.uploaded_at.desc())
        ).all()
    )
    completed_evidence_ids = {
        row.id
        for row in evidence
        if row.ocr_status == OCRStatus.COMPLETED
    }

    extracted_field_rows = list(
        db.scalars(
            select(ExtractedField)
            .where(ExtractedField.inspection_id == inspection_id)
            .order_by(ExtractedField.created_at.desc())
        ).all()
    )
    extracted_fields = []
    for field in extracted_field_rows:
        is_current = (
            field.evidence_id is None
            or field.manually_corrected
            or field.evidence_id in completed_evidence_ids
        )
        value = field.extracted_value if is_current else None
        extracted_fields.append(
            {
                "id": field.id,
                "inspection_id": field.inspection_id,
                "evidence_id": field.evidence_id,
                "field_name": field.field_name,
                "extracted_value": value,
                "status": get_field_status(
                    field.field_name,
                    value,
                    manually_corrected=field.manually_corrected,
                ),
                "confidence": field.confidence if is_current else None,
                "source_text": field.source_text if is_current else None,
                "manually_corrected": field.manually_corrected,
                "corrected_by": field.corrected_by,
                "created_at": field.created_at,
            }
        )

    rule_results = list(
        db.scalars(
            select(RuleResult)
            .where(RuleResult.inspection_id == inspection_id)
            .order_by(RuleResult.rule_id)
        ).all()
    )

    reviews = list(
        db.scalars(
            select(InspectionReview)
            .where(InspectionReview.inspection_id == inspection_id)
            .order_by(InspectionReview.created_at.desc())
        ).all()
    )

    return {
        "inspection": inspection,
        "evidence": evidence,
        "extracted_fields": extracted_fields,
        "compliance_results": rule_results,
        "reviews": reviews,
        "disclaimer": REPORT_DISCLAIMER,
    }
