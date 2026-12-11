from __future__ import annotations

from fastapi import APIRouter, Request

from app.modules.guardrail_cart_ledger.schemas import (
    GuardrailEvaluationRequest,
    GuardrailEvaluationResponse,
    GuardrailLedgerStatusResponse,
)

router = APIRouter(prefix="/cart-ledger", tags=["7. Deterministic Guardrail & Cart Ledger"])


@router.get(
    "/status",
    response_model=GuardrailLedgerStatusResponse,
    summary="Cart ledger module status",
)
async def cart_ledger_status(request: Request) -> GuardrailLedgerStatusResponse:
    return request.app.state.container.guardrail_cart_ledger.get_status()


@router.post(
    "/guardrails/evaluate",
    response_model=GuardrailEvaluationResponse,
    summary="Run deterministic non-LLM guardrails on a proposed multi-merchant cart mutation",
)
async def evaluate_cart_mutation(
    payload: GuardrailEvaluationRequest, request: Request
) -> GuardrailEvaluationResponse:
    return request.app.state.container.guardrail_cart_ledger.evaluate_cart_mutation(payload)
