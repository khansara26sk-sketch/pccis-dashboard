
import json
import subprocess

import pytest
from PIL import Image
from sqlalchemy import func, select

from app.config import load_settings
from app.models import (
    AuditEvent,
    ExtractedField,
    ImageEvidence,
    Inspection,
    OCRStatus,
)
from app.services import evidence_service, ocr_service
from app.services.ocr_service import (
    OCRCandidate,
    OCRProcessingError,
    OCRResult,
)
from tests.helpers import make_image


def make_inspection(db, user, product_name="OCR test product"):
    inspection = Inspection(
        inspection_number=f"OCR-{user.id}-{db.scalar(select(func.count()).select_from(Inspection))}",
        inspector_id=user.id,
        product_name=product_name,
    )
    db.add(inspection)
    db.commit()
    return inspection


@pytest.fixture()
def owner(create_user):
    return create_user(email="ocr-owner@example.com")


@pytest.fixture()
def setup(client, db, owner, auth_headers, storage_settings, monkeypatch):
    monkeypatch.setattr(
        evidence_service,
        "extract_fields_with_groq",
        lambda _text: None,
    )
    inspection = make_inspection(db, owner)
    return client, inspection, auth_headers(owner), storage_settings


def upload(client, inspection_id, headers):
    return client.post(
        f"/api/inspections/{inspection_id}/evidence",
        files={
            "file": (
                "ocr-test.png",
                make_image("PNG", (320, 200)),
                "image/png",
            )
        },
        headers=headers,
    )


# ---- OCR service unit tests -------------------------------------------------


def test_safety_settings_are_read_from_environment(monkeypatch):
    monkeypatch.setenv("ENABLE_GROQ_EXTRACTION", "false")
    monkeypatch.setenv("PADDLEOCR_ONLY", "true")

    settings = load_settings()

    assert settings.enable_groq_extraction is False
    assert settings.paddleocr_only is True


@pytest.mark.parametrize(
    "paddle_outcome",
    [
        "error",
        OCRCandidate("", None),
    ],
)
def test_paddleocr_only_never_falls_back_to_tesseract(
    tmp_path,
    storage_settings,
    configure_settings,
    monkeypatch,
    paddle_outcome,
):
    image_path = tmp_path / "paddle-only.png"
    Image.new("RGB", (100, 50), "white").save(image_path)
    settings = configure_settings(paddleocr_only=True)

    def run_paddle(_path):
        if paddle_outcome == "error":
            raise OCRProcessingError("PaddleOCR failed")
        return paddle_outcome

    monkeypatch.setattr(ocr_service, "_run_paddle_ocr", run_paddle)
    monkeypatch.setattr(
        ocr_service.pytesseract,
        "image_to_data",
        lambda *args, **kwargs: pytest.fail(
            "Tesseract must not run when PADDLEOCR_ONLY is enabled"
        ),
    )

    with pytest.raises(OCRProcessingError, match="PaddleOCR"):
        ocr_service.extract_text(image_path, settings)


def test_ocr_skips_groq_when_disabled(
    setup,
    db,
    configure_settings,
    monkeypatch,
):
    client, inspection, headers, _settings = setup
    configure_settings(enable_groq_extraction=False)
    monkeypatch.setattr(
        evidence_service,
        "extract_text",
        lambda *args, **kwargs: OCRResult("Product Label 123", 92.5),
    )
    monkeypatch.setattr(
        evidence_service,
        "extract_fields_with_groq",
        lambda *_args, **_kwargs: pytest.fail(
            "Groq extraction must not be called when disabled"
        ),
    )

    response = upload(client, inspection.id, headers)

    assert response.status_code == 201, response.text
    assert response.json()["ocr_status"] == "completed"
    ocr_text = db.scalar(
        select(ExtractedField.extracted_value).where(
            ExtractedField.inspection_id == inspection.id,
            ExtractedField.field_name == "ocr_text",
        )
    )
    assert ocr_text == "Product Label 123"


