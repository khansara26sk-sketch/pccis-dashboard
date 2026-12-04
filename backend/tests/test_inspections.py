import re
import csv
from datetime import datetime, timezone
from io import StringIO

from sqlalchemy import select

from app.models import (
    AuditEvent,
    ExtractedField,
    ImageEvidence,
    Inspection,
    ReviewStatus,
    OCRStatus,
    PreprocessingStatus,
    UserRole,
)


def test_create_inspection_requires_authentication(client):
    assert client.post("/api/inspections", json={}).status_code == 401


def test_create_inspection(client, create_user, auth_headers, db):
    user = create_user()
    response = client.post(
        "/api/inspections", json={"product_name": "  Basmati   Rice 1 kg "}, headers=auth_headers(user)
    )
    assert response.status_code == 201
    body = response.json()
    assert re.fullmatch(r"INS-\d{8}-[0-9A-F]{6}", body["inspection_number"])
    assert body["product_name"] == "Basmati Rice 1 kg"
    assert body["inspector_id"] == user.id
    assert body["status"] == "draft" and body["overall_result"] is None
    assert db.scalar(select(AuditEvent).where(AuditEvent.action == "inspection.created")) is not None


def test_senior_officer_cannot_create_inspections(
    client, create_user, auth_headers
):
    senior = create_user(
        email="senior-create@example.com",
        role=UserRole.SENIOR_OFFICER,
    )

    response = client.post(
        "/api/inspections",
        json={"product_name": "Rice"},
        headers=auth_headers(senior),
    )

    assert response.status_code == 403


def test_blank_or_missing_product_name_becomes_null(client, create_user, auth_headers):
    headers = auth_headers(create_user())
    assert client.post("/api/inspections", json={"product_name": "   "}, headers=headers).json()["product_name"] is None
    assert client.post("/api/inspections", json={}, headers=headers).json()["product_name"] is None


def test_inspection_numbers_are_unique(client, create_user, auth_headers, db):
    headers = auth_headers(create_user())
    for _ in range(3):
        assert client.post("/api/inspections", json={}, headers=headers).status_code == 201
    numbers = [i.inspection_number for i in db.scalars(select(Inspection))]
    assert len(numbers) == len(set(numbers)) == 3

def test_list_inspections_requires_authentication(client):
    response = client.get("/api/inspections")
    assert response.status_code == 401


def test_list_inspections_only_returns_own_records(
    client, create_user, auth_headers
):
    user1 = create_user(email="user1@example.com")
    user2 = create_user(email="user2@example.com")

    client.post(
        "/api/inspections",
        json={"product_name": "Rice"},
        headers=auth_headers(user1),
    )
    client.post(
        "/api/inspections",
        json={"product_name": "Wheat"},
        headers=auth_headers(user2),
    )

    response = client.get(
        "/api/inspections",
        headers=auth_headers(user1),
    )

    assert response.status_code == 200
    body = response.json()
    assert len(body) == 1
    assert body[0]["product_name"] == "Rice"


def test_list_inspections_search_and_status_filter(
    client, create_user, auth_headers
):
    user = create_user()
    headers = auth_headers(user)

    client.post(
        "/api/inspections",
        json={"product_name": "Basmati Rice"},
        headers=headers,
    )
    client.post(
        "/api/inspections",
        json={"product_name": "Wheat Flour"},
        headers=headers,
    )

    response = client.get(
        "/api/inspections?search=Rice&status=draft",
        headers=headers,
    )

    assert response.status_code == 200
    body = response.json()
    assert len(body) == 1
    assert body[0]["product_name"] == "Basmati Rice"


def test_list_inspections_pagination(client, create_user, auth_headers):
    user = create_user()
    headers = auth_headers(user)

    for name in ["Rice", "Wheat", "Sugar"]:
        client.post(
            "/api/inspections",
            json={"product_name": name},
            headers=headers,
        )

    first = client.get(
        "/api/inspections?skip=0&limit=1",
        headers=headers,
    )
    second = client.get(
        "/api/inspections?skip=1&limit=1",
        headers=headers,
    )

    assert first.status_code == 200
    assert second.status_code == 200
    assert len(first.json()) == 1
    assert len(second.json()) == 1
    assert first.json()[0]["id"] != second.json()[0]["id"]


def test_history_pages_and_streamed_csv_include_all_authorized_matches(
    client, create_user, auth_headers, db
):
    owner = create_user(email="paged-owner@example.com")
    other_owner = create_user(email="paged-other@example.com")
    db.add_all(
        [
            Inspection(
                inspection_number=f"PAGE-{index:03}",
                product_name=f"Rice package {index}",
                inspector_id=owner.id,
            )
            for index in range(105)
        ]
        + [
            Inspection(
                inspection_number="PAGE-SECRET",
                product_name="Rice other owner",
                inspector_id=other_owner.id,
            )
        ]
    )
    db.commit()
    headers = auth_headers(owner)

    first = client.get(
        "/api/inspections",
        params={"skip": 0, "limit": 100, "search": "Rice"},
        headers=headers,
    )
    second = client.get(
        "/api/inspections",
        params={"skip": 100, "limit": 100, "search": "Rice"},
        headers=headers,
    )

    assert first.status_code == second.status_code == 200
    assert first.headers["x-total-count"] == "105"
    assert second.headers["x-total-count"] == "105"
    assert len(first.json()) == 100
    assert len(second.json()) == 5
    assert not {
        row["id"] for row in first.json()
    }.intersection(row["id"] for row in second.json())

    exported = client.get(
        "/api/inspections",
        params={"format": "csv", "search": "Rice"},
        headers=headers,
    )
    assert exported.status_code == 200
    rows = list(csv.reader(StringIO(exported.text)))
    assert len(rows) == 106
    assert all(row[2] == str(owner.id) for row in rows[1:])
    assert "PAGE-SECRET" not in exported.text


