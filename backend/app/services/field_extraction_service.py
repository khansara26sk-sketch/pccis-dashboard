
"""Extract important product fields from OCR text."""

from dataclasses import dataclass, field
from datetime import datetime
import re

from app.services.ocr_service import OCRCandidate


@dataclass(frozen=True)
class ExtractedProductFields:
    product_name: str | None
    batch_number: str | None
    manufacturing_date: str | None
    expiry_date: str | None
    manufacturer: str | None = None
    address: str | None = None
    net_quantity: str | None = None
    mrp: str | None = None
    consumer_care: str | None = None
    country_of_origin: str | None = None
    field_confidences: dict[str, float | None] = field(default_factory=dict)


# -------------------------------------------------------------------
# Patterns
# -------------------------------------------------------------------

DATE_PATTERN = re.compile(
    r"\b(?:"
    r"\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}"
    r"|\d{4}[/.-]\d{1,2}[/.-]\d{1,2}"
    r"|\d{1,2}[/.-]\d{4}"
    r")\b"
)

QUANTITY_PATTERN = re.compile(
    r"\d+(?:\.\d+)?\s*"
    r"(?:mg|mcg|µg|kg|g(?:ms?)?|ml|l|litre|liter|ltr)\b",
    re.IGNORECASE,
)

MRP_PATTERN = re.compile(
    r"^(?:(?:₹|rs\.?|inr)\s*)?\d+(?:[.,]\d{1,2})?$",
    re.IGNORECASE,
)

BATCH_PATTERN = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9 /-]{1,29}$"
)

STRICT_BATCH_PATTERN = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9/-]{1,29}$"
)

DATE_FORMATS = [
    "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y",
    "%d/%m/%y", "%d-%m-%y", "%d.%m.%y",
    "%m/%Y", "%m-%Y", "%m.%Y",
    "%m/%y", "%m-%y",
    "%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d",
]

PARTIAL_DATE_PATTERN = re.compile(
    r"^(?:0?[1-9]|1[0-2])(?:[/-](?:\d{2}|\d{4})|\.\d{4})$"
)


# -------------------------------------------------------------------
# Labels
# -------------------------------------------------------------------

ALL_LABELS = [
    r"product\s*name",
    r"item\s*name",
    r"product\s*description",
    r"product(?!\s+of\b)\b",

    r"batch\s*(?:no|number)?",
    r"b[\s.]*no[\s.]*",
    r"lot\s*(?:no|number)?",

    r"manufacturing\s*date",
    r"date\s*of\s*manufacture",
    r"date\s*of\s*mfg",
    r"date\s*of\s*mfd",
    r"manufactured",
    r"mfg[\s.,]*date",
    r"mfd[\s.,]*date",
    r"mfg(?![\s.]*by)",
    r"mfd(?![\s.]*by)",



    r"expiry\s*date",
    r"expiration\s*date",
    r"date\s*of\s*expiry",
    r"best\s*before",
    r"use\s*(?:before|by)|useby",

    r"manufactured\s*&\s*marketed\s*by",
    r"manufactured\s*by",
    r"mfd\.?\s*by",
    r"mfg\.?\s*by",
    r"marketed\s*by",
    r"packed\s*by",
    r"imported\s*by",
    r"manufacturer",

    r"registered\s*address",
    r"manufacturing\s*address",
    r"factory\s*address",
    r"address",

    r"net[\s.]*(?:quantity|weight|content|qty|wt)\b",
    r"maximum\s*retail\s*price",
    r"max(?:imum)?[\s.]*retail[\s.]*price",
    r"[wm]ax[\s.]*retail[\s.]*price",
    r"m\.?r\.?p\.?",
    r"mrp",
    r"retail\s*price",

    r"consumer\s*care",
    r"customer\s*care",
    r"consumer\s*complaint",
    r"customer\s*service",
    r"helpline",

    r"email",
    r"website",
    r"phone",
    r"telephone",
    r"contact\s*us",
    r"call\s*at",

    r"country\s*of\s*origin",
    r"made\s*in",
    r"product\s+of",

    r"pin\s*code",
    r"pin\b",
]


