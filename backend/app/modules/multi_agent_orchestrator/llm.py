from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Literal

import litellm

from app.core.config import Settings

logger = logging.getLogger(__name__)

# Avoid noisy stdout debugging from litellm in production/test logs.
litellm.suppress_debug_info = True


class LLMProviderError(RuntimeError):
    """Raised when all configured LLM providers/fallbacks fail to respond."""

    def __init__(self, message: str, *, attempted_models: list[str] | None = None) -> None:
        super().__init__(message)
        self.attempted_models = attempted_models or []


@dataclass(frozen=True)
class LLMCompletionResult:
    """Normalized structured output and token telemetry returned by LiteLLMGateway."""

    content: str
    parsed_json: dict[str, Any] | None = None
    mode: Literal["live_llm", "deterministic_demo"] = "deterministic_demo"
    model_provider: str = "deterministic_demo"
    model_name: str | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    estimated_cost_usd: Decimal | None = None
    fallback_used: bool = False
    warnings: list[str] = field(default_factory=list)


def detect_provider(model_name: str) -> str:
    lowered = model_name.lower()
    if lowered.startswith(("openai/", "gpt-", "o1", "o3", "o4")):
        return "openai"
    if lowered.startswith(("gemini/", "vertex_ai/", "gemini-")):
        return "gemini"
    if lowered.startswith(("qwen/", "dashscope/", "openai/qwen", "qwen-")):
        return "qwen"
    if lowered.startswith(("anthropic/", "claude-")):
        return "anthropic"
    return "custom"


class LiteLLMGateway:
    """Provider-agnostic LiteLLM client supporting OpenAI, Gemini, Qwen, and fallbacks."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    @property
    def is_live_configured(self) -> bool:
        return self._settings.has_llm_provider_configured

    @property
    def mode(self) -> Literal["live_llm", "deterministic_demo"]:
        return "live_llm" if self.is_live_configured else "deterministic_demo"

    def provider_status(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "default_model": self._settings.litellm_default_model or None,
            "fallback_models": list(self._settings.litellm_fallback_models),
            "configured_providers": self._settings.configured_llm_providers,
            "providers": {
                "openai": bool(self._settings.openai_api_key),
                "gemini": bool(self._settings.gemini_api_key),
                "qwen": bool(self._settings.qwen_api_key),
                "anthropic": bool(self._settings.anthropic_api_key),
            },
        }

    def _build_provider_kwargs(self, model_name: str) -> tuple[str, dict[str, Any]]:
        provider = detect_provider(model_name)
        kwargs: dict[str, Any] = {
            "timeout": self._settings.llm_timeout_seconds,
            "temperature": self._settings.llm_temperature,
        }
        resolved_model = model_name

        if provider == "openai" and self._settings.openai_api_key:
            kwargs["api_key"] = self._settings.openai_api_key
        elif provider == "gemini" and self._settings.gemini_api_key:
            kwargs["api_key"] = self._settings.gemini_api_key
        elif provider == "qwen" and self._settings.qwen_api_key:
            kwargs["api_key"] = self._settings.qwen_api_key
            if self._settings.qwen_api_base:
                kwargs["api_base"] = self._settings.qwen_api_base
            if resolved_model.startswith("qwen/"):
                # DashScope OpenAI-compatible routing via LiteLLM
                resolved_model = f"openai/{resolved_model.split('/', 1)[1]}"
        elif provider == "anthropic" and self._settings.anthropic_api_key:
            kwargs["api_key"] = self._settings.anthropic_api_key

        return resolved_model, kwargs

    def _candidate_models(self) -> list[str]:
        candidates: list[str] = []
        if self._settings.litellm_default_model:
            candidates.append(self._settings.litellm_default_model)
        for fallback in self._settings.litellm_fallback_models:
            if fallback and fallback not in candidates:
                candidates.append(fallback)
        return candidates

    async def complete_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        expect_json: bool = True,
    ) -> LLMCompletionResult:
        """Invoke LiteLLM with configured model + fallbacks; raises LLMProviderError on failure."""
        candidates = self._candidate_models()
        if not candidates or not self.is_live_configured:
            return LLMCompletionResult(
                content="",
                parsed_json=None,
                mode="deterministic_demo",
                model_provider="deterministic_demo",
                model_name=None,
            )

        errors: list[str] = []
        attempted: list[str] = []

        for idx, model_name in enumerate(candidates):
            attempted.append(model_name)
            provider = detect_provider(model_name)
            resolved_model, extra_kwargs = self._build_provider_kwargs(model_name)
            if expect_json:
                extra_kwargs["response_format"] = {"type": "json_object"}

            try:
                response = await litellm.acompletion(
                    model=resolved_model,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    **extra_kwargs,
                )
                content = (response.choices[0].message.content or "").strip()
                usage = getattr(response, "usage", None)
                prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
                completion_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
                total_tokens = int(
                    getattr(usage, "total_tokens", prompt_tokens + completion_tokens) or 0
                )

                cost_val: Decimal | None = None
                try:
                    raw_cost = litellm.completion_cost(completion_response=response)
                    if raw_cost is not None:
                        cost_val = Decimal(str(round(float(raw_cost), 6)))
                except Exception:
                    cost_val = None

                parsed: dict[str, Any] | None = None
                if expect_json and content:
                    cleaned = content
                    if cleaned.startswith("```"):
                        cleaned = cleaned.strip("`")
                        if cleaned.startswith("json"):
                            cleaned = cleaned[4:].strip()
                    parsed = json.loads(cleaned)

                return LLMCompletionResult(
                    content=content,
                    parsed_json=parsed,
                    mode="live_llm",
                    model_provider=provider,
                    model_name=model_name,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    total_tokens=total_tokens,
                    estimated_cost_usd=cost_val,
                    fallback_used=idx > 0,
                    warnings=errors,
                )
            except Exception as exc:
                err_msg = f"{model_name} ({provider}): {exc}"
                logger.warning("LiteLLM completion failed for %s", err_msg)
                errors.append(err_msg)

        raise LLMProviderError(
            f"All configured LLM providers failed: {'; '.join(errors)}",
            attempted_models=attempted,
        )
