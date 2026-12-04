
"""Evidence upload and preprocessing workflow: validate, store original, record, preprocess and OCR."""

import logging
from datetime import datetime, timezone
import math
from numbers import Real
from pathlib import Path
from typing import BinaryIO

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import (
    ExtractedField,
    ImageEvidence,
    Inspection,
    InspectionStatus,
    OCRStatus,
    PreprocessingStatus,
    RuleResult,
    User,
)
from app.services.audit_service import record_event
from app.services.field_extraction_service import extract_product_fields
from app.services.groq_extraction_service import extract_fields_with_groq
from app.services.image_service import (
    InvalidImageContent,
    PreprocessingError,
    UnsupportedImageType,
    check_declared_type,
    preprocess_image,
    validate_image_bytes,
)
from app.services.ocr_service import OCRProcessingError, OCRResult, extract_text
from app.services.storage_service import (
    StorageError,
    delete_quietly,
    new_stored_filename,
    safe_join,
    write_new_file,
)
from app.utils.files import sanitize_display_filename

READ_CHUNK_BYTES = 1024 * 1024
logger = logging.getLogger(__name__)


class EvidenceNotFound(Exception):
    pass


class FileTooLarge(Exception):
    pass


class EvidenceLimitReached(Exception):
    pass


def read_limited(fileobj: BinaryIO, max_bytes: int) -> bytes:
    """Read an upload but stop as soon as it exceeds the limit."""
    chunks: list[bytes] = []
    total = 0

    while True:
        chunk = fileobj.read(READ_CHUNK_BYTES)

        if not chunk:
            break

        total += len(chunk)

        if total > max_bytes:
            raise FileTooLarge()

        chunks.append(chunk)

    return b"".join(chunks)


def get_evidence(
    db: Session,
    inspection: Inspection,
    evidence_id: int,
) -> ImageEvidence:
    evidence = db.scalar(
        select(ImageEvidence).where(
            ImageEvidence.id == evidence_id,
            ImageEvidence.inspection_id == inspection.id,
        )
    )

    if evidence is None:
        raise EvidenceNotFound()

    return evidence


def list_evidence(
    db: Session,
    inspection: Inspection,
) -> list[ImageEvidence]:
    return list(
        db.scalars(
            select(ImageEvidence)
            .where(ImageEvidence.inspection_id == inspection.id)
            .order_by(ImageEvidence.id)
        )
    )


def original_path(
    settings: Settings,
    evidence: ImageEvidence,
) -> Path:
    return safe_join(settings.originals_dir, evidence.stored_filename)


def processed_path(
    settings: Settings,
    evidence: ImageEvidence,
) -> Path | None:
    if evidence.preprocessing_status != PreprocessingStatus.COMPLETED:
        return None

    if not evidence.processed_stored_filename:
        return None

    return safe_join(
        settings.processed_dir,
        evidence.processed_stored_filename,
    )


def invalidate_inspection_screening(
    db: Session,
    inspection: Inspection,
) -> None:
    db.execute(
        delete(RuleResult).where(
            RuleResult.inspection_id == inspection.id
        )
    )
    inspection.overall_result = None
    inspection.status = InspectionStatus.IMAGE_UPLOADED


def _persist_ocr_failure(
    db: Session,
    *,
    evidence_id: int,
    inspection_id: int,
    user_id: int,
) -> None:
    db.rollback()
    failed_evidence = db.get(ImageEvidence, evidence_id)

    if failed_evidence is None:
        raise EvidenceNotFound()

    failed_evidence.ocr_status = OCRStatus.FAILED
    failed_evidence.ocr_error = "OCR processing failed"

    record_event(
        db,
        user_id=user_id,
        inspection_id=inspection_id,
        action="evidence.ocr_failed",
        details={
            "evidence_id": evidence_id,
            "error": failed_evidence.ocr_error,
        },
    )

    db.commit()