def mock_paddle_process(
    monkeypatch,
    *,
    stdout="",
    stderr="",
    returncode=0,
):
    monkeypatch.setattr(ocr_service.Path, "exists", lambda _path: True)
    process = subprocess.CompletedProcess(
        args=[],
        returncode=returncode,
        stdout=stdout,
        stderr=stderr,
    )
    monkeypatch.setattr(
        ocr_service.subprocess,
        "run",
        lambda *args, **kwargs: process,
    )


def test_extract_text_calculates_average_confidence(
    tmp_path, storage_settings, monkeypatch
):
    image_path = tmp_path / "sample.png"
    Image.new("RGB", (100, 50), "white").save(image_path)

    monkeypatch.setattr(
        ocr_service,
        "_run_paddle_ocr",
        lambda _path: (_ for _ in ()).throw(
            OCRProcessingError("PaddleOCR unavailable")
        ),
    )

    def fake_image_to_data(*args, **kwargs):
        return {
            "text": ["Hello", "World", "", "Ignored", "Invalid"],
            "conf": ["80", "100", "50", "-1", "bad"],
        }

    monkeypatch.setattr(
        ocr_service.pytesseract,
        "image_to_data",
        fake_image_to_data,
    )

    result = ocr_service.extract_text(image_path, storage_settings)

    assert result.text == "Hello World"
    assert result.confidence == 90.0


def test_extract_text_returns_none_confidence_for_empty_output(
    tmp_path, storage_settings, monkeypatch
):
    image_path = tmp_path / "empty.png"
    Image.new("RGB", (100, 50), "white").save(image_path)

    monkeypatch.setattr(
        ocr_service,
        "_run_paddle_ocr",
        lambda _path: OCRCandidate("", None),
    )

    monkeypatch.setattr(
        ocr_service.pytesseract,
        "image_to_data",
        lambda *args, **kwargs: {
            "text": ["", "  "],
            "conf": ["-1", "-1"],
        },
    )

    with pytest.raises(OCRProcessingError):
        ocr_service.extract_text(image_path, storage_settings)


def test_extract_text_wraps_processing_errors(
    tmp_path, storage_settings, monkeypatch
):
    image_path = tmp_path / "error.png"
    Image.new("RGB", (100, 50), "white").save(image_path)

    monkeypatch.setattr(
        ocr_service,
        "_run_paddle_ocr",
        lambda _path: (_ for _ in ()).throw(
            OCRProcessingError("PaddleOCR failed")
        ),
    )

    def fail_ocr(*args, **kwargs):
        raise RuntimeError("simulated OCR failure")

    monkeypatch.setattr(
        ocr_service.pytesseract,
        "image_to_data",
        fail_ocr,
    )

    with pytest.raises(OCRProcessingError):
        ocr_service.extract_text(image_path, storage_settings)


def test_extract_text_accepts_successful_paddle_result(
    tmp_path, storage_settings, monkeypatch
):
    image_path = tmp_path / "paddle.png"
    Image.new("RGB", (100, 50), "white").save(image_path)

    monkeypatch.setattr(
        ocr_service,
        "_run_paddle_ocr",
        lambda _path: OCRCandidate("  Product Label 123  ", 0.94),
    )

    result = ocr_service.extract_text(image_path, storage_settings)

    assert result.text == "Product Label 123"
    assert result.confidence == 94.0
    assert result.candidates == ("Product Label 123",)


def test_extract_text_preserves_tesseract_fallback_after_paddle_failure(
    tmp_path, storage_settings, monkeypatch
):
    image_path = tmp_path / "fallback.png"
    Image.new("RGB", (100, 50), "white").save(image_path)

    monkeypatch.setattr(
        ocr_service,
        "_run_paddle_ocr",
        lambda _path: (_ for _ in ()).throw(
            OCRProcessingError("PaddleOCR failed")
        ),
    )
    monkeypatch.setattr(
        ocr_service.pytesseract,
        "image_to_data",
        lambda *args, **kwargs: {
            "text": ["Fallback", "Text"],
            "conf": ["88", "92"],
        },
    )

    result = ocr_service.extract_text(image_path, storage_settings)

    assert result.text == "Fallback Text"
    assert result.confidence == 90.0


