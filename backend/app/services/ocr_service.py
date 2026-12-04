
"""OCR service for extracting text from preprocessed evidence images."""

from dataclasses import dataclass, field
from pathlib import Path
import json
import math
import os
import subprocess

import cv2
import numpy as np
import pytesseract
from PIL import Image
from pytesseract import Output

from app.config import Settings


@dataclass(frozen=True)
class OCRCandidate:
    text: str
    confidence: float | None


@dataclass(frozen=True)
class OCRResult:
    text: str
    confidence: float | None
    candidates: tuple[str, ...] = field(
        default=(),
        compare=False,
        repr=False,
    )
    candidate_results: tuple[OCRCandidate, ...] = field(
        default=(),
        compare=False,
        repr=False,
    )


class OCRProcessingError(Exception):
    """Raised when OCR cannot process an image."""


TESSERACT_TIMEOUT_SECONDS = 10
PADDLEOCR_TIMEOUT_SECONDS = 180


def _build_ocr_variants(image: Image.Image) -> list[np.ndarray]:
    """Generate enhanced and rotated image variants for OCR."""

    rgb = np.array(image)
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)

    enlarged = cv2.resize(
        gray,
        None,
        fx=2,
        fy=2,
        interpolation=cv2.INTER_CUBIC,
    )

    clahe = cv2.createCLAHE(
        clipLimit=2.0,
        tileGridSize=(8, 8),
    ).apply(enlarged)

    denoised = cv2.fastNlMeansDenoising(
        clahe,
        None,
        h=10,
        templateWindowSize=7,
        searchWindowSize=21,
    )

    sharpened = cv2.addWeighted(
        denoised,
        1.5,
        cv2.GaussianBlur(denoised, (0, 0), 2),
        -0.5,
        0,
    )

    adaptive = cv2.adaptiveThreshold(
        denoised,
        255,
        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY,
        31,
        11,
    )

    otsu = cv2.threshold(
        denoised,
        0,
        255,
        cv2.THRESH_BINARY + cv2.THRESH_OTSU,
    )[1]

    variants = [
        rgb,
        enlarged,
        denoised,
        sharpened,
        adaptive,
        otsu,
    ]

    for angle in (90, 180, 270):
        rotated = cv2.rotate(
            denoised,
            {
                90: cv2.ROTATE_90_CLOCKWISE,
                180: cv2.ROTATE_180,
                270: cv2.ROTATE_90_COUNTERCLOCKWISE,
            }[angle],
        )
        variants.append(rotated)

    return variants