def get_field_status(
    field_name: str,
    value: str | None,
    *,
    manually_corrected: bool = False,
) -> str:
    """Determine whether an extracted field needs manual review."""

    if manually_corrected:
        return "verified" if value else "not_detected"

    if not value or not value.strip():
        return "not_detected"

    value = value.strip()

    if field_name in {"manufacturing_date", "expiry_date"}:
        if PARTIAL_DATE_PATTERN.fullmatch(value):
            return "needs_review"

        for date_format in DATE_FORMATS:
            try:
                datetime.strptime(value, date_format)
                return "extracted"
            except ValueError:
                continue
        return "needs_review"

    if field_name == "net_quantity":
        return (
            "extracted"
            if QUANTITY_PATTERN.fullmatch(value)
            else "needs_review"
        )

    if field_name == "mrp":
        try:
            num = float(value.replace(",", "."))
            if num <= 0:
                return "needs_review"
        except (ValueError, TypeError):
            return "needs_review"

        return (
            "extracted"
            if MRP_PATTERN.fullmatch(value)
            else "needs_review"
        )

    if field_name == "batch_number":
        invalid_values = {"rs", "re", "mrp", "usp", "and", "or"}

        if value.lower().rstrip(".") in invalid_values:
            return "needs_review"

        if " " in value:
            return (
                "needs_review"
                if BATCH_PATTERN.fullmatch(value)
                and any(c.isdigit() for c in value)
                else "needs_review"
            )

        return (
            "extracted"
            if STRICT_BATCH_PATTERN.fullmatch(value)
            and any(c.isdigit() for c in value)
            else "needs_review"
        )

    return "extracted"


# -------------------------------------------------------------------
# Shared label extraction
# -------------------------------------------------------------------

def _extract_label_value(text: str, labels: list[str]) -> str | None:
    """Extract a labelled value, stopping at another known field label."""

    # Use the supplied labels exactly as written. The previous implementation
    # accidentally appended another "name" to the product-name regex, turning
    # ``product\\s*name`` into ``product\\s*name\\s*name``.
    current_pattern = "|".join(
        sorted(labels, key=len, reverse=True)
    )
    boundary_pattern = "|".join(
        sorted(ALL_LABELS, key=len, reverse=True)
    )

    pattern = (
        rf"(?i)(?<!\w)(?:{current_pattern})"
        rf"(?!\w)\s*[:.,\-#]?\s*"
        rf"(.*?)"
        rf"(?=\s*(?:\||\n|\r|"
        rf"(?<!\w)(?:{boundary_pattern})(?!\w)"
        rf"\s*[:.,\-#]?)|$)"
    )

    match = re.search(
        pattern,
        text,
        re.IGNORECASE | re.DOTALL,
    )

    if not match:
        return None

    value = match.group(1).strip(" \t\r\n:.,-#|")
    return value or None


# -------------------------------------------------------------------
# Date extraction
# -------------------------------------------------------------------

def _extract_date(
    text: str,
    labels: list[str],
    field_name: str = "manufacturing_date",
) -> str | None:

    if field_name == "expiry_date":
        preceding_candidate = _extract_preceding_use_by_date(text)
        if (
            preceding_candidate
            and get_field_status(field_name, preceding_candidate) != "not_detected"
        ):
            return preceding_candidate

    raw_value = _extract_label_value(text, labels)

    if not raw_value:
        return None

    match = DATE_PATTERN.search(raw_value[:80])
    if match:
        candidate = match.group(0)
        if get_field_status(field_name, candidate) != "not_detected":
            return candidate

    if field_name == "manufacturing_date":
        lines = text.splitlines()
        label_pattern = re.compile(
            r"(?i)^\s*(?:manufacturing\s*date|date\s*of\s*(?:manufacture|mfg|mfd)"
            r"|manufactured|mfg(?:[\s.,]*date)?|mfd(?:[\s.,]*date)?"
            r")\s*[:.,\-]*\s*$"
        )
        for label_index, line in enumerate(lines):
            if not label_pattern.fullmatch(line.strip()):
                continue
            for candidate_index in (label_index + 1, label_index + 2):
                if candidate_index >= len(lines):
                    break
                candidate_line = lines[candidate_index].strip()
                if not candidate_line:
                    continue
                if candidate_index == label_index + 2:
                    intervening = lines[label_index + 1].strip()
                    if (
                        not intervening
                        or len(intervening) > 12
                        or DATE_PATTERN.search(intervening)
                    ):
                        continue
                candidate_match = DATE_PATTERN.fullmatch(candidate_line)
                if candidate_match:
                    candidate = candidate_match.group(0)
                    if get_field_status(field_name, candidate) != "not_detected":
                        return candidate

    return None


DATE_CONTEXT_LABELS = (
    r"manufacturing\s*date|date\s*of\s*manufacture|date\s*of\s*mfg|"
    r"date\s*of\s*mfd|mfg[\s.,]*date|mfd[\s.,]*date|mfg|mfd|"
    r"packed\s*date|packing\s*date|date\s*of\s*packing|date\s*of\s*pkd|"
    r"pkd\.?|expiry\s*date|expiration\s*date|date\s*of\s*expiry|"
    r"best\s*before|use\s*(?:before|by)|useby"
)
DATE_CONTEXT_LABEL_PATTERN = re.compile(
    rf"(?i)(?<!\w)(?:{DATE_CONTEXT_LABELS})(?!\w)"
)
DATE_CONTEXT_LABEL_LINE_PATTERN = re.compile(
    rf"(?i)^\s*(?:{DATE_CONTEXT_LABELS})\s*[:.,\-]?\s*$"
)
USE_BY_LABEL_LINE_PATTERN = re.compile(
    r"(?i)^\s*(?:use\s*(?:before|by)|useby)\s*[:.,\-]?\s*$"
)


