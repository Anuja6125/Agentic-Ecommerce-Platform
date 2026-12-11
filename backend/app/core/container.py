from __future__ import annotations

from dataclasses import dataclass

from app.core.config import Settings
from app.core.redis import RedisManager
from app.core.schemas import ModuleDescriptor
from app.modules.commerce_execution_mcp import (
    CommerceExecutionMcpProtocol,
    CommerceExecutionMcpService,
)
from app.modules.guardrail_cart_ledger import (
    GuardrailCartLedgerProtocol,
    GuardrailCartLedgerService,
)
from app.modules.hybrid_catalog_search import (
    HybridCatalogSearchProtocol,
    HybridCatalogSearchService,
)
from app.modules.indic_voice_multimodal import (
    IndicMultimodalProtocol,
    IndicMultimodalService,
)
from app.modules.multi_agent_orchestrator import (
    MultiAgentOrchestratorProtocol,
    MultiAgentOrchestratorService,
)
from app.modules.omnichannel_gateway import (
    OmnichannelGatewayProtocol,
    OmnichannelGatewayService,
)
from app.modules.payment_settlement import (
    PaymentSettlementProtocol,
    PaymentSettlementService,
)
from app.modules.user_memory import UserMemoryProtocol, UserMemoryService


@dataclass(frozen=True)
class ModuleContainer:
    """Composition root wiring the 8 independent modules via typed Protocols."""

    omnichannel_gateway: OmnichannelGatewayProtocol
    indic_voice_multimodal: IndicMultimodalProtocol
    multi_agent_orchestrator: MultiAgentOrchestratorProtocol
    user_memory: UserMemoryProtocol
    hybrid_catalog_search: HybridCatalogSearchProtocol
    commerce_execution_mcp: CommerceExecutionMcpProtocol
    guardrail_cart_ledger: GuardrailCartLedgerProtocol
    payment_settlement: PaymentSettlementProtocol

    def list_module_descriptors(self) -> list[ModuleDescriptor]:
        return [
            self.omnichannel_gateway.descriptor(),
            self.indic_voice_multimodal.descriptor(),
            self.multi_agent_orchestrator.descriptor(),
            self.user_memory.descriptor(),
            self.hybrid_catalog_search.descriptor(),
            self.commerce_execution_mcp.descriptor(),
            self.guardrail_cart_ledger.descriptor(),
            self.payment_settlement.descriptor(),
        ]


def build_module_container(settings: Settings, redis_manager: RedisManager) -> ModuleContainer:
    return ModuleContainer(
        omnichannel_gateway=OmnichannelGatewayService(redis_manager=redis_manager),
        indic_voice_multimodal=IndicMultimodalService(),
        multi_agent_orchestrator=MultiAgentOrchestratorService(settings=settings),
        user_memory=UserMemoryService(),
        hybrid_catalog_search=HybridCatalogSearchService(),
        commerce_execution_mcp=CommerceExecutionMcpService(),
        guardrail_cart_ledger=GuardrailCartLedgerService(),
        payment_settlement=PaymentSettlementService(settings=settings),
    )
