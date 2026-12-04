
import pytest
from sqlalchemy import select

from app.models import (
    AuditEvent,
    ExtractedField,
    ImageEvidence,
    InspectionReview,
    OCRStatus,
    PreprocessingStatus,
    ReviewStatus,
    UserRole,
)


def create_inspection(client, user, auth_headers):
    response = client.post(
        "/api/inspections",
        json={"product_name": "Basmati Rice"},
        headers=auth_headers(user),
    )
    assert response.status_code == 201
    return response.json()["id"]


def add_completed_evidence(db, inspection_id):
    evidence = ImageEvidence(
        inspection_id=inspection_id,
        original_filename=f"review-{inspection_id}.png",
        stored_filename=f"review-{inspection_id}.png",
        file_path=f"originals/review-{inspection_id}.png",
        content_type="image/png",
        ocr_status=OCRStatus.COMPLETED,
        preprocessing_status=PreprocessingStatus.COMPLETED,
    )
    db.add(evidence)
    db.flush()
    db.add(
        ExtractedField(
            inspection_id=inspection_id,
            evidence_id=evidence.id,
            field_name="ocr_text",
            extracted_value="Verified label text",
        )
    )
    db.commit()
    return evidence


def submit_for_review(client, inspection_id, user, auth_headers, db):
    if not db.scalar(
        select(ImageEvidence.id).where(
            ImageEvidence.inspection_id == inspection_id
        )
    ):
        add_completed_evidence(db, inspection_id)

    screening = client.post(
        f"/api/inspections/{inspection_id}/compliance/run",
        headers=auth_headers(user),
    )
    assert screening.status_code == 200

    response = client.post(
        f"/api/inspections/{inspection_id}/submit",
        headers=auth_headers(user),
    )
    assert response.status_code == 200
    assert response.json()["review_status"] == "in_review"
    return response


def test_submit_review_requires_authentication(client):
    response = client.post(
        "/api/inspections/1/reviews",
        json={"decision": "approved"},
    )
    assert response.status_code == 401


def test_inspector_cannot_submit_review(
    client, create_user, auth_headers
):
    inspector = create_user()
    inspection_id = create_inspection(client, inspector, auth_headers)

    response = client.post(
        f"/api/inspections/{inspection_id}/reviews",
        json={"decision": "approved"},
        headers=auth_headers(inspector),
    )

    assert response.status_code == 403


def test_submission_requires_screening_and_rejects_duplicate(
    client, create_user, auth_headers, db
):
    inspector = create_user()
    inspection_id = create_inspection(client, inspector, auth_headers)

    before_screening = client.post(
        f"/api/inspections/{inspection_id}/submit",
        headers=auth_headers(inspector),
    )
    assert before_screening.status_code == 409

    submit_for_review(client, inspection_id, inspector, auth_headers, db)
    duplicate = client.post(
        f"/api/inspections/{inspection_id}/submit",
        headers=auth_headers(inspector),
    )
    assert duplicate.status_code == 409


def test_submission_requires_evidence_after_screening(
    client, create_user, auth_headers
):
    inspector = create_user(email="no-evidence@example.com")
    inspection_id = create_inspection(client, inspector, auth_headers)
    screening = client.post(
        f"/api/inspections/{inspection_id}/compliance/run",
        headers=auth_headers(inspector),
    )
    assert screening.status_code == 200

    response = client.post(
        f"/api/inspections/{inspection_id}/submit",
        headers=auth_headers(inspector),
    )

    assert response.status_code == 409
    assert "evidence" in response.json()["detail"].lower()


