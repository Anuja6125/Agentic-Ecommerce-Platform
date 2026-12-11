from __future__ import annotations

from typing import Any, Literal, TypedDict

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.autonomous_ops.catalog_agent import CatalogMerchantOnboardingAgentService
from app.modules.autonomous_ops.finance_agent import FinanceFraudSentinelService
from app.modules.autonomous_ops.framework import AutonomousOpsFramework
from app.modules.autonomous_ops.growth_agent import GrowthMarginAgentService
from app.modules.autonomous_ops.sre_agent import SreDevOpsAgentService

OpsAgentTarget = Literal[
    "sre_devops_agent",
    "catalog_merchant_onboarding_agent",
    "growth_margin_agent",
    "finance_fraud_sentinel",
]


class OpsGraphState(TypedDict, total=False):
    """Typed LangGraph state for bounded, single-hop autonomous operations runs."""

    target_agent: OpsAgentTarget
    actor_id: str
    hop_count: int
    max_hops: int
    summary: str
    findings: dict[str, Any]
    blocked_reason: str | None


async def _ops_router_node(state: OpsGraphState) -> OpsGraphState:
    hops = int(state.get("hop_count", 0))
    max_hops = int(state.get("max_hops", 1))
    if hops >= max_hops:
        return {
            **state,
            "blocked_reason": "Loop prevention guardrail: max agent hops (1) reached.",
        }
    return {**state, "hop_count": hops + 1}


def _select_ops_agent(state: OpsGraphState) -> str:
    if state.get("blocked_reason"):
        return END
    return state["target_agent"]


async def _sre_node(state: OpsGraphState, config: RunnableConfig) -> OpsGraphState:
    cfg = config["configurable"]
    session: AsyncSession = cfg["db_session"]
    sre: SreDevOpsAgentService = cfg["sre_service"]
    res = await sre.inspect_and_detect(session, actor_id=state["actor_id"])
    return {**state, "summary": res.summary, "findings": res.output_payload}


async def _catalog_node(state: OpsGraphState, config: RunnableConfig) -> OpsGraphState:
    cfg = config["configurable"]
    session: AsyncSession = cfg["db_session"]
    cat: CatalogMerchantOnboardingAgentService = cfg["catalog_service"]
    res = await cat.run_scheduled_audit(session, actor_id=state["actor_id"])
    return {**state, "summary": res.summary, "findings": res.output_payload}


async def _growth_node(state: OpsGraphState, config: RunnableConfig) -> OpsGraphState:
    cfg = config["configurable"]
    session: AsyncSession = cfg["db_session"]
    growth: GrowthMarginAgentService = cfg["growth_service"]
    res = await growth.run_scheduled_growth_analysis(session, actor_id=state["actor_id"])
    return {**state, "summary": res.summary, "findings": res.output_payload}


async def _finance_node(state: OpsGraphState, config: RunnableConfig) -> OpsGraphState:
    cfg = config["configurable"]
    session: AsyncSession = cfg["db_session"]
    fin: FinanceFraudSentinelService = cfg["finance_service"]
    res = await fin.run_scheduled_finance_sweep(session, actor_id=state["actor_id"])
    return {**state, "summary": res.summary, "findings": res.output_payload}


class AutonomousOpsLangGraph:
    """Dedicated single-hop LangGraph orchestrator for the 4 autonomous operations agents."""

    def __init__(
        self,
        framework: AutonomousOpsFramework,
        sre_service: SreDevOpsAgentService,
        catalog_service: CatalogMerchantOnboardingAgentService,
        growth_service: GrowthMarginAgentService,
        finance_service: FinanceFraudSentinelService,
    ) -> None:
        self._framework = framework
        self._sre = sre_service
        self._catalog = catalog_service
        self._growth = growth_service
        self._finance = finance_service
        self._graph = self._build()

    def _build(self) -> Any:
        builder = StateGraph(OpsGraphState)
        builder.add_node("ops_router", _ops_router_node)
        builder.add_node("sre_devops_agent", _sre_node)
        builder.add_node("catalog_merchant_onboarding_agent", _catalog_node)
        builder.add_node("growth_margin_agent", _growth_node)
        builder.add_node("finance_fraud_sentinel", _finance_node)

        builder.add_edge(START, "ops_router")
        builder.add_conditional_edges(
            "ops_router",
            _select_ops_agent,
            {
                "sre_devops_agent": "sre_devops_agent",
                "catalog_merchant_onboarding_agent": "catalog_merchant_onboarding_agent",
                "growth_margin_agent": "growth_margin_agent",
                "finance_fraud_sentinel": "finance_fraud_sentinel",
                END: END,
            },
        )
        for node in (
            "sre_devops_agent",
            "catalog_merchant_onboarding_agent",
            "growth_margin_agent",
            "finance_fraud_sentinel",
        ):
            builder.add_edge(node, END)
        return builder.compile()

    async def invoke_agent(
        self,
        session: AsyncSession,
        *,
        target_agent: OpsAgentTarget,
        actor_id: str,
        hop_count: int = 0,
    ) -> OpsGraphState:
        return await self._graph.ainvoke(
            {
                "target_agent": target_agent,
                "actor_id": actor_id,
                "hop_count": hop_count,
                "max_hops": 1,
            },
            config={
                "configurable": {
                    "db_session": session,
                    "sre_service": self._sre,
                    "catalog_service": self._catalog,
                    "growth_service": self._growth,
                    "finance_service": self._finance,
                }
            },
        )
