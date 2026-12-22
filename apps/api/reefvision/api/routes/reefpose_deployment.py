"""Registered native ReefPose deployment package."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from reefvision.api.dependencies import get_db_session
from reefvision.api.routes.ecosystem import download
from reefvision.services.reefpose_deployment import export_reefpose

router = APIRouter(prefix="/projects/{project_id}/reefpose", tags=["reefpose"])


class PoseDeployment(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    confidence: float = Field(default=0.25, ge=0, le=1)


@router.post("/models/{model_id}/edge")
def deployment_package(
    project_id: UUID,
    model_id: UUID,
    deployment: PoseDeployment,
    request: Request,
    session: Annotated[Session, Depends(get_db_session)],
) -> FileResponse:
    return download(
        "reefvision-edge-reefpose.zip",
        lambda path: export_reefpose(
            session,
            request.app.state.settings,
            str(project_id),
            str(model_id),
            path,
            deployment.confidence,
        ),
    )