@pytest.mark.parametrize(
    "ocr_status",
    [OCRStatus.PENDING, OCRStatus.FAILED],
)
def test_submission_rejects_pending_or_failed_ocr(
    client, create_user, auth_headers, db, ocr_status
):
    inspector = create_user(email=f"ocr-{ocr_status.value}@example.com")
    inspection_id = create_inspection(client, inspector, auth_headers)
    evidence = ImageEvidence(
        inspection_id=inspection_id,
        original_filename="unready.png",
        stored_filename=f"unready-{ocr_status.value}.png",
        file_path="originals/unready.png",
        content_type="image/png",
        preprocessing_status=PreprocessingStatus.COMPLETED,
        ocr_status=ocr_status,
    )
    db.add(evidence)
    db.commit()
    assert client.post(
        f"/api/inspections/{inspection_id}/compliance/run",
        headers=auth_headers(inspector),
    ).status_code == 200

    response = client.post(
        f"/api/inspections/{inspection_id}/submit",
        headers=auth_headers(inspector),
    )

    assert response.status_code == 409
    assert "OCR" in response.json()["detail"]


def test_submission_rejects_completed_evidence_without_ocr_text(
    client, create_user, auth_headers, db
):
    inspector = create_user(email="missing-text@example.com")
    inspection_id = create_inspection(client, inspector, auth_headers)
    db.add(
        ImageEvidence(
            inspection_id=inspection_id,
            original_filename="missing-text.png",
            stored_filename="missing-text.png",
            file_path="originals/missing-text.png",
            content_type="image/png",
            preprocessing_status=PreprocessingStatus.COMPLETED,
            ocr_status=OCRStatus.COMPLETED,
        )
    )
    db.commit()
    assert client.post(
        f"/api/inspections/{inspection_id}/compliance/run",
        headers=auth_headers(inspector),
    ).status_code == 200

    response = client.post(
        f"/api/inspections/{inspection_id}/submit",
        headers=auth_headers(inspector),
    )

    assert response.status_code == 409
    assert "OCR text" in response.json()["detail"]


def test_evidence_from_another_inspection_cannot_enable_submission(
    client, create_user, auth_headers, db
):
    inspector = create_user(email="evidence-owner@example.com")
    inspection_id = create_inspection(client, inspector, auth_headers)
    other_inspection_id = create_inspection(client, inspector, auth_headers)
    add_completed_evidence(db, other_inspection_id)
    assert client.post(
        f"/api/inspections/{inspection_id}/compliance/run",
        headers=auth_headers(inspector),
    ).status_code == 200

    response = client.post(
        f"/api/inspections/{inspection_id}/submit",
        headers=auth_headers(inspector),
    )

    assert response.status_code == 409
    assert "evidence" in response.json()["detail"].lower()


def test_owner_can_edit_draft_fields_and_sync_product_name(
    client, create_user, auth_headers, db
):
    owner = create_user(email="draft-edit-owner@example.com")
    inspection_id = create_inspection(client, owner, auth_headers)
    evidence = add_completed_evidence(db, inspection_id)

    response = client.patch(
        f"/api/inspections/{inspection_id}/evidence/{evidence.id}/fields",
        json={"product_name": "  Corrected Rice  "},
        headers=auth_headers(owner),
    )

    assert response.status_code == 200
    assert response.json()["fields"]["product_name"] == "Corrected Rice"
    from app.models import Inspection

    assert db.get(Inspection, inspection_id).product_name == "Corrected Rice"


def test_owner_cannot_edit_fields_while_in_review(
    client, create_user, auth_headers, db
):
    owner = create_user(email="in-review-owner@example.com")
    inspection_id = create_inspection(client, owner, auth_headers)
    submit_for_review(client, inspection_id, owner, auth_headers, db)
    evidence = db.scalar(
        select(ImageEvidence).where(
            ImageEvidence.inspection_id == inspection_id
        )
    )

    response = client.patch(
        f"/api/inspections/{inspection_id}/evidence/{evidence.id}/fields",
        json={"manufacturer": "Changed Manufacturer"},
        headers=auth_headers(owner),
    )

    assert response.status_code == 409


