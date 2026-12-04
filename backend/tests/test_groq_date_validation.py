import json
from types import SimpleNamespace

import pytest

from app.services import groq_extraction_service
from app.services.field_extraction_service import (
    extract_product_fields,
    get_field_status,
)
from app.services.groq_extraction_service import (
    _field_evidence_is_plausible,
)


@pytest.mark.parametrize(
    ("value", "evidence"),
    [
        ("OCT 2026", "Date of Manufacture: OCT 2026"),
        ("10/2026", "Manufacturing Date: 10/2026"),
        ("10/2026", "MFG Date: 10/2026"),
        ("10/2026", "MFD Date: 10/2026"),
    ],
)
def test_manufacturing_date_evidence_labels_are_recognized(value, evidence):
    assert _field_evidence_is_plausible(
        "manufacturing_date",
        value,
        evidence,
    )


@pytest.mark.parametrize(
    ("value", "evidence"),
    [
        ("12/2027", "Expiry Date: 12/2027"),
        ("OCT 2026", "Best Before: OCT 2026"),
        ("12 months", "Best Before: 12 months from manufacture"),
    ],
)
def test_expiry_and_best_before_evidence_is_not_manufacturing_date(
    value,
    evidence,
):
    assert not _field_evidence_is_plausible(
        "manufacturing_date",
        value,
        evidence,
    )


def test_text_month_year_is_preserved_without_inventing_a_day():
    text = "Date of Manufacture: OCT 2026"

    assert extract_product_fields(text).manufacturing_date is None
    assert get_field_status("manufacturing_date", "OCT 2026") == "needs_review"


def test_numeric_month_year_is_preserved_and_needs_review():
    result = extract_product_fields("Manufacturing Date: 10/2026")

    assert result.manufacturing_date == "10/2026"
    assert (
        get_field_status("manufacturing_date", result.manufacturing_date)
        == "needs_review"
    )


def test_groq_text_month_year_is_preserved_by_extraction(monkeypatch):
    text = "Date of Manufacture: OCT 2026"
    response_fields = {
        name: {"value": None, "evidence": None}
        for name in groq_extraction_service.FIELD_NAMES
    }
    response_fields["manufacturing_date"] = {
        "value": "OCT 2026",
        "evidence": text,
    }
    response = SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(
                    content=json.dumps(response_fields)
                )
            )
        ]
    )
    create = lambda **_kwargs: response
    client = SimpleNamespace(
        chat=SimpleNamespace(
            completions=SimpleNamespace(create=create)
        )
    )
    monkeypatch.setattr(
        groq_extraction_service,
        "_get_client",
        lambda: client,
    )

    result = groq_extraction_service.extract_fields_with_groq(text)

    assert result["manufacturing_date"] == "OCT 2026"
    assert get_field_status(
        "manufacturing_date",
        result["manufacturing_date"],
    ) == "needs_review"


def test_valid_full_date_remains_extracted():
    result = extract_product_fields(
        "Manufacturing Date: 12/05/2026"
    )

    assert result.manufacturing_date == "12/05/2026"
    assert get_field_status(
        "manufacturing_date",
        result.manufacturing_date,
    ) == "extracted"


def test_ambiguous_manufacturing_date_remains_needs_review():
    result = extract_product_fields(
        "Date of Manufacture: 31/02/2025"
    )

    assert result.manufacturing_date == "31/02/2025"
    assert (
        get_field_status("manufacturing_date", result.manufacturing_date)
        == "needs_review"
    )


def test_manually_corrected_date_status_remains_unchanged():
    assert get_field_status(
        "manufacturing_date",
        "OCT 2026",
        manually_corrected=True,
    ) == "verified"
    assert get_field_status(
        "manufacturing_date",
        None,
        manually_corrected=True,
    ) == "not_detected"