def _date_has_explicit_context(
    lines: list[str],
    line_index: int,
    date_start: int,
) -> bool:
    if DATE_CONTEXT_LABEL_PATTERN.search(lines[line_index][:date_start]):
        return True

    for offset in (1, 2):
        candidate_index = line_index - offset
        if candidate_index < 0:
            break

        if offset == 2:
            intervening = lines[line_index - 1].strip()
            if intervening and (
                len(intervening) > 12
                or DATE_CONTEXT_LABEL_LINE_PATTERN.fullmatch(intervening)
                or DATE_PATTERN.search(intervening)
            ):
                continue

        candidate = lines[candidate_index].strip()
        if DATE_CONTEXT_LABEL_LINE_PATTERN.fullmatch(candidate) is not None:
            return True

    return False


def _extract_preceding_use_by_date(text: str) -> str | None:
    """Use a preceding date only when nearby date evidence is unambiguous."""

    lines = text.splitlines()
    for label_index, line in enumerate(lines):
        if not USE_BY_LABEL_LINE_PATTERN.fullmatch(line.strip()):
            continue

        date_index = label_index - 1
        while date_index >= 0 and not lines[date_index].strip():
            date_index -= 1
        if date_index < 0:
            continue

        date_line = lines[date_index].strip(" \t:.,;")
        date_match = DATE_PATTERN.fullmatch(date_line)
        if not date_match:
            continue

        date_start = lines[date_index].find(date_match.group(0))
        if _date_has_explicit_context(lines, date_index, date_start):
            continue

        ambiguous = False
        for other_index in range(max(0, label_index - 3), label_index):
            if other_index == date_index:
                continue
            for other_match in DATE_PATTERN.finditer(lines[other_index]):
                if not _date_has_explicit_context(
                    lines,
                    other_index,
                    other_match.start(),
                ):
                    ambiguous = True
                    break
            if ambiguous:
                break

        if not ambiguous:
            return date_match.group(0)

    return None


# -------------------------------------------------------------------
# Quantity extraction
# -------------------------------------------------------------------

def _extract_quantity(text: str) -> str | None:
    """Extract net quantity from an explicit label or a packaging block."""

    raw_value = _extract_label_value(
        text,
        [r"net[\s.]*(?:quantity|weight|content|qty|wt)\b"],
    )

    if raw_value:
        first_line = raw_value.splitlines()[0].strip()
        promo_pattern = re.compile(
            r"(?i)\b\d+(?:\.\d+)?\s*"
            r"(?:mg|mcg|µg|kg|g(?:ms?)?|ml|l|litre|liter|ltr)"
            r"\s*\+\s*\d+(?:\.\d+)?\s*"
            r"(?:mg|mcg|µg|kg|g(?:ms?)?|ml|l|litre|liter|ltr)?"
            r"(?:\s*(?:extra|free|bonus)s?)?"
        )
        promo_match = promo_pattern.search(first_line)
        if promo_match:
            return promo_match.group(0).strip()
        match = QUANTITY_PATTERN.search(first_line[:50])
        if match:
            return match.group(0).strip()

    # Some packages print the net quantity beside batch/packing information
    # without a "Net Quantity" label. Accept that value only when it is in a
    # compact packaging block immediately before/after a date/batch label.
    lines = [line.strip() for line in text.splitlines()]
    packaging_marker = re.compile(
        r"(?i)\b(?:batch\s*(?:no|number)?|lot\s*(?:no|number)?|"
        r"pkg\.?\s*date|packing\s*date|mfg\.?\s*date)\b"
    )
    for index, line in enumerate(lines):
        if not line or len(line) > 45:
            continue
        match = QUANTITY_PATTERN.search(line)
        if not match:
            continue
        # Ignore ordinary recipe/nutrition quantities unless a nearby
        # packaging marker provides context.
        nearby = " ".join(lines[max(0, index - 1): min(len(lines), index + 3)])
        if packaging_marker.search(nearby):
            candidate = match.group(0).strip()
            if get_field_status("net_quantity", candidate) == "extracted":
                return candidate

    return None


# -------------------------------------------------------------------
# MRP extraction
# -------------------------------------------------------------------