def test_extract_text_propagates_unexpected_paddle_exception(
    tmp_path, storage_settings, monkeypatch
):
    image_path = tmp_path / "unexpected-paddle.png"
    Image.new("RGB", (100, 50), "white").save(image_path)

    def fail_paddle(_path):
        raise RuntimeError("unexpected Paddle programming error")

    monkeypatch.setattr(ocr_service, "_run_paddle_ocr", fail_paddle)
    monkeypatch.setattr(
        ocr_service.pytesseract,
        "image_to_data",
        lambda *args, **kwargs: pytest.fail(
            "unexpected Paddle errors must not trigger fallback"
        ),
    )

    with pytest.raises(RuntimeError, match="unexpected Paddle"):
        ocr_service.extract_text(image_path, storage_settings)


def test_extract_text_fails_when_paddle_and_tesseract_are_unavailable(
    tmp_path, storage_settings, monkeypatch
):
    image_path = tmp_path / "unavailable.png"
    Image.new("RGB", (100, 50), "white").save(image_path)

    monkeypatch.setattr(
        ocr_service,
        "_run_paddle_ocr",
        lambda _path: (_ for _ in ()).throw(
            OCRProcessingError("PaddleOCR unavailable")
        ),
    )
    monkeypatch.setattr(
        ocr_service.pytesseract,
        "image_to_data",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            RuntimeError("Tesseract unavailable")
        ),
    )

    with pytest.raises(OCRProcessingError, match="OCR processing failed"):
        ocr_service.extract_text(image_path, storage_settings)


def test_paddle_timeout_never_becomes_empty_success(
    tmp_path, monkeypatch
):
    image_path = tmp_path / "timeout.png"
    Image.new("RGB", (100, 50), "white").save(image_path)

    def timed_out(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd="PaddleOCR", timeout=180)

    monkeypatch.setattr(ocr_service.subprocess, "run", timed_out)
    with pytest.raises(OCRProcessingError, match="timed out"):
        ocr_service._run_paddle_ocr(image_path)


def test_paddle_nonzero_exit_is_an_ocr_failure(tmp_path, monkeypatch):
    image_path = tmp_path / "nonzero.png"
    Image.new("RGB", (100, 50), "white").save(image_path)
    mock_paddle_process(
        monkeypatch,
        returncode=1,
        stderr="worker failed",
    )

    with pytest.raises(OCRProcessingError, match="worker failed"):
        ocr_service._run_paddle_ocr(image_path)


def test_paddle_startup_failure_is_an_ocr_failure(tmp_path, monkeypatch):
    image_path = tmp_path / "startup.png"
    Image.new("RGB", (100, 50), "white").save(image_path)
    monkeypatch.setattr(ocr_service.Path, "exists", lambda _path: True)

    def fail_startup(*args, **kwargs):
        raise FileNotFoundError("Paddle executable unavailable")

    monkeypatch.setattr(ocr_service.subprocess, "run", fail_startup)

    with pytest.raises(OCRProcessingError, match="could not be started"):
        ocr_service._run_paddle_ocr(image_path)


@pytest.mark.parametrize(
    "confidence",
    [
        True,
        False,
        float("nan"),
        float("inf"),
        float("-inf"),
        -0.5,
        1.5,
    ],
)
def test_paddle_rejects_nonfinite_or_out_of_range_confidence(
    tmp_path, monkeypatch, confidence
):
    image_path = tmp_path / "invalid-confidence.png"
    Image.new("RGB", (100, 50), "white").save(image_path)
    mock_paddle_process(
        monkeypatch,
        stdout="PCCIS_OCR_RESULT:"
        + json.dumps({"text": "Label text", "confidence": confidence}),
    )

    with pytest.raises(OCRProcessingError, match="malformed confidence"):
        ocr_service._run_paddle_ocr(image_path)