def _validate_ocr_result(result: object) -> OCRResult:
    if not isinstance(result, OCRResult):
        raise OCRProcessingError("OCR returned a malformed result")
    if not isinstance(result.text, str) or not result.text.strip():
        raise OCRProcessingError("OCR returned no usable text")
    if result.confidence is not None:
        confidence = result.confidence
        if (
            isinstance(confidence, bool)
            or not isinstance(confidence, Real)
            or not math.isfinite(confidence)
            or not 0.0 <= confidence <= 100.0
        ):
            raise OCRProcessingError("OCR returned malformed confidence")
    return result


def run_ocr(
    db: Session,
    *,
    settings: Settings,
    evidence: ImageEvidence,
    user: User,
    image_path: Path,
) -> None:
    """Extract OCR text, optionally enrich fields with Groq, and save results."""

    evidence_id = evidence.id
    inspection_id = evidence.inspection_id
    user_id = user.id

    evidence.ocr_status = OCRStatus.PENDING
    evidence.ocr_error = None
    inspection = db.get(Inspection, inspection_id)
    if inspection is not None:
        invalidate_inspection_screening(db, inspection)

    record_event(
        db,
        user_id=user_id,
        inspection_id=inspection_id,
        action="evidence.ocr_started",
        details={"evidence_id": evidence_id},
    )

    db.commit()

    try:
        result = _validate_ocr_result(extract_text(image_path, settings))
    except OCRProcessingError:
        logger.exception(
            "OCR failed for evidence %s",
            evidence_id,
        )
        _persist_ocr_failure(
            db,
            evidence_id=evidence_id,
            inspection_id=inspection_id,
            user_id=user_id,
        )
        return
    except Exception:
        logger.exception(
            "Unexpected OCR failure for evidence %s",
            evidence_id,
        )
        try:
            _persist_ocr_failure(
                db,
                evidence_id=evidence_id,
                inspection_id=inspection_id,
                user_id=user_id,
            )
        except Exception:
            db.rollback()
            logger.exception(
                "Could not persist OCR failure for evidence %s",
                evidence_id,
            )
        raise

    try:
        # Save complete OCR text.
        extracted_field = db.scalar(
            select(ExtractedField).where(
                ExtractedField.evidence_id == evidence_id,
                ExtractedField.field_name == "ocr_text",
            )
        )

        if extracted_field is None:
            extracted_field = ExtractedField(
                inspection_id=inspection_id,
                evidence_id=evidence_id,
                field_name="ocr_text",
            )
            db.add(extracted_field)

        extracted_field.extracted_value = result.text
        extracted_field.source_text = result.text
        extracted_field.confidence = result.confidence

        # STEP 1: Existing rule-based extraction.
        # PaddleOCR candidates are used when available.
        product_fields = extract_product_fields(
            list(result.candidate_results)
            if result.candidate_results
            else result.text
        )
        manually_corrected_product_name = db.scalar(
            select(ExtractedField.id)
            .where(
                ExtractedField.inspection_id == inspection_id,
                ExtractedField.field_name == "product_name",
                ExtractedField.manually_corrected.is_(True),
            )
            .limit(1)
        )
        if (
            inspection is not None
            and manually_corrected_product_name is None
            and not (inspection.product_name or "").strip()
            and isinstance(product_fields.product_name, str)
            and product_fields.product_name.strip()
        ):
            inspection.product_name = product_fields.product_name.strip()

        structured_fields = {
            "product_name": product_fields.product_name,
            "batch_number": product_fields.batch_number,
            "manufacturing_date": product_fields.manufacturing_date,
            "expiry_date": product_fields.expiry_date,
            "manufacturer": product_fields.manufacturer,
            "address": product_fields.address,
            "net_quantity": product_fields.net_quantity,
            "mrp": product_fields.mrp,
            "consumer_care": product_fields.consumer_care,
            "country_of_origin": product_fields.country_of_origin,
        }

        field_confidences = dict(product_fields.field_confidences)

        # STEP 2: Optional Groq extraction for fields missed by deterministic rules.
        if settings.enable_groq_extraction:
            try:
                groq_fields = extract_fields_with_groq(result.text)

                if groq_fields:
                    for field_name, groq_value in groq_fields.items():
                        if field_name not in structured_fields:
                            continue

                        # Do not overwrite an existing rule-based value.
                        if not structured_fields[field_name] and groq_value:
                            structured_fields[field_name] = groq_value

                            # This is OCR confidence, not calibrated LLM confidence.
                            field_confidences[field_name] = None

                logger.info(
                    "Groq extraction completed for evidence %s",
                    evidence_id,
                )
            except Exception:
                # Rule-based extraction remains available if Groq fails.
                logger.exception(
                    "Groq extraction failed for evidence %s; "
                    "keeping rule-based results",
                    evidence_id,
                )

        logger.info(
            "Structured fields populated for evidence %s: %s",
            evidence_id,
            [
                name
                for name, value in structured_fields.items()
                if value
            ],
        )

        # STEP 3: Save structured fields.
        for field_name, field_value in structured_fields.items():

            field_record = db.scalar(
                select(ExtractedField).where(
                    ExtractedField.evidence_id == evidence_id,
                    ExtractedField.field_name == field_name,
                )
            )

            if field_record is None:
                field_record = ExtractedField(
                    inspection_id=inspection_id,
                    evidence_id=evidence_id,
                    field_name=field_name,
                )
                db.add(field_record)

            # Never overwrite manually corrected values.
            if field_record.manually_corrected:
                continue

            field_record.extracted_value = field_value
            field_record.source_text = result.text
            field_record.confidence = field_confidences.get(field_name)

        evidence.ocr_status = OCRStatus.COMPLETED
        evidence.ocr_error = None

        record_event(
            db,
            user_id=user_id,
            inspection_id=inspection_id,
            action="evidence.ocr_completed",
            details={
                "evidence_id": evidence_id,
                "character_count": len(result.text),
                "confidence": result.confidence,
            },
        )

        db.commit()
    except Exception:
        logger.exception(
            "Unexpected OCR extraction or persistence failure for evidence %s",
            evidence_id,
        )
        try:
            _persist_ocr_failure(
                db,
                evidence_id=evidence_id,
                inspection_id=inspection_id,
                user_id=user_id,
            )
        except Exception:
            db.rollback()
            logger.exception(
                "Could not persist OCR failure for evidence %s",
                evidence_id,
            )
        raise


