from pydantic import BaseModel


class HealthResponse(BaseModel):
    status: str
    database: str
    environment: str
    max_upload_size_mb: int