def _extract_mrp(text: str) -> str | None:
    raw_value = _extract_label_value(
        text,
        [
            r"maximum\s*retail\s*price",
            r"max(?:imum)?[\s.]*retail[\s.]*price",
            r"[wm]ax[\s.]*retail[\s.]*price",
            r"mrp",
            r"retail\s*price",
        ],
    )

    if not raw_value:
        return None

    cleaned = raw_value.splitlines()[0].strip()

    # Correct common OCR decimal substitutions.
    cleaned = re.sub(
        r"(\d+)[.\s][oO]{2}\b",
        r"\1.00",
        cleaned,
    )

    cleaned = re.sub(
        r"(?i)(\d+)\s*[oO]\s*(\d{1,2})\b",
        r"\1.0\2",
        cleaned,
    )

    # Remove currency symbols and OCR noise.
    cleaned = re.sub(
        r"(?i)^\s*(?:₹|rs\.?|inr)\s*",
        "",
        cleaned,
    )
    cleaned = cleaned.lstrip(" :. =~*®-")

    match = re.search(
        r"(?<!\d)(\d{1,7}(?:[.,]\d{1,2})?)(?!\d)",
        cleaned,
    )

    if not match:
        return None

    return match.group(1).replace(",", ".")




# -------------------------------------------------------------------
# Batch number extraction
# -------------------------------------------------------------------

def _extract_batch(text: str) -> str | None:
    """Extract labelled batch identifiers while rejecting explanatory prose."""

    label_pattern = re.compile(
        r"(?i)(?<!\w)(?:"
        r"batch(?:\s*(?:no|number)\.?)?"
        r"|lot(?:\s*(?:no|number)\.?)?"
        r"|b\s*\.?\s*no\.?"
        r")\s*[:#.-]?\s*"
    )

    invalid_tokens = {
        "indicates", "represents", "character", "characters",
        "manufacturing", "manufactured", "unit", "printed",
        "packaging", "material", "details",
    }

    boundary_pattern = re.compile(
        r"(?i)\b(?:pkd|mfg|mfd|mrp|expiry|"
        r"use\s*by|best\s*before|manufacturing|"
        r"consumer\s*care|manufacturer|phone|email)\b"
    )

    for match in label_pattern.finditer(text):
        raw_value = text[match.end():match.end() + 60]

        raw_value = raw_value.split("|", 1)[0]
        raw_value = raw_value.splitlines()[0]

        boundary = boundary_pattern.search(raw_value)

        if boundary:
            raw_value = raw_value[:boundary.start()]

        candidate = raw_value.strip(" :.,;-()[]{}'\"")

        if not candidate or len(candidate) > 30:
            continue

        if not BATCH_PATTERN.fullmatch(candidate):
            continue

        words = candidate.split()

        if any(
            word.lower().strip(".,:") in invalid_tokens
            for word in words
        ):
            continue

        if not any(char.isdigit() for char in candidate):
            continue

        return candidate

    return None


# -------------------------------------------------------------------
# Manufacturer extraction
# -------------------------------------------------------------------

def _extract_manufacturer(text: str) -> str | None:
    """Extract manufacturer name from labelled or corporate-name text."""

    raw_value = _extract_label_value(
        text,
        [
            r"manufactured\s*&\s*marketed\s*by",
            r"manufactured\s*by",
            r"mfd\.?\s*by",
            r"mfg\.?\s*by",
            r"packed\s*by",
            r"imported\s*by",
            r"manufacturer",
        ],
    )

    if raw_value:
        first_line = raw_value.splitlines()[0].strip(" :.,-'\"")

        words = [
            word.lower().strip(" :.,-'\"")
            for word in first_line.split()
        ]

        if (
            len(first_line) >= 4
            and any(char.isalpha() for char in first_line)
            and words
            and words[0] not in {"or", "and", "email", "phone"}
        ):
            return first_line[:60].strip(" :.,-")

    normalized_text = re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()
    marketer_brand_owner_context = re.search(
        r"(?i)\b(?:marketed(?:\s+by)?|brand\s+owned(?:\s+by)?)\b",
        normalized_text,
    )
    if marketer_brand_owner_context:
        return None

    company_pattern = re.compile(
        r"\b([A-Z][A-Za-z0-9&.,'()\s]{2,60}?"
        r"(?:PVT\.?\)?\s*LTD\.?|"
        r"PRIVATE\s*LIMITED|"
        r"PRI\s*VATE\s*LIMITED|"
        r"LIMITED|"
        r"LTD\.?|"
        r"LLP|"
        r"PVT\.?))",
        re.IGNORECASE,
    )
    role_only_company_pattern = re.compile(
        r"(?i)\b(?:marketed\s+by|brand\s+owned\s+by)\b"
    )
    role_heading_pattern = re.compile(
        r"(?i)^\s*(?:marketed\s+by|brand\s+owned\s+by)\s*[:.,-]?\s*$"
    )
    lines = text.splitlines()

    for line_index, line in enumerate(lines):
        line = line.strip(" :.,-|")
        normalized_line = re.sub(
            r"[^a-z0-9]+",
            " ",
            line.lower(),
        ).strip()

        if (
            not line
            or re.search(r"(?i)pkg\.?\s*material", line)
            or role_only_company_pattern.search(line)
            or re.search(
                r"(?i)\b(?:marketed by|brand owned by)\b",
                normalized_line,
            )
        ):
            continue

        preceding_lines = []
        previous_index = line_index - 1
        while previous_index >= 0 and len(preceding_lines) < 3:
            preceding_line = lines[previous_index].strip()
            if preceding_line:
                preceding_lines.append(preceding_line)
            previous_index -= 1

        role_context = False
        for line_count in range(1, len(preceding_lines) + 1):
            normalized_context = re.sub(
                r"[^a-z0-9]+",
                " ",
                " ".join(reversed(preceding_lines[:line_count])).lower(),
            ).strip()
            if re.search(
                r"(?i)\b(?:marketed by|brand owned by)\b",
                normalized_context,
            ):
                role_context = True
                break
        if role_context:
            continue

        match = company_pattern.search(line)

        if match:
            candidate = match.group(1).strip(" :.,-")

            candidate = re.sub(
                r"(?i)^(?:consumer care cell|customer care cell|"
                r"ted|cell|of|the|by|at|for|from|and)\s+",
                "",
                candidate,
            ).strip(" :.,-")

            if len(candidate) >= 5 and not candidate.lower().startswith("re."):
                return candidate

    return None