@pytest.mark.parametrize("confidence", [0.0, 1.0])
def test_paddle_accepts_confidence_boundaries(
    tmp_path, monkeypatch, confidence
):
    image_path = tmp_path / "confidence-boundary.png"
    Image.new("RGB", (100, 50), "white").save(image_path)
    mock_paddle_process(
        monkeypatch,
        stdout="PCCIS_OCR_RESULT:"
        + json.dumps({"text": "Label text", "confidence": confidence}),
    )

    candidate = ocr_service._run_paddle_ocr(image_path)

    assert candidate.text == "Label text"
    assert candidate.confidence == confidence


@pytest.mark.parametrize(
    "stdout",
    [
        "PaddleOCR started\n",
        "PCCIS_OCR_RESULT:not-json",
        "PCCIS_OCR_RESULT:{}",
        'PCCIS_OCR_RESULT:{"text": "   ", "confidence": 0.9}',
    ],
)
def test_malformed_or_empty_paddle_worker_response_is_failure(
    tmp_path, monkeypatch, stdout
):
    image_path = tmp_path / "worker.png"
    Image.new("RGB", (100, 50), "white").save(image_path)

    process = subprocess.CompletedProcess(
        args=[],
        returncode=0,
        stdout=stdout,
        stderr="",
    )
    monkeypatch.setattr(
        ocr_service.subprocess,
        "run",
        lambda *args, **kwargs: process,
    )

    with pytest.raises(OCRProcessingError):
        ocr_service._run_paddle_ocr(image_path)


def test_tesseract_success_uses_bounded_timeout(monkeypatch):
    observed = {}

    def fake_image_to_data(_image, **kwargs):
        observed.update(kwargs)
        return {"text": ["Label"], "conf": ["87"]}

    monkeypatch.setattr(
        ocr_service.pytesseract,
        "image_to_data",
        fake_image_to_data,
    )

    result = ocr_service._read_candidate(object(), "--psm 6")

    assert result.text == "Label"
    assert result.confidence == 87.0
    assert observed["timeout"] == ocr_service.TESSERACT_TIMEOUT_SECONDS


@pytest.mark.parametrize(
    ("failure", "message"),
    [
        (subprocess.TimeoutExpired("tesseract", 10), "timed out"),
        (ocr_service.pytesseract.TesseractNotFoundError(), "could not be started"),
        (ocr_service.pytesseract.TesseractError(1, "failed"), "execution failed"),
    ],
)
def test_tesseract_process_failures_are_ocr_errors(
    monkeypatch, failure, message
):
    def fail(*args, **kwargs):
        if isinstance(failure, RuntimeError) and "timeout" in str(failure).casefold():
            raise RuntimeError("Tesseract process timeout")
        raise failure

    monkeypatch.setattr(
        ocr_service.pytesseract,
        "image_to_data",
        fail,
    )

    with pytest.raises(OCRProcessingError, match=message):
        ocr_service._read_candidate(object(), "--psm 6")


def test_tesseract_empty_output_is_not_usable_text(monkeypatch):
    monkeypatch.setattr(
        ocr_service.pytesseract,
        "image_to_data",
        lambda *args, **kwargs: {"text": ["", "  "], "conf": ["-1", "-1"]},
    )

    result = ocr_service._read_candidate(object(), "--psm 6")

    assert result.text == ""
    assert result.confidence is None


# ---- OCR evidence integration tests ----------------------------------------