def test_senior_officer_view_access_does_not_allow_field_edits(
    client, create_user, auth_headers, db
):
    owner = create_user(email="senior-edit-owner@example.com")
    senior = create_user(
        email="senior-edit@example.com",
        role=UserRole.SENIOR_OFFICER,
    )
    inspection_id = create_inspection(client, owner, auth_headers)
    submit_for_review(client, inspection_id, owner, auth_headers, db)
    evidence = db.scalar(
        select(ImageEvidence).where(
            ImageEvidence.inspection_id == inspection_id
        )
    )

    response = client.patch(
        f"/api/inspections/{inspection_id}/evidence/{evidence.id}/fields",
        json={"manufacturer": "Unauthorized Change"},
        headers=auth_headers(senior),
    )

    assert response.status_code == 404


def test_approved_inspection_cannot_be_edited_by_owner_or_admin(
    client, create_user, auth_headers, db
):
    owner = create_user(email="approved-owner@example.com")
    senior = create_user(
        email="approved-reviewer@example.com",
        role=UserRole.SENIOR_OFFICER,
    )
    admin = create_user(
        email="approved-admin@example.com",
        role=UserRole.ADMIN,
    )
    inspection_id = create_inspection(client, owner, auth_headers)
    submit_for_review(client, inspection_id, owner, auth_headers, db)
    evidence = db.scalar(
        select(ImageEvidence).where(
            ImageEvidence.inspection_id == inspection_id
        )
    )
    approval = client.post(
        f"/api/inspections/{inspection_id}/reviews",
        json={"decision": "approved"},
        headers=auth_headers(senior),
    )
    assert approval.status_code == 201

    for user in (owner, admin):
        response = client.patch(
            f"/api/inspections/{inspection_id}/evidence/{evidence.id}/fields",
            json={"manufacturer": "Terminal Change"},
            headers=auth_headers(user),
        )
        assert response.status_code == 409


def test_unrelated_inspector_cannot_edit_another_owners_fields(
    client, create_user, auth_headers, db
):
    owner = create_user(email="field-owner@example.com")
    another_inspector = create_user(email="other-field-inspector@example.com")
    inspection_id = create_inspection(client, owner, auth_headers)
    evidence = add_completed_evidence(db, inspection_id)

    response = client.patch(
        f"/api/inspections/{inspection_id}/evidence/{evidence.id}/fields",
        json={"manufacturer": "Unauthorized Change"},
        headers=auth_headers(another_inspector),
    )

    assert response.status_code == 404


def test_senior_officer_can_submit_review(
    client, create_user, auth_headers, db
):
    inspector = create_user(email="inspector@example.com")
    reviewer = create_user(
        email="senior@example.com",
        role=UserRole.SENIOR_OFFICER,
    )
    inspection_id = create_inspection(client, inspector, auth_headers)
    submit_for_review(client, inspection_id, inspector, auth_headers, db)

    response = client.post(
        f"/api/inspections/{inspection_id}/reviews",
        json={
            "decision": "approved",
            "comments": "  Documents verified  ",
        },
        headers=auth_headers(reviewer),
    )

    assert response.status_code == 201
    body = response.json()
    assert body["inspection_id"] == inspection_id
    assert body["reviewer_id"] == reviewer.id
    assert body["decision"] == "approved"
    assert body["comments"] == "Documents verified"

    db.refresh(db.get(type(db.get(InspectionReview, body["id"])), body["id"])) if False else None
    assert db.scalar(
        select(InspectionReview).where(
            InspectionReview.id == body["id"]
        )
    ) is not None

    assert db.scalar(
        select(AuditEvent).where(
            AuditEvent.action == "inspection.review_submitted"
        )
    ) is not None


def test_review_updates_inspection_status(
    client, create_user, auth_headers, db
):
    inspector = create_user()
    reviewer = create_user(
        email="senior@example.com",
        role=UserRole.SENIOR_OFFICER,
    )
    inspection_id = create_inspection(client, inspector, auth_headers)
    submit_for_review(client, inspection_id, inspector, auth_headers, db)

    response = client.post(
        f"/api/inspections/{inspection_id}/reviews",
        json={"decision": "needs_correction"},
        headers=auth_headers(reviewer),
    )

    assert response.status_code == 201

    from app.models import Inspection

    inspection = db.get(Inspection, inspection_id)
    assert inspection.review_status == ReviewStatus.NOT_REVIEWED