# -------------------------------------------------------------------
# Address extraction
# -------------------------------------------------------------------

def _extract_address(text: str) -> str | None:
    """Extract an identifiable company address without assigning its role."""

    # Prefer the address block following a manufacturer/packer heading.
    lines = [line.strip(" :.,-|") for line in text.splitlines()]
    manufacturer_heading = re.compile(
        r"(?i)\b(?:manufactured|manufacture|packed|manufacturer)"
        r"(?:\s*&\s*packed)?\s*(?:and\s*)?(?:by)?\s*:?\s*$"
    )
    stop_block = re.compile(
        r"(?i)\b(?:customer\s*care|consumer\s*care|email|e-mail|"
        r"website|www\.|phone|fssai|ingredients|nutrition)\b"
    )
    for index, line in enumerate(lines):
        if not manufacturer_heading.search(line):
            continue
        block = []
        for candidate in lines[index + 1:index + 9]:
            if not candidate:
                if block:
                    break
                continue
            if stop_block.search(candidate):
                break
            # The first line is normally the company name; address lines
            # follow it. Keep the complete contiguous block, then remove
            # the company line below.
            block.append(candidate)
        if len(block) >= 2:
            address_lines = block[1:]
            address = ", ".join(part.strip(" ,.;") for part in address_lines if part)
            if len(address) >= 10:
                return address[:300].strip(" ,.;")

    raw_value = _extract_label_value(
        text,
        [
            r"registered\s*address",
            r"manufacturing\s*address",
            r"factory\s*address",
            r"address",
        ],
    )

    if raw_value:
        address_lines = []
        for line in raw_value.splitlines():
            line = line.strip(" :.,-|")
            if not line or stop_block.search(line):
                break
            address_lines.append(line)
        address = ", ".join(address_lines)
        if len(address) >= 5:
            return address[:300].strip(" :.,-")

    meta_exclude = re.compile(
        r"(?i)\b(?:mrp|retail\s*price|net\s*(?:weight|wt|qty|quantity)|"
        r"batch|b\.?no|mfg|pkd|use\s*by|best\s*before|"
        r"nutrition|energy)\b"
    )
    pin_pattern = re.compile(r"\b(?:[A-Z]{2}[-\s]?)?[1-8]\d{5}\b")
    addr_kw_pattern = re.compile(
        r"(?i)\b(?:north\s*level\s*crossin[g]?|industrial\s*area|"
        r"plot\s*no\.?|sector\s*\d+|road|marg|vile\s*parle|"
        r"mumbai|delhi|kolkata|chennai|bangalore|bengaluru|"
        r"noida|gurgaon|gurugram|ghaziabad|faridabad|"
        r"halol|godhra|pratappura|gujarat)\b"
    )
    city_continuation_pattern = re.compile(
        r"(?i)^(?:new\s+)?(?:delhi|mumbai|kolkata|chennai|bangalore|"
        r"bengaluru|noida|gurgaon|gurugram|ghaziabad|faridabad)\b"
        r"(?:\s*[-,]\s*(?:[A-Z]{2}[-\s]?)?[1-8]\d{5})?"
        r"(?:\s*,?\s*india)?$"
    )
    for line_index, line in enumerate(lines):
        if len(line) < 10 or meta_exclude.search(line):
            continue
        if pin_pattern.search(line) or addr_kw_pattern.search(line):
            if re.search(r"(?i)fssai|lic\b|regn", line):
                continue
            cleaned = re.sub(
                r"\s*\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b.*$",
                "",
                line,
            ).strip(" :.,-")

            # OCR may place the manufacturer company name and its address
            # on the same line. If a legal company suffix appears before a
            # recognized address landmark, return only the address portion.
            address_start = addr_kw_pattern.search(cleaned)
            if address_start and re.search(
                r"(?i)\b(?:PVT\.?\s*LTD\.?|PRIVATE\s+LIMITED|"
                r"LIMITED|LTD\.?|LLP)\b",
                cleaned[:address_start.start()],
            ):
                cleaned = cleaned[address_start.start():].strip(" :.,-")

            if len(cleaned) >= 5:
                address_parts = [cleaned[:120].strip(" :.,-")]
                for continuation in lines[line_index + 1:line_index + 3]:
                    if (
                        not continuation
                        or stop_block.search(continuation)
                        or meta_exclude.search(continuation)
                        or not city_continuation_pattern.fullmatch(continuation)
                    ):
                        break
                    address_parts.append(continuation.strip(" :.,-|"))
                return ", ".join(address_parts)[:300].strip(" :.,-")
    return None