def test_upload_saves_ocr_result_and_confidence(
    setup, db, monkeypatch
):
    client, inspection, headers, settings = setup
    received_paths = []

    def fake_extract_text(image_path, _settings):
        received_paths.append(image_path)
        assert image_path.is_file()
        assert image_path.parent == settings.processed_dir

        return OCRResult(
            text="Product Label 123",
            confidence=92.5,
        )

    monkeypatch.setattr(
        evidence_service,
        "extract_text",
        fake_extract_text,
    )

    response = upload(client, inspection.id, headers)

    assert response.status_code == 201, response.text
    body = response.json()

    assert body["ocr_status"] == "completed"
    assert body["ocr_error"] is None
    assert len(received_paths) == 1

    evidence = db.scalar(
        select(ImageEvidence).where(ImageEvidence.id == body["id"])
    )

    assert evidence.ocr_status == OCRStatus.COMPLETED

    field = db.scalar(
        select(ExtractedField).where(
            ExtractedField.evidence_id == evidence.id,
            ExtractedField.field_name == "ocr_text",
        )
    )

    assert field is not None
    assert field.inspection_id == inspection.id
    assert field.extracted_value == "Product Label 123"
    assert field.source_text == "Product Label 123"
    assert field.confidence == 92.5
    db.refresh(inspection)
    assert inspection.product_name == "OCR test product"

    actions = set(
        db.scalars(
            select(AuditEvent.action).where(
                AuditEvent.inspection_id == inspection.id
            )
        )
    )

    assert "evidence.ocr_started" in actions
    assert "evidence.ocr_completed" in actions


def test_ocr_failure_does_not_fail_or_delete_upload(
    setup, db, monkeypatch
):
    client, inspection, headers, settings = setup

    def fail_ocr(*args, **kwargs):
        raise OCRProcessingError("simulated OCR failure")

    monkeypatch.setattr(
        evidence_service,
        "extract_text",
        fail_ocr,
    )

    response = upload(client, inspection.id, headers)

    assert response.status_code == 201, response.text
    body = response.json()

    assert body["preprocessing_status"] == "completed"
    assert body["ocr_status"] == "failed"
    assert body["ocr_error"] == "OCR processing failed"

    evidence = db.scalar(
        select(ImageEvidence).where(ImageEvidence.id == body["id"])
    )

    assert evidence.ocr_status == OCRStatus.FAILED

    original_path = settings.originals_dir / evidence.stored_filename
    assert original_path.is_file()

    failed_event = db.scalar(
        select(AuditEvent).where(
            AuditEvent.inspection_id == inspection.id,
            AuditEvent.action == "evidence.ocr_failed",
        )
    )

    assert failed_event is not None


def test_empty_ocr_result_is_persisted_as_failed(
    setup, db, monkeypatch
):
    client, inspection, headers, _settings = setup

    monkeypatch.setattr(
        evidence_service,
        "extract_text",
        lambda *args, **kwargs: OCRResult(text="  ", confidence=None),
    )

    response = upload(client, inspection.id, headers)

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["ocr_status"] == "failed"
    assert body["ocr_error"] == "OCR processing failed"

    evidence = db.scalar(
        select(ImageEvidence).where(ImageEvidence.id == body["id"])
    )
    assert evidence.ocr_status == OCRStatus.FAILED
    assert evidence.ocr_error == "OCR processing failed"
    db.refresh(inspection)
    assert inspection.product_name == "OCR test product"

    ocr_field = db.scalar(
        select(ExtractedField).where(
            ExtractedField.evidence_id == evidence.id,
            ExtractedField.field_name == "ocr_text",
        )
    )
    assert ocr_field is None


def test_ocr_product_name_fills_blank_inspection_metadata(
    setup, db, monkeypatch
):
    client, inspection, headers, _settings = setup
    inspection.product_name = None
    db.commit()

    monkeypatch.setattr(
        evidence_service,
        "extract_text",
        lambda *args, **kwargs: OCRResult(
            "Product Name: Herbal Soap",
            90.0,
        ),
    )
    response = upload(client, inspection.id, headers)

    assert response.status_code == 201
    db.refresh(inspection)
    assert inspection.product_name == "Herbal Soap"


