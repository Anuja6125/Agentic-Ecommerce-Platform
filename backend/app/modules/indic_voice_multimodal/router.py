from __future__ import annotations

from fastapi import APIRouter, Request

from app.modules.indic_voice_multimodal.schemas import (
    MultimodalStatusResponse,
    NormalizedUtterance,
    TextNormalizeRequest,
)

router = APIRouter(prefix="/multimodal", tags=["2. Indic Voice & Multimodal Pipeline"])


@router.get(
    "/status",
    response_model=MultimodalStatusResponse,
    summary="Multimodal pipeline status",
)
async def multimodal_status(request: Request) -> MultimodalStatusResponse:
    return request.app.state.container.indic_voice_multimodal.get_status()


@router.post(
    "/normalize",
    response_model=NormalizedUtterance,
    summary="Normalize Indic or code-mixed text input and detect script metadata",
)
async def normalize_text(payload: TextNormalizeRequest, request: Request) -> NormalizedUtterance:
    return request.app.state.container.indic_voice_multimodal.normalize_text(payload)