# -------------------------------------------------------------------
# Consumer care
# -------------------------------------------------------------------

def _extract_consumer_care(text: str) -> str | None:
    """Extract contact details; combine phone and email for care sections."""

    care_label = re.compile(
        r"(?i)consumer\s*care|customer\s*care|"
        r"consumer\s*complaint|customer\s*service|"
        r"consumer\s*service\s*manager|helpline"
    )
    email_pattern = re.compile(
        r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"
    )
    phone_pattern = re.compile(
        r"(?<!\d)(?:"
        r"\+?91[\s-]?\d{2,4}[\s-]?\d{6,8}|"
        r"0\d{2,4}[\s-]?\d{6,8}|"
        r"[6-9]\d{4}[\s-]?\d{5}|"
        r"1800[\s-]?\d{3}[\s-]?\d{3,4}"
        r")(?!\d)"
    )

    label_match = care_label.search(text)
    if label_match:
        contact_start = label_match.start()
        lines = text.splitlines()
        label_line_index = text[:contact_start].count("\n")
        email_line_index = None

        def is_standalone_email_line(line: str) -> bool:
            email_match = email_pattern.search(line)
            if not email_match:
                return False
            prefix = line[:email_match.start()].strip()
            suffix = line[email_match.end():].strip()
            return not suffix and (
                not prefix
                or re.fullmatch(r"(?i)e-?mail\s*[:.-]?", prefix)
                is not None
            )

        if 0 <= label_line_index < len(lines):
            if (
                label_line_index > 0
                and is_standalone_email_line(lines[label_line_index - 1])
            ):
                email_line_index = label_line_index - 1
            elif (
                label_line_index > 1
                and not lines[label_line_index - 1].strip()
                and is_standalone_email_line(lines[label_line_index - 2])
            ):
                email_line_index = label_line_index - 2
            elif (
                label_line_index > 1
                and re.search(
                    r"(?i)\b(?:contact|call|phone|telephone|helpline|"
                    r"toll[\s-]*free|customer|consumer)\b",
                    lines[label_line_index - 1],
                )
                and is_standalone_email_line(lines[label_line_index - 2])
            ):
                email_line_index = label_line_index - 2

        if email_line_index is not None:
            contact_start = sum(
                len(line) + 1
                for line in lines[:email_line_index]
            )

        contact_text = text[contact_start:contact_start + 400]
        section_end = re.search(
            r"(?i)\b(?:brand\s*owned\s*by|marketed\s*by|"
            r"batch(?:\s*(?:no|number))?|"
            r"net[\s.]*(?:quantity|weight|content|qty|wt)|"
            r"mrp|pkd|mfg|mfd|expiry|use\s*(?:before|by)|useby|"
            r"fssai|ingredients|nutrition|country\s+of\s+origin)\b",
            contact_text,
        )
        if section_end:
            contact_text = contact_text[:section_end.start()]
        email_match = email_pattern.search(contact_text)
        phone_match = phone_pattern.search(contact_text)
        values = []
        if phone_match:
            values.append(phone_match.group(0).strip())
        if email_match:
            values.append(email_match.group(0))
        if values:
            return " | ".join(dict.fromkeys(values))

        preceding_text = text[max(0, label_match.start() - 200):label_match.start()]
        preceding_phone = phone_pattern.search(preceding_text)
        if preceding_phone and re.search(
            r"(?i)\b(?:call|phone|telephone|helpline|contact)\b",
            preceding_text[:preceding_phone.start()],
        ):
            return preceding_phone.group(0).strip()
        return None

    # Keep explicit generic Email:/Phone: contacts without collecting bare values.
    email_match = email_pattern.search(text)
    if email_match:
        email_context = text[
            max(0, email_match.start() - 60):
            min(len(text), email_match.end() + 60)
        ]
        if re.search(
            r"(?i)\b(?:e-?mail|contact|consumer\s*care|customer\s*care|"
            r"customer\s*service|helpline|write\s+to)\b",
            email_context,
        ):
            return email_match.group(0)

    phone_match = phone_pattern.search(text)
    if phone_match:
        phone_context = text[
            max(0, phone_match.start() - 80):
            min(len(text), phone_match.end() + 80)
        ]
        if re.search(
            r"(?i)\b(?:call|phone|telephone|contact|helpline|"
            r"toll[\s-]*free|customer\s*care)\b",
            phone_context,
        ):
            return phone_match.group(0).strip()
    return None