def _run_paddle_ocr(image_path: Path) -> OCRCandidate:
    """Run PaddleOCR in its isolated Python environment with UTF-8 output."""

    backend_dir = Path(__file__).resolve().parents[2]
    worker_path = Path(__file__).with_name("paddle_ocr_worker.py")
    paddle_python = (
        backend_dir / ".venv-paddle" / "Scripts" / "python.exe"
    )

    if not paddle_python.exists():
        raise OCRProcessingError(
            f"PaddleOCR Python environment not found: {paddle_python}"
        )

    if not worker_path.exists():
        raise OCRProcessingError(
            f"PaddleOCR worker not found: {worker_path}"
        )

    if not image_path.exists():
        raise OCRProcessingError(
            f"Image file not found: {image_path}"
        )

    # Force UTF-8 in the child Python process.
    child_env = os.environ.copy()
    child_env["PYTHONIOENCODING"] = "utf-8"
    child_env["PYTHONUTF8"] = "1"

    try:
        process = subprocess.run(
            [
                str(paddle_python),
                str(worker_path),
                str(image_path.resolve()),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=child_env,
            timeout=PADDLEOCR_TIMEOUT_SECONDS,
            check=False,
        )

    except subprocess.TimeoutExpired as exc:
        raise OCRProcessingError(
            f"PaddleOCR timed out after "
            f"{PADDLEOCR_TIMEOUT_SECONDS} seconds"
        ) from exc

    except OSError as exc:
        raise OCRProcessingError(
            f"PaddleOCR could not be started: {exc}"
        ) from exc

    stdout = process.stdout or ""
    stderr = process.stderr or ""

    if process.returncode != 0:
        error_details = stderr.strip() or stdout.strip()

        raise OCRProcessingError(
            "PaddleOCR worker failed. "
            f"Exit code: {process.returncode}. "
            f"Details: {error_details[-3000:]}"
        )

    result_line = next(
        (
            line
            for line in reversed(stdout.splitlines())
            if line.startswith("PCCIS_OCR_RESULT:")
        ),
        None,
    )

    if result_line is None:
        raise OCRProcessingError(
            "PaddleOCR returned no PCCIS_OCR_RESULT. "
            f"Worker output: {stdout[-2000:]}"
        )

    try:
        data = json.loads(
            result_line.split(":", 1)[1]
        )
    except (json.JSONDecodeError, TypeError) as exc:
        raise OCRProcessingError(
            "PaddleOCR returned malformed JSON"
        ) from exc

    if not isinstance(data, dict):
        raise OCRProcessingError(
            "PaddleOCR returned an invalid result structure"
        )

    text = data.get("text")

    if not isinstance(text, str) or not text.strip():
        raise OCRProcessingError(
            "PaddleOCR returned no usable text"
        )

    confidence = data.get("confidence")

    if confidence is not None:
        if (
            isinstance(confidence, bool)
            or not isinstance(confidence, (int, float))
        ):
            raise OCRProcessingError(
                "PaddleOCR returned malformed confidence"
            )

        confidence = float(confidence)

        if (
            not math.isfinite(confidence)
            or not 0.0 <= confidence <= 1.0
        ):
            raise OCRProcessingError(
                "PaddleOCR returned malformed confidence"
            )

    return OCRCandidate(
        text=text.strip(),
        confidence=confidence,
    )


def _read_candidate(
    image: np.ndarray,
    config: str,
) -> OCRCandidate:
    """Extract text and calculate average word confidence."""

    try:
        data = pytesseract.image_to_data(
            image,
            lang="eng",
            config=config,
            output_type=Output.DICT,
            timeout=TESSERACT_TIMEOUT_SECONDS,
        )

    except subprocess.TimeoutExpired as exc:
        raise OCRProcessingError(
            "Tesseract timed out"
        ) from exc

    except pytesseract.TesseractNotFoundError as exc:
        raise OCRProcessingError(
            "Tesseract could not be started"
        ) from exc

    except pytesseract.TesseractError as exc:
        raise OCRProcessingError(
            "Tesseract execution failed"
        ) from exc

    except OSError as exc:
        raise OCRProcessingError(
            "Tesseract could not be started"
        ) from exc

    except RuntimeError as exc:
        if "timeout" in str(exc).casefold():
            raise OCRProcessingError(
                "Tesseract timed out"
            ) from exc
        raise

    words = []
    confidences = []

    for word, raw_confidence in zip(
        data.get("text", []),
        data.get("conf", []),
    ):
        word = word.strip()

        if not word:
            continue

        try:
            confidence = float(raw_confidence)
        except (TypeError, ValueError):
            continue

        if confidence < 0:
            continue

        words.append(word)
        confidences.append(confidence)

    text = " ".join(words).strip()

    confidence = (
        sum(confidences) / len(confidences)
        if confidences
        else None
    )

    return OCRCandidate(
        text=text,
        confidence=confidence,
    )


def _candidate_score(candidate: OCRCandidate) -> float:
    """Rank candidates while avoiding preference for tiny text fragments."""

    if candidate.confidence is None:
        return -1

    word_count = len(candidate.text.split())
    coverage_bonus = min(word_count, 20) * 0.25

    return candidate.confidence + coverage_bonus


def extract_text(
    image_path: Path,
    settings: Settings,
) -> OCRResult:
    """Use PaddleOCR first, with optional Tesseract fallback."""

    image_path = Path(image_path)

    if not image_path.exists():
        raise OCRProcessingError(
            f"Image file does not exist: {image_path}"
        )

    # STEP 1: PaddleOCR.
    try:
        paddle_candidate = _run_paddle_ocr(image_path)

        paddle_text = paddle_candidate.text.strip()

        if not paddle_text:
            raise OCRProcessingError(
                "PaddleOCR returned empty text"
            )

        confidence = (
            paddle_candidate.confidence * 100
            if paddle_candidate.confidence is not None
            else None
        )

        return OCRResult(
            text=paddle_text,
            confidence=confidence,
            candidates=(paddle_text,),
            candidate_results=(
                OCRCandidate(
                    text=paddle_text,
                    confidence=confidence,
                ),
            ),
        )

    except OCRProcessingError as exc:
        if settings.paddleocr_only:
            raise

        print(
            f"PADDLEOCR ERROR: {exc}",
            flush=True,
        )

    # Do not run Tesseract when PaddleOCR-only mode is enabled.
    if settings.paddleocr_only:
        raise OCRProcessingError(
            "PaddleOCR failed and Tesseract fallback is disabled"
        )

    # STEP 2: Optional Tesseract fallback.
    if settings.tesseract_cmd:
        pytesseract.pytesseract.tesseract_cmd = (
            settings.tesseract_cmd
        )

    try:
        with Image.open(image_path) as image:
            image = image.convert("RGB")
            variants = _build_ocr_variants(image)

        configurations = [
            "--oem 1 --psm 11",
            "--oem 1 --psm 6",
            "--oem 1 --psm 4",
            "--oem 1 --psm 12",
        ]

        results = []

        for variant in variants:
            for config in configurations:
                candidate = _read_candidate(
                    variant,
                    config,
                )

                if candidate.text:
                    results.append(candidate)

        valid_results = [
            result
            for result in results
            if result.confidence is not None
        ]

        if not valid_results:
            raise OCRProcessingError(
                "OCR processing failed: no usable text"
            )

        best_result = max(
            valid_results,
            key=_candidate_score,
        )

        return OCRResult(
            text=best_result.text,
            confidence=best_result.confidence,
            candidates=tuple(
                result.text for result in results
            ),
            candidate_results=tuple(results),
        )

    except OCRProcessingError:
        raise

    except Exception as exc:
        raise OCRProcessingError(
            f"Tesseract OCR processing failed: {exc}"
        ) from exc
