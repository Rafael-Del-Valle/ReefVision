"""Pose-specific Active Learning endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from reefvision.api.dependencies import get_db_session
from reefvision.schemas.guided_reefpose import (
    GuidedPoseDecisionRequest,
    GuidedPoseState,
    GuidedPoseTrainingRequest,
)
from reefvision.schemas.pose_active_learning import (
    PoseActiveLearningCandidateResponse,
    PoseActiveLearningExportManifestResponse,
    PoseActiveLearningReviewRequest,
    PoseActiveLearningRoundCreateRequest,
    PoseActiveLearningRoundResponse,
)
from reefvision.schemas.videos import VideoAssetResponse
from reefvision.services.guided_reefpose import GuidedReefPoseService
from reefvision.services.pose_active_learning import (
    PoseActiveLearningService,
)
from reefvision.services.pose_still_sources import prepare_pose_still

router = APIRouter(tags=["pose-active-learning"])
DbSession = Annotated[Session, Depends(get_db_session)]


def guided_service(round_id: str, session: DbSession, request: Request) -> GuidedReefPoseService:
    return GuidedReefPoseService(session, request.app.state.settings, round_id)


GuidedService = Annotated[GuidedReefPoseService, Depends(guided_service)]


@router.post(
    "/projects/{project_id}/images/{image_id}/pose-source", response_model=VideoAssetResponse
)
def open_pose_still(
    project_id: str, image_id: str, request: Request, session: DbSession
) -> VideoAssetResponse:
    return prepare_pose_still(session, request.app.state.settings, project_id, image_id)


@router.get("/pose-active-learning-rounds/{round_id}/guided", response_model=GuidedPoseState)
def get_guided_pose_round(service: GuidedService) -> GuidedPoseState:
    return service.state()


@router.post(
    "/pose-active-learning-rounds/{round_id}/guided/training",
    status_code=202,
    response_model=GuidedPoseState,
)
def queue_guided_pose_training(
    payload: GuidedPoseTrainingRequest, service: GuidedService
) -> GuidedPoseState:
    return service.train(payload)


@router.post(
    "/pose-active-learning-rounds/{round_id}/guided/comparison",
    status_code=202,
    response_model=GuidedPoseState,
)
def compare_guided_pose_training(service: GuidedService) -> GuidedPoseState:
    return service.compare()


@router.post(
    "/pose-active-learning-rounds/{round_id}/guided/decision", response_model=GuidedPoseState
)
def decide_guided_pose_model(
    payload: GuidedPoseDecisionRequest, service: GuidedService
) -> GuidedPoseState:
    return service.decide(payload)


@router.post(
    "/projects/{project_id}/pose-active-learning-rounds",
    response_model=PoseActiveLearningRoundResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_pose_active_learning_round(
    project_id: str,
    payload: PoseActiveLearningRoundCreateRequest,
    session: DbSession,
) -> PoseActiveLearningRoundResponse:
    return PoseActiveLearningService(session).create_round(
        project_id,
        payload,
    )


@router.get(
    "/projects/{project_id}/pose-active-learning-rounds",
    response_model=list[PoseActiveLearningRoundResponse],
)
def list_pose_active_learning_rounds(
    project_id: str,
    session: DbSession,
    video_id: Annotated[str | None, Query(max_length=36)] = None,
) -> list[PoseActiveLearningRoundResponse]:
    return PoseActiveLearningService(session).list_rounds(
        project_id,
        video_id,
    )


@router.get(
    "/pose-active-learning-rounds/{round_id}/candidates",
    response_model=list[PoseActiveLearningCandidateResponse],
)
def list_pose_active_learning_candidates(
    round_id: str,
    session: DbSession,
) -> list[PoseActiveLearningCandidateResponse]:
    return PoseActiveLearningService(session).list_candidates(round_id)


@router.put(
    "/pose-active-learning-candidates/{candidate_id}/review",
    response_model=PoseActiveLearningCandidateResponse,
)
def review_pose_active_learning_candidate(
    candidate_id: str,
    payload: PoseActiveLearningReviewRequest,
    session: DbSession,
) -> PoseActiveLearningCandidateResponse:
    return PoseActiveLearningService(session).review_candidate(
        candidate_id,
        payload,
    )


@router.get(
    "/pose-active-learning-rounds/{round_id}/retraining-manifest",
    response_model=PoseActiveLearningExportManifestResponse,
)
def pose_active_learning_retraining_manifest(
    round_id: str,
    session: DbSession,
) -> PoseActiveLearningExportManifestResponse:
    return PoseActiveLearningService(session).export_manifest(round_id)