# -------------------------------------------------------------------
# Country of origin
# -------------------------------------------------------------------

def _extract_country(text: str) -> str | None:
    """Extract country from explicit origin wording or a clear address suffix."""

    patterns = [
        r"\bproduct\s+of\s+([A-Za-z][A-Za-z ]{1,25})",
        r"\bmade\s+in\s+([A-Za-z][A-Za-z ]{1,25})",
        r"\bcountry\s+of\s+origin\s*[:\-]?\s*([A-Za-z][A-Za-z ]{1,25})",
    ]
    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            value = match.group(1).strip(" \t\r\n:.,-|")
            value = re.split(
                r"(?i)\b(?:batch|mrp|pkd|mfg|mfd|manufactured|"
                r"consumer|address|net|ingredients|nutrition)\b",
                value,
            )[0].strip()
            if value:
                return value.split()[0].title()

    # Country may appear as the final token of the manufacturer's address
    # rather than under a dedicated "Country of Origin" label.
    if re.search(r"(?i)\b(?:Gujarat|India)\s*,?\s*India\b", text):
        return "India"
    if re.search(r"(?i),\s*India\s*\.?\s*$", text):
        return "India"
    return None


def _extract_product_name(text: str) -> str | None:
    """Extract a labelled name or a clearly paired brand and product type."""

    labelled = _extract_label_value(
        text,
        [
            r"product\s*name",
            r"item\s*name",
            r"product\s*description",
            r"product(?!\s+of\b)(?=\s*[:#\-])",
        ],
    )
    if labelled:
        return labelled[:120].strip(" :.,-'\"")

    # Food packages sometimes introduce the title with "Use '...".
    # Capture the complete title up to its closing quote or sentence end.
    use_match = re.search(
        r"(?i)\buse\s+['\"“”]?([A-Z][A-Za-z0-9&'’(), -]{5,120}?)"
        r"(?=['\"“”]|\.\s*(?:\n|$)|\n|$)",
        text,
    )
    if use_match:
        candidate = re.sub(r"\s+", " ", use_match.group(1)).strip(" '\"“”.,-")
        if len(candidate.split()) >= 2:
            return candidate

    title_noise_pattern = re.compile(
        r"(?i)^(?:nutritional\s*inform(?:ation)?|per|"
        r"serve(?:\s*%|[,.:])?|trans|contribution|fat|free|to\s+rda|"
        r"\d+(?:\.\d+)?\s*(?:g|mg|mcg|µg|kg|ml|l|kcal|%)?\)?|"
        r"(?:energy|protein|carbohydrate|sugar|sodium)"
        r"(?:\s*\([^)]*\))?)$"
    )
    brand_pattern = re.compile(r"^[A-Za-z][A-Za-z0-9&'’-]{1,29}$")
    descriptor_pattern = re.compile(
        r"^[A-Z][A-Z0-9&'’/-]*(?:\s+[A-Z][A-Z0-9&'’/-]*){1,3}$"
    )
    product_type_pattern = re.compile(
        r"(?i)\b(?:puffs?|snacks?|chips?|biscuits?|cookies?|namkeen|"
        r"noodles?|cereal|masala|chutney|juice|milk)\b"
    )
    promotional_slogan_pattern = re.compile(
        r"(?i)^(?:bring\s+home\b|"
        r"get\s+(?:your|the)\b|"
        r"(?:enjoy|taste|try)\s+(?:the|our)\b|"
        r"(?:discover|experience)\s+(?:the|our)\b|made\s+for\b)"
    )
    lines = [line.strip() for line in text.splitlines()[:20]]
    for brand_index, brand in enumerate(lines):
        if (
            not brand_pattern.fullmatch(brand)
            or not any(character.islower() for character in brand)
            or title_noise_pattern.fullmatch(brand)
        ):
            continue

        for descriptor_index in range(
            brand_index + 1,
            min(brand_index + 9, len(lines)),
        ):
            descriptor = lines[descriptor_index]
            if not descriptor:
                continue
            if title_noise_pattern.fullmatch(descriptor):
                continue
            if (
                descriptor_pattern.fullmatch(descriptor)
                and product_type_pattern.search(descriptor)
                and not promotional_slogan_pattern.match(descriptor)
            ):
                return f"{brand} {descriptor}"
            break

    return None


