from __future__ import annotations

from typing import Protocol

from app.core.schemas import ModuleDescriptor
from app.modules.guardrail_cart_ledger.schemas import (
    GuardrailEvaluationRequest,
    GuardrailEvaluationResponse,
    GuardrailLedgerStatusResponse,
)


class GuardrailCartLedgerProtocol(Protocol):
    """Typed boundary contract for Deterministic Guardrail & Cart Ledger."""

    def descriptor(self) -> ModuleDescriptor: ...

    def get_status(self) -> GuardrailLedgerStatusResponse: ...

    def evaluate_cart_mutation(
        self, payload: GuardrailEvaluationRequest
    ) -> GuardrailEvaluationResponse: ...