def test_manual_product_name_clear_is_authoritative_across_retry_and_reports(
    setup, db, monkeypatch
):
    client, inspection, headers, _settings = setup
    results = [
        OCRResult("Product Name: First Soap", 90.0),
        OCRResult("Product Name: Later OCR Name", 91.0),
    ]
    monkeypatch.setattr(
        evidence_service,
        "extract_text",
        lambda *args, **kwargs: results.pop(0),
    )

    upload_response = upload(client, inspection.id, headers)
    evidence_id = upload_response.json()["id"]
    correction = client.patch(
        f"/api/inspections/{inspection.id}/evidence/{evidence_id}/fields",
        json={"product_name": "Manual Name"},
        headers=headers,
    )
    assert correction.status_code == 200
    db.refresh(inspection)
    assert inspection.product_name == "Manual Name"

    cleared = client.patch(
        f"/api/inspections/{inspection.id}/evidence/{evidence_id}/fields",
        json={"product_name": None},
        headers=headers,
    )
    assert cleared.status_code == 200
    db.refresh(inspection)
    assert inspection.product_name is None

    retry = client.post(
        f"/api/inspections/{inspection.id}/evidence/{evidence_id}/preprocess",
        headers=headers,
    )
    assert retry.status_code == 200
    db.refresh(inspection)
    assert inspection.product_name is None

    report = client.get(
        f"/api/inspections/{inspection.id}/report",
        headers=headers,
    )
    history = client.get("/api/inspections", headers=headers)
    assert report.status_code == 200
    assert report.json()["inspection"]["product_name"] is None
    assert history.status_code == 200
    assert history.json()[0]["product_name"] is None


@pytest.mark.parametrize(
    "malformed_result",
    [
        None,
        object(),
        OCRResult(text=12, confidence=None),
        OCRResult(text="", confidence=None),
        OCRResult(text=" \t ", confidence=None),
        OCRResult(text="Recognized text", confidence=True),
        OCRResult(text="Recognized text", confidence=float("nan")),
        OCRResult(text="Recognized text", confidence=101.0),
    ],
)
def test_malformed_ocr_results_are_persisted_as_failed_without_fields(
    setup, db, monkeypatch, malformed_result
):
    client, inspection, headers, _settings = setup
    monkeypatch.setattr(
        evidence_service,
        "extract_text",
        lambda *args, **kwargs: malformed_result,
    )

    response = upload(client, inspection.id, headers)

    assert response.status_code == 201, response.text
    assert response.json()["ocr_status"] == "failed"
    evidence = db.get(ImageEvidence, response.json()["id"])
    assert evidence.ocr_status == OCRStatus.FAILED
    assert db.scalar(
        select(ExtractedField.id).where(
            ExtractedField.evidence_id == evidence.id
        )
    ) is None