# -------------------------------------------------------------------
# Extract all fields from one OCR result
# -------------------------------------------------------------------

def _extract_single_result(text: str) -> ExtractedProductFields:

    return ExtractedProductFields(
        product_name=_extract_product_name(text),

        batch_number=_extract_batch(text),

        manufacturing_date=_extract_date(
            text,
            [
                r"manufacturing\s*date",
                r"date\s*of\s*manufacture",
                r"date\s*of\s*mfg",
                r"date\s*of\s*mfd",

                r"manufactured",
                r"mfg[\s.,]*date",
                r"mfd[\s.,]*date",

                r"mfg",
                r"mfd",


            ],
            field_name="manufacturing_date",
        ),

        expiry_date=_extract_date(
            text,
            [
                r"expiry\s*date",
                r"expiration\s*date",
                r"date\s*of\s*expiry",
                r"best\s*before",
                r"use\s*(?:before|by)|useby",
            ],
            field_name="expiry_date",
        ),

        manufacturer=_extract_manufacturer(text),
        address=_extract_address(text),
        net_quantity=_extract_quantity(text),
        mrp=_extract_mrp(text),
        consumer_care=_extract_consumer_care(text),
        country_of_origin=_extract_country(text),
    )


# -------------------------------------------------------------------
# Candidate selection
# -------------------------------------------------------------------

def _choose_field(
    field_name: str,
    results: list[tuple[ExtractedProductFields, float | None]],
) -> str | None:
    """Choose a field using validation and OCR confidence."""

    extracted_candidates: list[tuple[str, float]] = []
    needs_review_candidates: list[tuple[str, float]] = []

    for extracted_fields, confidence in results:

        value = getattr(extracted_fields, field_name, None)

        if not value or not str(value).strip():
            continue

        value = str(value).strip()
        status = get_field_status(field_name, value)

        if status == "not_detected":
            continue

        weight = confidence if confidence is not None else 0.0

        if status == "extracted":
            extracted_candidates.append((value, weight))

        elif status == "needs_review":
            needs_review_candidates.append((value, weight))

    candidates = (
        extracted_candidates
        if extracted_candidates
        else needs_review_candidates
    )

    if not candidates:
        return None

    scores: dict[str, dict[str, float]] = {}

    for value, confidence in candidates:

        if value not in scores:
            scores[value] = {"score": 0.0, "count": 0}

        scores[value]["score"] += confidence
        scores[value]["count"] += 1

    return max(
        scores,
        key=lambda val: (
            scores[val]["score"],
            scores[val]["count"],
        ),
    )


# -------------------------------------------------------------------
# Field confidence
# -------------------------------------------------------------------

def _compute_field_confidence(
    field_name: str,
    field_value: str | None,
    results: list[tuple[ExtractedProductFields, float | None]],
) -> float | None:
    """Compute field-specific confidence from OCR confidence and validation."""

    if not field_value or not str(field_value).strip():
        return None

    status = get_field_status(field_name, field_value)

    if status == "not_detected":
        return None

    matching_confidences = [
        conf
        for fields, conf in results
        if getattr(fields, field_name, None) == field_value
        and conf is not None
    ]

    base_conf = (
        sum(matching_confidences) / len(matching_confidences)
        if matching_confidences
        else None
    )

    if base_conf is None:
        return 85.0 if status == "extracted" else 60.0

    if status == "extracted":
        return round(min(base_conf, 99.0), 1)

    discounted = base_conf * 0.75

    return round(max(30.0, min(discounted, 70.0)), 1)


# -------------------------------------------------------------------
# Public extraction function
# -------------------------------------------------------------------

def extract_product_fields(
    ocr_text: str | list[str] | list[OCRCandidate],
) -> ExtractedProductFields:
    """Extract fields using OCR candidates and their confidence scores."""

    if isinstance(ocr_text, str):
        texts = [(ocr_text, None)]

    else:
        texts = [
            (
                item.text,
                item.confidence,
            ) if isinstance(item, OCRCandidate) else (item, None)
            for item in ocr_text
        ]

    results = [
        (_extract_single_result(text or ""), confidence)
        for text, confidence in texts
    ]

    if not results:
        return _extract_single_result("")

    field_names = [
        "product_name",
        "batch_number",
        "manufacturing_date",
        "expiry_date",
        "manufacturer",
        "address",
        "net_quantity",
        "mrp",
        "consumer_care",
        "country_of_origin",
    ]

    selected = {
        name: _choose_field(name, results)
        for name in field_names
    }

    field_confidences = {
        name: _compute_field_confidence(
            name,
            selected[name],
            results,
        )
        for name in field_names
    }

    return ExtractedProductFields(
        **selected,
        field_confidences=field_confidences,
    )