def test_history_date_filter_and_senior_export_preserve_visibility(
    client, create_user, auth_headers, db
):
    owner = create_user(email="date-filter-owner@example.com")
    another_owner = create_user(email="date-filter-other@example.com")
    senior = create_user(
        email="date-filter-senior@example.com",
        role=UserRole.SENIOR_OFFICER,
    )
    db.add_all(
        [
            Inspection(
                inspection_number="DATE-MATCH",
                product_name="Date match",
                inspector_id=owner.id,
                inspection_date=datetime(2026, 6, 1, 23, 59, tzinfo=timezone.utc),
                review_status=ReviewStatus.IN_REVIEW,
            ),
            Inspection(
                inspection_number="DATE-NEXT",
                product_name="Date next day",
                inspector_id=owner.id,
                inspection_date=datetime(2026, 6, 2, 0, 0, tzinfo=timezone.utc),
                review_status=ReviewStatus.REVIEWED,
            ),
            Inspection(
                inspection_number="DATE-HIDDEN",
                product_name="Unsubmitted",
                inspector_id=another_owner.id,
                inspection_date=datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc),
            ),
        ]
    )
    db.commit()
    headers = auth_headers(senior)

    page = client.get(
        "/api/inspections",
        params={"inspection_date": "2026-06-01", "limit": 1},
        headers=headers,
    )
    assert page.status_code == 200
    assert page.headers["x-total-count"] == "1"
    assert [row["inspection_number"] for row in page.json()] == ["DATE-MATCH"]

    exported = client.get(
        "/api/inspections",
        params={"format": "csv", "search": "Date"},
        headers=headers,
    )
    assert exported.status_code == 200
    assert "DATE-MATCH" in exported.text
    assert "DATE-NEXT" in exported.text
    assert "DATE-HIDDEN" not in exported.text


def test_get_inspection_requires_authentication(client):
    response = client.get("/api/inspections/1")
    assert response.status_code == 401


def test_get_inspection_returns_owner_record(
    client, create_user, auth_headers
):
    user = create_user()

    created = client.post(
        "/api/inspections",
        json={"product_name": "Rice"},
        headers=auth_headers(user),
    )

    inspection_id = created.json()["id"]

    response = client.get(
        f"/api/inspections/{inspection_id}",
        headers=auth_headers(user),
    )

    assert response.status_code == 200
    assert response.json()["id"] == inspection_id


def test_get_inspection_hides_another_users_record(
    client, create_user, auth_headers
):
    owner = create_user(email="owner@example.com")
    another_user = create_user(email="another@example.com")

    created = client.post(
        "/api/inspections",
        json={"product_name": "Rice"},
        headers=auth_headers(owner),
    )

    inspection_id = created.json()["id"]

    response = client.get(
        f"/api/inspections/{inspection_id}",
        headers=auth_headers(another_user),
    )

    assert response.status_code == 404


def test_senior_officer_only_lists_and_reads_submitted_inspections(
    client, create_user, auth_headers, db
):
    owner = create_user(email="senior-visibility-owner@example.com")
    senior = create_user(
        email="senior-visibility@example.com",
        role=UserRole.SENIOR_OFFICER,
    )
    owner_headers = auth_headers(owner)
    senior_headers = auth_headers(senior)

    draft = client.post(
        "/api/inspections",
        json={"product_name": "Draft Rice"},
        headers=owner_headers,
    ).json()

    assert client.get(
        "/api/inspections",
        headers=senior_headers,
    ).json() == []
    assert client.get(
        f"/api/inspections/{draft['id']}",
        headers=senior_headers,
    ).status_code == 404

    evidence = ImageEvidence(
        inspection_id=draft["id"],
        original_filename="submitted.png",
        stored_filename="submitted.png",
        file_path="originals/submitted.png",
        content_type="image/png",
        preprocessing_status=PreprocessingStatus.COMPLETED,
        ocr_status=OCRStatus.COMPLETED,
    )
    db.add(evidence)
    db.flush()
    db.add(
        ExtractedField(
            inspection_id=draft["id"],
            evidence_id=evidence.id,
            field_name="ocr_text",
            extracted_value="Label text",
        )
    )
    db.commit()

    assert client.post(
        f"/api/inspections/{draft['id']}/compliance/run",
        headers=owner_headers,
    ).status_code == 200
    submitted = client.post(
        f"/api/inspections/{draft['id']}/submit",
        headers=owner_headers,
    )
    assert submitted.status_code == 200

    senior_list = client.get(
        "/api/inspections",
        headers=senior_headers,
    )
    assert senior_list.status_code == 200
    assert [item["id"] for item in senior_list.json()] == [draft["id"]]
    assert client.get(
        f"/api/inspections/{draft['id']}",
        headers=senior_headers,
    ).status_code == 200