def test_inspector_can_view_own_review_history(
    client, create_user, auth_headers, db
):
    inspector = create_user()
    reviewer = create_user(
        email="senior@example.com",
        role=UserRole.SENIOR_OFFICER,
    )
    inspection_id = create_inspection(client, inspector, auth_headers)
    submit_for_review(client, inspection_id, inspector, auth_headers, db)

    client.post(
        f"/api/inspections/{inspection_id}/reviews",
        json={"decision": "approved"},
        headers=auth_headers(reviewer),
    )

    response = client.get(
        f"/api/inspections/{inspection_id}/reviews",
        headers=auth_headers(inspector),
    )

    assert response.status_code == 200
    assert response.json()["review_status"] == "reviewed"
    assert len(response.json()["reviews"]) == 1


def test_inspector_cannot_view_another_users_reviews(
    client, create_user, auth_headers
):
    owner = create_user(email="owner@example.com")
    another_user = create_user(email="another@example.com")
    inspection_id = create_inspection(client, owner, auth_headers)

    response = client.get(
        f"/api/inspections/{inspection_id}/reviews",
        headers=auth_headers(another_user),
    )

    assert response.status_code == 403


def test_report_requires_authentication(client):
    response = client.get("/api/inspections/1/report")
    assert response.status_code == 401


