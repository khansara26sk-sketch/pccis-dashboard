from datetime import datetime, time, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Inspection, UserRole
from app.models.enums import OverallResult, ReviewStatus

INDIA_TZ = timezone(timedelta(hours=5, minutes=30))


def get_dashboard_stats(db: Session, user):
    filters = []

    if user.role == UserRole.SENIOR_OFFICER:
        filters.append(
            Inspection.review_status.in_(
                (ReviewStatus.IN_REVIEW, ReviewStatus.REVIEWED)
            )
        )
    elif user.role != UserRole.ADMIN:
        filters.append(Inspection.inspector_id == user.id)

    def count_records(*extra_filters):
        statement = (
            select(func.count(Inspection.id))
            .where(*filters, *extra_filters)
        )
        return db.scalar(statement) or 0

    # Today's date is calculated using India Standard Time.
    local_tz = INDIA_TZ
    today = datetime.now(local_tz).date()
    tomorrow = today + timedelta(days=1)

    start_utc = datetime.combine(
        today, time.min, tzinfo=local_tz
    ).astimezone(timezone.utc).replace(tzinfo=None)

    end_utc = datetime.combine(
        tomorrow, time.min, tzinfo=local_tz
    ).astimezone(timezone.utc).replace(tzinfo=None)

    total_inspections = count_records()

    inspections_today = count_records(
        Inspection.inspection_date >= start_utc,
        Inspection.inspection_date < end_utc,
    )

    potential_issues = count_records(
        Inspection.overall_result == OverallResult.POTENTIAL_ISSUE
    )

    pending_reviews = count_records(
        Inspection.review_status == ReviewStatus.IN_REVIEW
    )

    return {
        "totalInspections": total_inspections,
        "inspectionsToday": inspections_today,
        "potentialIssues": potential_issues,
        "pendingReviews": pending_reviews,
    }


def get_reports_analytics(db: Session, user, range_label: str):
    """Build report analytics from saved inspection screening results."""

    local_tz = INDIA_TZ
    today = datetime.now(local_tz).date()

    if range_label == "Last 7 Days":
        start_date = today - timedelta(days=6)
    elif range_label == "Current Quarter":
        quarter_start_month = ((today.month - 1) // 3) * 3 + 1
        start_date = today.replace(month=quarter_start_month, day=1)
    elif range_label == "Year to Date":
        start_date = today.replace(month=1, day=1)
    else:
        start_date = today - timedelta(days=29)

    end_date = today + timedelta(days=1)

    start_utc = datetime.combine(
        start_date, time.min, tzinfo=local_tz
    ).astimezone(timezone.utc).replace(tzinfo=None)

    end_utc = datetime.combine(
        end_date, time.min, tzinfo=local_tz
    ).astimezone(timezone.utc).replace(tzinfo=None)

    filters = [
        Inspection.inspection_date >= start_utc,
        Inspection.inspection_date < end_utc,
        Inspection.overall_result.is_not(None),
    ]

    if user.role == UserRole.SENIOR_OFFICER:
        filters.append(
            Inspection.review_status.in_(
                (ReviewStatus.IN_REVIEW, ReviewStatus.REVIEWED)
            )
        )
    elif user.role != UserRole.ADMIN:
        filters.append(Inspection.inspector_id == user.id)

    statement = (
        select(Inspection)
        .where(*filters)
        .order_by(Inspection.inspection_date)
    )

    records = db.scalars(statement).all()

    issue_count = sum(
        1 for item in records
        if item.overall_result == OverallResult.POTENTIAL_ISSUE
    )

    manual_count = sum(
        1 for item in records
        if item.overall_result == OverallResult.MANUAL_REVIEW
    )

    total = len(records)
    other_count = total - issue_count - manual_count

    daily_counts = {}

    current_date = start_date
    while current_date < end_date:
        daily_counts[current_date] = {
            "date": current_date.strftime("%b %d"),
            "inspections": 0,
            "issues": 0,
        }
        current_date += timedelta(days=1)

    for item in records:
        record_datetime = item.inspection_date
        if record_datetime.tzinfo is None:
            record_datetime = record_datetime.replace(tzinfo=timezone.utc)
        record_date = record_datetime.astimezone(local_tz).date()

        if record_date in daily_counts:
            daily_counts[record_date]["inspections"] += 1

            if item.overall_result == OverallResult.POTENTIAL_ISSUE:
                daily_counts[record_date]["issues"] += 1

    status_breakdown = [
        {
            "name": "Potential Issue",
            "value": issue_count,
            "color": "#DC2626",
        },
        {
            "name": "Manual Review",
            "value": manual_count,
            "color": "#D97706",
        },
    ]
    if other_count:
        status_breakdown.append(
            {
                "name": "Other saved outcome",
                "value": other_count,
                "color": "#647067",
            }
        )

    return {
        "summary": {
            "totalAudited": total,
            "complianceRate": None,
            "criticalInfractions": None,
            "potentialIssueCount": issue_count,
            "manualReviewCount": manual_count,
            "avgInspectionTime": None,
            "penaltiesRecommended": None,
        },
        "trends": list(daily_counts.values()),
        "statusBreakdown": status_breakdown,
        "categories": [],
        "categoryFilterSupported": False,
    }