def test_reprocessing_updates_existing_ocr_record(
    setup, db, monkeypatch
):
    client, inspection, headers, settings = setup

    results = [
        OCRResult("First OCR result", 80.0),
        OCRResult("Updated OCR result", 95.0),
    ]
    received_paths = []

    def fake_extract_text(image_path, _settings):
        received_paths.append(image_path)
        assert image_path.is_file()
        assert image_path.parent == settings.processed_dir
        return results.pop(0)

    monkeypatch.setattr(
        evidence_service,
        "extract_text",
        fake_extract_text,
    )

    response = upload(client, inspection.id, headers)

    assert response.status_code == 201, response.text
    evidence_id = response.json()["id"]

    first_field = db.scalar(
        select(ExtractedField).where(
            ExtractedField.evidence_id == evidence_id,
            ExtractedField.field_name == "ocr_text",
        )
    )

    assert first_field.extracted_value == "First OCR result"
    assert first_field.confidence == 80.0

    retry = client.post(
        f"/api/inspections/{inspection.id}/evidence/{evidence_id}/preprocess",
        headers=headers,
    )

    assert retry.status_code == 200, retry.text
    assert retry.json()["ocr_status"] == "completed"
    assert len(received_paths) == 2

    db.expire_all()

    fields = list(
        db.scalars(
            select(ExtractedField).where(
                ExtractedField.evidence_id == evidence_id,
                ExtractedField.field_name == "ocr_text",
            )
        )
    )

    assert len(fields) == 1
    assert fields[0].extracted_value == "Updated OCR result"
    assert fields[0].source_text == "Updated OCR result"
    assert fields[0].confidence == 95.0

    started_count = db.scalar(
        select(func.count()).select_from(AuditEvent).where(
            AuditEvent.inspection_id == inspection.id,
            AuditEvent.action == "evidence.ocr_started",
        )
    )

    completed_count = db.scalar(
        select(func.count()).select_from(AuditEvent).where(
            AuditEvent.inspection_id == inspection.id,
            AuditEvent.action == "evidence.ocr_completed",
        )
    )

    assert started_count == 2
    assert completed_count == 2


def test_failed_ocr_retry_preserves_manual_field_corrections(
    setup, db, monkeypatch
):
    client, inspection, headers, _settings = setup

    attempts = [
        OCRResult("Product Name: Soap", 85.0),
        OCRProcessingError("retry OCR failed"),
    ]

    def fake_extract_text(*args, **kwargs):
        outcome = attempts.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(
        evidence_service,
        "extract_text",
        fake_extract_text,
    )

    upload_response = upload(client, inspection.id, headers)
    evidence_id = upload_response.json()["id"]

    correction = client.patch(
        f"/api/inspections/{inspection.id}/evidence/{evidence_id}/fields",
        json={"manufacturer": "Verified Manufacturer Limited"},
        headers=headers,
    )
    assert correction.status_code == 200

    retry = client.post(
        f"/api/inspections/{inspection.id}/evidence/{evidence_id}/preprocess",
        headers=headers,
    )

    assert retry.status_code == 200
    assert retry.json()["ocr_status"] == "failed"

    db.expire_all()
    manufacturer = db.scalar(
        select(ExtractedField).where(
            ExtractedField.evidence_id == evidence_id,
            ExtractedField.field_name == "manufacturer",
        )
    )
    assert manufacturer is not None
    assert manufacturer.manually_corrected is True
    assert manufacturer.extracted_value == "Verified Manufacturer Limited"

    evidence = db.scalar(
        select(ImageEvidence).where(ImageEvidence.id == evidence_id)
    )
    assert evidence.ocr_status == OCRStatus.FAILED


def test_unexpected_ocr_retry_exception_persists_failed_state(
    setup, db, monkeypatch
):
    client, inspection, headers, settings = setup
    attempts = [
        OCRResult("Product Name: Soap", 85.0),
        RuntimeError("unexpected OCR extraction error"),
    ]

    def fake_extract_text(*args, **kwargs):
        outcome = attempts.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(
        evidence_service,
        "extract_text",
        fake_extract_text,
    )

    upload_response = upload(client, inspection.id, headers)
    evidence_id = upload_response.json()["id"]

    correction = client.patch(
        f"/api/inspections/{inspection.id}/evidence/{evidence_id}/fields",
        json={"manufacturer": "Verified Manufacturer Limited"},
        headers=headers,
    )
    assert correction.status_code == 200

    with pytest.raises(RuntimeError, match="unexpected OCR extraction"):
        client.post(
            f"/api/inspections/{inspection.id}/evidence/{evidence_id}/preprocess",
            headers=headers,
        )

    db.expire_all()
    evidence = db.scalar(
        select(ImageEvidence).where(ImageEvidence.id == evidence_id)
    )
    assert evidence.ocr_status == OCRStatus.FAILED
    assert evidence.ocr_error == "OCR processing failed"
    assert (settings.originals_dir / evidence.stored_filename).is_file()

    manufacturer = db.scalar(
        select(ExtractedField).where(
            ExtractedField.evidence_id == evidence_id,
            ExtractedField.field_name == "manufacturer",
        )
    )
    assert manufacturer.manually_corrected is True
    assert manufacturer.extracted_value == "Verified Manufacturer Limited"

    failed_event = db.scalar(
        select(AuditEvent).where(
            AuditEvent.inspection_id == inspection.id,
            AuditEvent.action == "evidence.ocr_failed",
        )
    )
    assert failed_event is not None


