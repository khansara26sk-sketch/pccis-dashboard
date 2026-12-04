from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies.auth import CurrentUser
from app.models import Inspection, InspectionStatus, UserRole
from app.schemas.inspections import InspectionCreate, InspectionRead
from app.services import inspection_service

router = APIRouter(prefix="/inspections", tags=["inspections"])
DbSession = Annotated[Session, Depends(get_db)]


@router.post(
    "",
    response_model=InspectionRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create an inspection",
    description=(
        "Creates an empty draft inspection owned by the current user, so evidence images can be "
        "uploaded to it. Listing, filtering, editing and deleting inspections come in a later phase."
    ),
    responses={401: {"description": "Missing or invalid access token"}},
)
def create_inspection(payload: InspectionCreate, current_user: CurrentUser, db: DbSession) -> Inspection:
    if current_user.role not in (UserRole.INSPECTOR, UserRole.ADMIN):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only Inspectors and Admins may create inspections.",
        )
    return inspection_service.create_inspection(db, current_user, payload.product_name)

@router.get(
    "",
    response_model=list[InspectionRead],
    summary="List inspections",
)
def list_inspections(
    current_user: CurrentUser,
    db: DbSession,
    response: Response,
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
    search: str | None = None,
    inspection_status: InspectionStatus | None = Query(default=None, alias="status"),
    inspection_date: date | None = None,
    response_format: Literal["json", "csv"] = Query(default="json", alias="format"),
) -> list[InspectionRead] | StreamingResponse:
    filters = {
        "search": search,
        "status": inspection_status.value if inspection_status else None,
        "inspection_date": inspection_date,
    }

    if response_format == "csv":
        return StreamingResponse(
            inspection_service.iter_inspection_csv(
                db,
                current_user,
                **filters,
            ),
            media_type="text/csv",
            headers={
                "Content-Disposition": 'attachment; filename="pccis-inspections.csv"',
            },
        )

    response.headers["X-Total-Count"] = str(
        inspection_service.count_inspections(
            db,
            current_user,
            **filters,
        )
    )
    return inspection_service.list_inspections(
        db,
        current_user,
        skip=skip,
        limit=limit,
        **filters,
    )


@router.get(
    "/{inspection_id}",
    response_model=InspectionRead,
    summary="Get inspection details",
)
def get_inspection(
    inspection_id: int,
    current_user: CurrentUser,
    db: DbSession,
):
    try:
        return inspection_service.get_accessible_inspection(
            db, current_user, inspection_id
        )
    except inspection_service.InspectionNotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Inspection not found",
        )