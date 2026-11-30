
"""Position-aware multilingual PaddleOCR worker for PCCIS."""

import json
import sys
import tempfile
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path

import cv2
import numpy as np
from paddleocr import PaddleOCR


def load_image(image_path):
    image = cv2.imread(str(image_path))

    if image is None:
        raise ValueError(f"Cannot read image: {image_path}")

    height, width = image.shape[:2]

    if max(height, width) > 3000:
        scale = 3000 / max(height, width)
        image = cv2.resize(
            image,
            None,
            fx=scale,
            fy=scale,
            interpolation=cv2.INTER_AREA,
        )

    return image


def upscale(image, factor=1.5):
    return cv2.resize(
        image,
        None,
        fx=factor,
        fy=factor,
        interpolation=cv2.INTER_CUBIC,
    )



def create_variants(image):
    """
    Stable baseline: run PaddleOCR on the original image only.
    Avoid repeated predictions on crops and enhanced variants.
    """
    return [
        ("original", image, 1.0, 0, 0),
    ]


    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    enlarged = upscale(gray, 1.5)

    clahe = cv2.createCLAHE(
        clipLimit=2.0,
        tileGridSize=(8, 8),
    )

    enhanced = clahe.apply(enlarged)

    variants.append((
        "contrast_enhanced",
        cv2.cvtColor(enhanced, cv2.COLOR_GRAY2BGR),
        1.5,
        0,
        0,
    ))

    denoised = cv2.fastNlMeansDenoising(
        enhanced,
        None,
        h=6,
        templateWindowSize=7,
        searchWindowSize=21,
    )

    variants.append((
        "denoised",
        cv2.cvtColor(denoised, cv2.COLOR_GRAY2BGR),
        1.5,
        0,
        0,
    ))

    # Overlapping crops help detect small printed text.
    overlap_x = int(width * 0.10)
    overlap_y = int(height * 0.10)

    for row in range(3):
        for col in range(2):
            x1 = max(
                0,
                int(col * width / 2) - overlap_x,
            )
            x2 = min(
                width,
                int((col + 1) * width / 2) + overlap_x,
            )
            y1 = max(
                0,
                int(row * height / 3) - overlap_y,
            )
            y2 = min(
                height,
                int((row + 1) * height / 3) + overlap_y,
            )

            crop = image[y1:y2, x1:x2]

            if crop.size:
                variants.append((
                    f"region_{row}_{col}",
                    upscale(crop, 1.5),
                    1.5,
                    x1,
                    y1,
                ))

    return variants


def get_item_data(item):
    """Read PaddleOCR 3.x result data safely."""

    data = item.json

    if callable(data):
        data = data()

    if isinstance(data, str):
        data = json.loads(data)

    if not isinstance(data, dict):
        return {}

    if isinstance(data.get("res"), dict):
        data = data["res"]

    return data


def polygon_to_box(polygon, scale, offset_x, offset_y):
    """Map a detected polygon back to original image coordinates."""

    try:
        points = np.asarray(
            polygon,
            dtype=float,
        ).reshape(-1, 2)

        if len(points) < 2:
            return None

        x1 = float(points[:, 0].min()) / scale + offset_x
        y1 = float(points[:, 1].min()) / scale + offset_y
        x2 = float(points[:, 0].max()) / scale + offset_x
        y2 = float(points[:, 1].max()) / scale + offset_y

        return [x1, y1, x2, y2]

    except (TypeError, ValueError, IndexError):
        return None


def parse_result(results, scale=1.0, offset_x=0, offset_y=0):
    """Extract recognized text, confidence and mapped positions."""

    lines = []

    for item in results:
        data = get_item_data(item)

        texts = data.get("rec_texts", [])
        scores = data.get("rec_scores", [])

        polygons = data.get("rec_polys")

        if polygons is None:
            polygons = data.get("dt_polys")

        boxes = data.get("rec_boxes")

        for index, raw_text in enumerate(texts):
            text = str(raw_text).strip()

            if not text:
                continue

            confidence = None

            if index < len(scores):
                try:
                    confidence = float(scores[index])
                except (TypeError, ValueError):
                    pass

            box = None

            if polygons is not None and index < len(polygons):
                box = polygon_to_box(
                    polygons[index],
                    scale,
                    offset_x,
                    offset_y,
                )

            elif boxes is not None and index < len(boxes):
                try:
                    raw_box = np.asarray(
                        boxes[index],
                        dtype=float,
                    ).reshape(-1)

                    if len(raw_box) >= 4:
                        box = [
                            raw_box[0] / scale + offset_x,
                            raw_box[1] / scale + offset_y,
                            raw_box[2] / scale + offset_x,
                            raw_box[3] / scale + offset_y,
                        ]
                except (TypeError, ValueError, IndexError):
                    pass

            lines.append({
                "text": text,
                "confidence": confidence,
                "box": box,
            })

    return lines