def test_get_ocr_result_returns_saved_text_and_confidence(
    setup, monkeypatch
):
    client, inspection, headers, _settings = setup

    def fake_extract_text(image_path, settings):
        return OCRResult(
            text="Product Label 123",
            confidence=94.5,
        )

    monkeypatch.setattr(
        evidence_service,
        "extract_text",
        fake_extract_text,
    )

    upload_response = upload(client, inspection.id, headers)

    assert upload_response.status_code == 201
    evidence_id = upload_response.json()["id"]

    response = client.get(
        f"/api/inspections/{inspection.id}/evidence/{evidence_id}/ocr",
        headers=headers,
    )

    assert response.status_code == 200, response.text

    body = response.json()

    assert body["evidence_id"] == evidence_id
    assert body["inspection_id"] == inspection.id
    assert body["status"] == "completed"
    assert body["error"] is None
    assert body["extracted_text"] == "Product Label 123"
    assert body["confidence"] == 94.5

def test_upload_extracts_and_saves_structured_product_fields(
    setup, db, monkeypatch
):
    client, inspection, headers, settings = setup

    ocr_text = """Product Name: Paracetamol
Batch No: B123
Mfg Date: 01/2025
Expiry Date: 01/2027"""

    def fake_extract_text(image_path, _settings):
        return OCRResult(text=ocr_text, confidence=96.0)

    monkeypatch.setattr(
        evidence_service,
        "extract_text",
        fake_extract_text,
    )

    response = upload(client, inspection.id, headers)

    assert response.status_code == 201, response.text
    evidence_id = response.json()["id"]

    db.expire_all()

    expected_fields = {
        "product_name": "Paracetamol",
        "batch_number": "B123",
        "manufacturing_date": "01/2025",
        "expiry_date": "01/2027",
    }

    for field_name, expected_value in expected_fields.items():
        field = db.scalar(
            select(ExtractedField).where(
                ExtractedField.evidence_id == evidence_id,
                ExtractedField.field_name == field_name,
            )
        )

        assert field is not None, f"{field_name} record missing"
        assert field.extracted_value == expected_value
        assert field.source_text == ocr_text
        assert field.confidence is not None
        assert 0 <= field.confidence <= 100
        assert field.inspection_id == inspection.id


from app.services.field_extraction_service import extract_product_fields


def test_extracts_additional_product_fields():
    text = """
    Manufacturer: ABC Foods Pvt Ltd
    Address: New Delhi, India
    Net Quantity: 200 g
    MRP: Rs. 50
    Consumer Care: 1800-123-456
    Country of Origin: India
    """

    result = extract_product_fields(text)

    assert result.manufacturer == "ABC Foods Pvt Ltd"
    assert result.address == "New Delhi, India"
    assert result.net_quantity == "200 g"
    assert result.mrp == "50"
    assert result.consumer_care == "1800-123-456"
    assert result.country_of_origin == "India"


def test_extracts_fields_from_single_line_ocr():
    text = (
        "NET QUANTITY: 200 g "
        "MRP: Rs. 50 "
        "COUNTRY OF ORIGIN: India"
    )

    result = extract_product_fields(text)

    assert result.net_quantity == "200 g"
    assert result.mrp == "50"
    assert result.country_of_origin == "India"