def upload_evidence(
    db: Session,
    *,
    settings: Settings,
    inspection: Inspection,
    user: User,
    filename: str | None,
    content_type: str | None,
    fileobj: BinaryIO,
) -> ImageEvidence:

    def reject(reason: str, error: Exception):
        """Record rejected uploads without storing file contents."""

        record_event(
            db,
            user_id=user.id,
            inspection_id=inspection.id,
            action="evidence.upload_rejected",
            details={"reason": reason},
        )

        db.commit()
        raise error

    existing = db.scalar(
        select(func.count()).select_from(ImageEvidence).where(
            ImageEvidence.inspection_id == inspection.id
        )
    )

    if (existing or 0) >= settings.max_images_per_inspection:
        reject("limit_reached", EvidenceLimitReached())

    display_name = sanitize_display_filename(filename)

    try:
        declared_format = check_declared_type(
            display_name,
            content_type,
            settings.allowed_image_formats,
        )

    except UnsupportedImageType as exc:
        reject("unsupported_type", exc)

    try:
        data = read_limited(
            fileobj,
            settings.max_upload_size_bytes,
        )

    except FileTooLarge as exc:
        reject("too_large", exc)

    try:
        info = validate_image_bytes(
            data,
            allowed_formats=settings.allowed_image_formats,
            max_pixels=settings.max_image_pixels,
            expected_format=declared_format,
        )

    except InvalidImageContent as exc:
        reject("invalid_content", exc)

    stored_name = new_stored_filename(info.stored_ext)

    stored_path = write_new_file(
        settings.originals_dir,
        stored_name,
        data,
    )

    evidence = ImageEvidence(
        inspection_id=inspection.id,
        original_filename=display_name,
        stored_filename=stored_name,
        file_path=f"originals/{stored_name}",
        content_type=info.mime,
        file_size_bytes=info.size_bytes,
        width=info.width,
        height=info.height,
        sha256=info.sha256,
        preprocessing_status=PreprocessingStatus.PENDING,
        ocr_status=OCRStatus.PENDING,
    )

    try:
        db.add(evidence)
        db.flush()

        record_event(
            db,
            user_id=user.id,
            inspection_id=inspection.id,
            action="evidence.uploaded",
            details={
                "evidence_id": evidence.id,
                "content_type": info.mime,
                "size_bytes": info.size_bytes,
                "sha256": info.sha256,
            },
        )

        invalidate_inspection_screening(db, inspection)

        db.commit()

    except Exception:
        logger.exception(
            "Unexpected upload error for evidence %s",
            evidence.id,
        )

        db.rollback()
        delete_quietly(stored_path)
        raise

    try:
        run_preprocessing(
            db,
            settings=settings,
            evidence=evidence,
            user=user,
        )

    except Exception as exc:
        logger.exception(
            "Unexpected preprocessing failure for evidence %s",
            evidence.id,
        )

        db.rollback()

        evidence = db.get(ImageEvidence, evidence.id)

        if evidence is not None:
            evidence.preprocessing_status = PreprocessingStatus.FAILED
            evidence.preprocessing_error = (
                f"Unexpected error ({type(exc).__name__}): {exc}"
            )[:300]

            evidence.ocr_status = OCRStatus.FAILED
            evidence.ocr_error = (
                "OCR unavailable because image processing failed"
            )

            db.commit()

    return evidence