def normalize_line(text):
    """Unicode-aware normalization."""

    text = unicodedata.normalize(
        "NFKC",
        text,
    ).casefold()

    return "".join(
        char
        for char in text
        if unicodedata.category(char)[0] in ("L", "N")
    )


def box_overlap(first, second):
    """Calculate intersection-over-union of two boxes."""

    if first is None or second is None:
        return 0.0

    ax1, ay1, ax2, ay2 = first
    bx1, by1, bx2, by2 = second

    intersection_x = max(
        0.0,
        min(ax2, bx2) - max(ax1, bx1),
    )
    intersection_y = max(
        0.0,
        min(ay2, by2) - max(ay1, by1),
    )

    intersection = intersection_x * intersection_y

    area_a = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
    area_b = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)

    union = area_a + area_b - intersection

    if union <= 0:
        return 0.0

    return intersection / union


def is_duplicate(first, second):
    first_text = normalize_line(first["text"])
    second_text = normalize_line(second["text"])

    if not first_text or not second_text:
        return False

    # Without coordinates, only remove exact duplicates.
    if first["box"] is None or second["box"] is None:
        return first_text == second_text

    overlap = box_overlap(
        first["box"],
        second["box"],
    )

    if overlap < 0.15:
        return False

    if first_text == second_text:
        return True

    # Short numbers and dates need conservative matching.
    if min(len(first_text), len(second_text)) < 12:
        return False

    similarity = SequenceMatcher(
        None,
        first_text,
        second_text,
    ).ratio()

    return similarity >= 0.85


def line_score(line):
    confidence = line["confidence"]

    if confidence is None:
        return -1.0

    return confidence


def combine_lines(candidate_texts):
    """Merge crop results without losing original reading positions."""

    selected = []

    for candidate in candidate_texts:
        for line in candidate["lines"]:
            duplicate_index = None

            for index, existing in enumerate(selected):
                if is_duplicate(line, existing):
                    duplicate_index = index
                    break

            if duplicate_index is None:
                selected.append(line.copy())
                continue

            existing = selected[duplicate_index]

            if line_score(line) > line_score(existing):
                selected[duplicate_index] = line.copy()

    # Sort using original image positions.
    positioned = [
        line for line in selected
        if line["box"] is not None
    ]

    unpositioned = [
        line for line in selected
        if line["box"] is None
    ]

    positioned.sort(
        key=lambda line: (
            (line["box"][1] + line["box"][3]) / 2,
            line["box"][0],
        )
    )

    # Keep unpositioned results after positioned results.
    return positioned + unpositioned


def main():
    if len(sys.argv) < 2:
        raise ValueError("Image path is required")

    image_path = sys.argv[1]
    image = load_image(image_path)

    # PaddleOCR 3.7 multilingual Latin-script model.
    ocr = PaddleOCR(
        use_textline_orientation=True,
        lang="en",
    )

    variants = create_variants(image)

    candidate_texts = []
    errors = []

    with tempfile.TemporaryDirectory() as temp_dir:
        for name, variant, scale, offset_x, offset_y in variants:
            variant_path = Path(temp_dir) / f"{name}.jpg"

            saved = cv2.imwrite(
                str(variant_path),
                variant,
                [cv2.IMWRITE_JPEG_QUALITY, 98],
            )

            if not saved:
                errors.append(f"{name}: image save failed")
                continue

            try:
                results = ocr.predict(
                    input=str(variant_path),
                )

                lines = parse_result(
                    results,
                    scale=scale,
                    offset_x=offset_x,
                    offset_y=offset_y,
                )

                if lines:
                    candidate_texts.append({
                        "name": name,
                        "text": "\n".join(
                            line["text"] for line in lines
                        ),
                        "lines": lines,
                    })

                print(
                    f"OCR_OK [{name}]: {len(lines)} lines",
                    file=sys.stderr,
                )

            except Exception as exc:
                errors.append(f"{name}: {exc}")

                print(
                    f"OCR_ERROR [{name}]: {exc}",
                    file=sys.stderr,
                )

    merged_lines = combine_lines(candidate_texts)

    final_text = "\n".join(
        line["text"] for line in merged_lines
    )

    valid_scores = [
        line["confidence"]
        for line in merged_lines
        if line["confidence"] is not None
    ]

    confidence = (
        sum(valid_scores) / len(valid_scores)
        if valid_scores else None
    )

    output = {
        "text": final_text,
        "confidence": confidence,
        "candidate_texts": [
            {
                "name": item["name"],
                "text": item["text"],
            }
            for item in candidate_texts
        ],
        "variant_errors": errors,
    }

    print(
        "PCCIS_OCR_RESULT:"
        + json.dumps(
            output,
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    try:
        main()

    except Exception as exc:
        print(
            "PCCIS_OCR_ERROR:" + str(exc),
            file=sys.stderr,
        )
        sys.exit(1)
