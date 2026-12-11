from __future__ import annotations

from decimal import Decimal

from app.core.schemas import ModuleDescriptor
from app.modules.guardrail_cart_ledger.schemas import (
    GuardrailEvaluationRequest,
    GuardrailEvaluationResponse,
    GuardrailLedgerStatusResponse,
    GuardrailViolation,
)

MODULE_DESCRIPTOR = ModuleDescriptor(
    module_id="guardrail_cart_ledger",
    name="Deterministic Guardrail & Cart Ledger",
    number=7,
    api_prefix="/api/v1/cart-ledger",
    database_schema="ledger",
    stage="foundation",
    responsibility=(
        "Enforces non-LLM deterministic business rules on universal multi-merchant "
        "carts (price totals, quantity limits, budget caps) and maintains immutable ledger state."
    ),
    extraction_target="cart-guardrail-ledger-service",
)


class GuardrailCartLedgerService:
    """Deterministic, non-LLM validation engine and cart ledger boundary."""

    MAX_QUANTITY_PER_SKU = 10
    MAX_SINGLE_ORDER_INR = Decimal("100000.00")

    def descriptor(self) -> ModuleDescriptor:
        return MODULE_DESCRIPTOR

    def get_status(self) -> GuardrailLedgerStatusResponse:
        return GuardrailLedgerStatusResponse(
            module=MODULE_DESCRIPTOR,
            deterministic_rules=[
                "INR_CURRENCY_ONLY",
                "MAX_SKU_QUANTITY_CAP",
                "USER_BUDGET_CEILING",
                "UPI_SINGLE_ORDER_LIMIT_INR_100000",
            ],
            max_quantity_per_sku=self.MAX_QUANTITY_PER_SKU,
            max_single_order_inr=self.MAX_SINGLE_ORDER_INR,
        )

    def evaluate_cart_mutation(
        self, payload: GuardrailEvaluationRequest
    ) -> GuardrailEvaluationResponse:
        violations: list[GuardrailViolation] = []
        total = Decimal("0.00")
        merchants: set[str] = set()

        for item in payload.items:
            merchants.add(item.merchant_id)
            line_total = item.unit_price_inr * item.quantity
            total += line_total
            if item.quantity > self.MAX_QUANTITY_PER_SKU:
                violations.append(
                    GuardrailViolation(
                        rule_id="MAX_SKU_QUANTITY_CAP",
                        message=(
                            f"SKU '{item.sku}' quantity {item.quantity} exceeds "
                            f"limit of {self.MAX_QUANTITY_PER_SKU}."
                        ),
                    )
                )

        if total > payload.budget_ceiling_inr:
            violations.append(
                GuardrailViolation(
                    rule_id="USER_BUDGET_CEILING",
                    message=(
                        f"Computed total INR {total:.2f} exceeds user budget ceiling "
                        f"INR {payload.budget_ceiling_inr:.2f}."
                    ),
                )
            )

        if total > self.MAX_SINGLE_ORDER_INR:
            violations.append(
                GuardrailViolation(
                    rule_id="UPI_SINGLE_ORDER_LIMIT_INR_100000",
                    message=(
                        f"Computed total INR {total:.2f} exceeds standard UPI transaction "
                        f"limit INR {self.MAX_SINGLE_ORDER_INR:.2f}."
                    ),
                )
            )

        return GuardrailEvaluationResponse(
            approved=len(violations) == 0,
            computed_total_inr=total.quantize(Decimal("0.01")),
            merchant_count=len(merchants),
            violations=violations,
        )