def run_preprocessing(
    db: Session,
    *,
    settings: Settings,
    evidence: ImageEvidence,
    user: User,
) -> ImageEvidence:
    """Rebuild the processed copy and run OCR without modifying the original."""

    old_processed = (
        safe_join(
            settings.processed_dir,
            evidence.processed_stored_filename,
        )
        if evidence.processed_stored_filename
        else None
    )

    new_path: Path | None = None

    try:
        data = original_path(settings, evidence).read_bytes()

        result = preprocess_image(
            data,
            settings.preprocessing,
        )

        new_name = new_stored_filename("png")

        new_path = write_new_file(
            settings.processed_dir,
            new_name,
            result.png_bytes,
        )

    except PreprocessingError as exc:
        logger.exception(
            "Image preprocessing failed for evidence %s",
            evidence.id,
        )

        error = str(exc)

    except (OSError, StorageError):
        logger.exception(
            "Image file operation failed for evidence %s",
            evidence.id,
        )

        error = (
            "Preprocessing failed "
            "(could not read or write image files)"
        )

    else:
        evidence.preprocessing_status = PreprocessingStatus.COMPLETED
        evidence.preprocessing_error = None
        evidence.preprocessing_report = result.report
        evidence.processed_stored_filename = new_name
        evidence.processed_width = result.width
        evidence.processed_height = result.height
        evidence.processed_at = datetime.now(timezone.utc)

        record_event(
            db,
            user_id=user.id,
            inspection_id=evidence.inspection_id,
            action="evidence.preprocessed",
            details={
                "evidence_id": evidence.id,
                "steps": result.report.get("steps", []),
                "width": result.width,
                "height": result.height,
            },
        )

        db.commit()

        if old_processed is not None and old_processed != new_path:
            delete_quietly(old_processed)

        # OCR always reads the newly generated processed image.
        run_ocr(
            db,
            settings=settings,
            evidence=evidence,
            user=user,
            image_path=new_path,
        )

        return evidence

    # Preprocessing failed.
    evidence.preprocessing_status = PreprocessingStatus.FAILED
    evidence.preprocessing_error = error[:300]
    evidence.preprocessing_report = None
    evidence.processed_stored_filename = None
    evidence.processed_width = None
    evidence.processed_height = None
    evidence.processed_at = None

    evidence.ocr_status = OCRStatus.FAILED
    evidence.ocr_error = (
        "OCR unavailable because preprocessing failed"
    )

    record_event(
        db,
        user_id=user.id,
        inspection_id=evidence.inspection_id,
        action="evidence.preprocessing_failed",
        details={
            "evidence_id": evidence.id,
            "error": evidence.preprocessing_error,
        },
    )

    record_event(
        db,
        user_id=user.id,
        inspection_id=evidence.inspection_id,
        action="evidence.ocr_failed",
        details={
            "evidence_id": evidence.id,
            "error": evidence.ocr_error,
        },
    )

    db.commit()
    delete_quietly(old_processed)

    return evidence