def test_inspection_owner_can_view_report(
    client, create_user, auth_headers
):
    inspector = create_user()
    inspection_id = create_inspection(client, inspector, auth_headers)

    response = client.get(
        f"/api/inspections/{inspection_id}/report",
        headers=auth_headers(inspector),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["inspection"]["id"] == inspection_id
    assert body["inspection"]["product_name"] == "Basmati Rice"
    assert body["evidence"] == []
    assert body["extracted_fields"] == []
    assert body["compliance_results"] == []
    assert body["reviews"] == []
    assert "automated declaration-presence screening" in body["disclaimer"]


def test_inspection_report_includes_extracted_field_statuses(
    client, create_user, auth_headers, db
):
    inspector = create_user()
    inspection_id = create_inspection(client, inspector, auth_headers)
    db.add_all(
        [
            ExtractedField(
                inspection_id=inspection_id,
                field_name="manufacturing_date",
                extracted_value="10/2026",
            ),
            ExtractedField(
                inspection_id=inspection_id,
                field_name="expiry_date",
                extracted_value="12/05/2027",
            ),
            ExtractedField(
                inspection_id=inspection_id,
                field_name="product_name",
                extracted_value="Premium Tea",
                manually_corrected=True,
            ),
        ]
    )
    db.commit()

    response = client.get(
        f"/api/inspections/{inspection_id}/report",
        headers=auth_headers(inspector),
    )

    assert response.status_code == 200
    fields = {
        field["field_name"]: field
        for field in response.json()["extracted_fields"]
    }
    assert fields["manufacturing_date"]["status"] == "needs_review"
    assert fields["expiry_date"]["status"] == "extracted"
    assert fields["product_name"]["status"] == "verified"


def test_report_redacts_stale_ocr_values_but_keeps_manual_corrections(
    client, create_user, auth_headers, db
):
    inspector = create_user(email="redaction-owner@example.com")
    inspection_id = create_inspection(client, inspector, auth_headers)
    evidence = ImageEvidence(
        inspection_id=inspection_id,
        original_filename="label.png",
        stored_filename="safe-name.png",
        file_path="originals/safe-name.png",
        content_type="image/png",
        ocr_status=OCRStatus.FAILED,
        preprocessing_status=PreprocessingStatus.FAILED,
    )
    db.add(evidence)
    db.flush()
    db.add_all(
        [
            ExtractedField(
                inspection_id=inspection_id,
                evidence_id=evidence.id,
                field_name="manufacturer",
                extracted_value="Stale OCR Company",
            ),
            ExtractedField(
                inspection_id=inspection_id,
                evidence_id=evidence.id,
                field_name="product_name",
                extracted_value="Inspector Corrected Name",
                manually_corrected=True,
                corrected_by=inspector.id,
            ),
        ]
    )
    db.commit()

    response = client.get(
        f"/api/inspections/{inspection_id}/report",
        headers=auth_headers(inspector),
    )

    assert response.status_code == 200
    fields = {
        field["field_name"]: field
        for field in response.json()["extracted_fields"]
    }
    assert fields["manufacturer"]["extracted_value"] is None
    assert fields["manufacturer"]["status"] == "not_detected"
    assert fields["product_name"]["extracted_value"] == "Inspector Corrected Name"
    assert fields["product_name"]["status"] == "verified"


def test_other_inspector_cannot_view_report(
    client, create_user, auth_headers
):
    owner = create_user(email="owner@example.com")
    another_user = create_user(email="another@example.com")
    inspection_id = create_inspection(client, owner, auth_headers)

    response = client.get(
        f"/api/inspections/{inspection_id}/report",
        headers=auth_headers(another_user),
    )

    assert response.status_code == 403


def test_senior_officer_can_view_report(
    client, create_user, auth_headers, db
):
    inspector = create_user(email="inspector@example.com")
    senior = create_user(
        email="senior@example.com",
        role=UserRole.SENIOR_OFFICER,
    )
    inspection_id = create_inspection(client, inspector, auth_headers)
    submit_for_review(client, inspection_id, inspector, auth_headers, db)

    response = client.get(
        f"/api/inspections/{inspection_id}/report",
        headers=auth_headers(senior),
    )

    assert response.status_code == 200
    assert response.json()["inspection"]["id"] == inspection_id


def test_senior_officer_cannot_view_draft_report(
    client, create_user, auth_headers
):
    inspector = create_user(email="draft-owner@example.com")
    senior = create_user(
        email="draft-senior@example.com",
        role=UserRole.SENIOR_OFFICER,
    )
    inspection_id = create_inspection(client, inspector, auth_headers)

    response = client.get(
        f"/api/inspections/{inspection_id}/report",
        headers=auth_headers(senior),
    )

    assert response.status_code == 403


def test_needs_correction_can_be_rescreened_and_resubmitted(
    client, create_user, auth_headers, db
):
    inspector = create_user(email="correction-owner@example.com")
    reviewer = create_user(
        email="correction-senior@example.com",
        role=UserRole.SENIOR_OFFICER,
    )
    inspection_id = create_inspection(client, inspector, auth_headers)
    submit_for_review(client, inspection_id, inspector, auth_headers, db)

    correction = client.post(
        f"/api/inspections/{inspection_id}/reviews",
        json={"decision": "needs_correction"},
        headers=auth_headers(reviewer),
    )
    assert correction.status_code == 201
    assert client.post(
        f"/api/inspections/{inspection_id}/submit",
        headers=auth_headers(inspector),
    ).status_code == 409

    inspector_review = client.get(
        f"/api/inspections/{inspection_id}",
        headers=auth_headers(inspector),
    )
    assert inspector_review.status_code == 200
    assert inspector_review.json()["review_status"] == "not_reviewed"
    assert inspector_review.json()["status"] == "image_uploaded"

    evidence = db.scalar(
        select(ImageEvidence).where(
            ImageEvidence.inspection_id == inspection_id
        )
    )

    correction = client.patch(
        f"/api/inspections/{inspection_id}/evidence/{evidence.id}/fields",
        json={"product_name": "Corrected rice"},
        headers=auth_headers(inspector),
    )
    assert correction.status_code == 200
    assert correction.json()["fields"]["product_name"] == "Corrected rice"
    refreshed_inspection = client.get(
        f"/api/inspections/{inspection_id}",
        headers=auth_headers(inspector),
    )
    assert refreshed_inspection.json()["product_name"] == "Corrected rice"

    stale_submission = client.post(
        f"/api/inspections/{inspection_id}/submit",
        headers=auth_headers(inspector),
    )
    assert stale_submission.status_code == 409

    rescreened = client.post(
        f"/api/inspections/{inspection_id}/compliance/run",
        headers=auth_headers(inspector),
    )
    assert rescreened.status_code == 200
    resubmitted = client.post(
        f"/api/inspections/{inspection_id}/submit",
        headers=auth_headers(inspector),
    )
    assert resubmitted.status_code == 200
    assert resubmitted.json()["review_status"] == "in_review"

    approval = client.post(
        f"/api/inspections/{inspection_id}/reviews",
        json={"decision": "approved"},
        headers=auth_headers(reviewer),
    )
    assert approval.status_code == 201
    assert client.post(
        f"/api/inspections/{inspection_id}/submit",
        headers=auth_headers(inspector),
    ).status_code == 409


def test_senior_dashboard_and_analytics_exclude_unsubmitted_inspections(
    client, create_user, auth_headers, db
):
    owner = create_user(email="submitted-owner@example.com")
    draft_owner = create_user(email="draft-owner-analytics@example.com")
    senior = create_user(
        email="senior-analytics@example.com",
        role=UserRole.SENIOR_OFFICER,
    )
    admin = create_user(
        email="admin-analytics@example.com",
        role=UserRole.ADMIN,
    )

    submitted_id = create_inspection(client, owner, auth_headers)
    submit_for_review(client, submitted_id, owner, auth_headers, db)

    draft_id = create_inspection(client, draft_owner, auth_headers)
    screening = client.post(
        f"/api/inspections/{draft_id}/compliance/run",
        headers=auth_headers(draft_owner),
    )
    assert screening.status_code == 200

    stats = client.get(
        "/api/dashboard/stats",
        headers=auth_headers(senior),
    )
    assert stats.status_code == 200
    assert stats.json()["totalInspections"] == 1
    assert stats.json()["pendingReviews"] == 1

    analytics = client.get(
        "/api/reports",
        params={"range": "Last 30 Days"},
        headers=auth_headers(senior),
    )
    assert analytics.status_code == 200
    body = analytics.json()
    assert body["summary"]["totalAudited"] == 1
    assert body["summary"]["complianceRate"] is None
    assert body["categories"] == []
    assert {
        item["name"] for item in body["statusBreakdown"]
    }.issubset({"Potential Issue", "Manual Review"})
    assert sum(
        item["value"] for item in body["statusBreakdown"]
    ) == 1

    admin_stats = client.get(
        "/api/dashboard/stats",
        headers=auth_headers(admin),
    )
    assert admin_stats.status_code == 200
    assert admin_stats.json()["totalInspections"] == 2
    admin_analytics = client.get(
        "/api/reports",
        params={"range": "Last 30 Days"},
        headers=auth_headers(admin),
    )
    assert admin_analytics.status_code == 200
    assert admin_analytics.json()["summary"]["totalAudited"] == 2


def test_download_inspection_report_pdf(
    client, create_user, auth_headers
):
    """Verify inspection report can be downloaded as a valid PDF document."""
    inspector = create_user(email="pdf-inspector@example.com")
    inspection_id = create_inspection(client, inspector, auth_headers)

    response = client.get(
        f"/api/inspections/{inspection_id}/report/pdf",
        headers=auth_headers(inspector),
    )

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert "attachment; filename=" in response.headers["content-disposition"]
    # PDF magic byte signature
    assert response.content.startswith(b"%PDF")


def test_senior_officer_can_view_reports_analytics(
    client, create_user, auth_headers
):
    """Verify Senior Officer can access system-wide reports analytics."""
    senior = create_user(
        email="senior-reports@example.com",
        role=UserRole.SENIOR_OFFICER,
    )

    response = client.get(
        "/api/reports",
        params={"range": "Last 30 Days"},
        headers=auth_headers(senior),
    )

    assert response.status_code == 200
    body = response.json()
    assert "summary" in body
    assert "totalAudited" in body["summary"]
    assert "trends" in body
