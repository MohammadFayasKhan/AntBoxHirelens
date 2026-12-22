"""Public-reference token cost estimation for Gemini, Groq, and Mock providers.

Prices below are **illustrative public reference rates** used only to report
estimated USD spend when token counts are returned by a live provider. They are
not billed invoices; verify current vendor pricing before budgeting production runs.
Deterministic mock calls always record exact zero cost.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.services.llm.schemas import LLMUsage, ProviderName


@dataclass(frozen=True)
class ModelPricing:
    """Reference price per 1,000,000 tokens in USD."""

    input_per_million_usd: float
    output_per_million_usd: float
    label: str


# Fallback rates apply when a user overrides the model ID with an unlisted variant.
REFERENCE_PRICING: dict[str, ModelPricing] = {
    "gemini-2.5-flash": ModelPricing(0.15, 0.60, "ref_gemini_2_5_flash_2025"),
    "gemini-2.5-flash-lite": ModelPricing(0.10, 0.40, "ref_gemini_2_5_flash_lite_2025"),
    "gemini-2.0-flash": ModelPricing(0.10, 0.40, "ref_gemini_2_0_flash_2025"),
    "gemini-1.5-flash": ModelPricing(0.075, 0.30, "ref_gemini_1_5_flash_2025"),
    "llama-3.3-70b-versatile": ModelPricing(0.59, 0.79, "ref_groq_llama_3_3_70b"),
    "llama-3.1-8b-instant": ModelPricing(0.05, 0.08, "ref_groq_llama_3_1_8b"),
    "openai/gpt-oss-120b": ModelPricing(0.15, 0.60, "ref_groq_gpt_oss_120b"),
    "openai/gpt-oss-20b": ModelPricing(0.075, 0.30, "ref_groq_gpt_oss_20b"),
}

DEFAULT_PROVIDER_PRICING: dict[ProviderName, ModelPricing] = {
    "gemini": ModelPricing(0.15, 0.60, "ref_gemini_default_estimate"),
    "groq": ModelPricing(0.59, 0.79, "ref_groq_default_estimate"),
    "mock": ModelPricing(0.0, 0.0, "deterministic_zero_cost"),
}


def estimate_usage_cost(
    provider: ProviderName,
    model_name: str,
    prompt_tokens: int,
    completion_tokens: int,
) -> LLMUsage:
    """Build an ``LLMUsage`` record with estimated USD cost from measured token counts."""
    safe_prompt = max(0, int(prompt_tokens))
    safe_completion = max(0, int(completion_tokens))
    total = safe_prompt + safe_completion

    if provider == "mock":
        return LLMUsage(
            prompt_tokens=0,
            completion_tokens=0,
            total_tokens=0,
            estimated_cost_usd=0.0,
            pricing_basis="deterministic_zero_cost",
        )

    pricing = REFERENCE_PRICING.get(model_name, DEFAULT_PROVIDER_PRICING[provider])
    cost = (safe_prompt / 1_000_000.0) * pricing.input_per_million_usd + (
        safe_completion / 1_000_000.0
    ) * pricing.output_per_million_usd
    return LLMUsage(
        prompt_tokens=safe_prompt,
        completion_tokens=safe_completion,
        total_tokens=total,
        estimated_cost_usd=round(cost, 8),
        pricing_basis=f"estimate:{pricing.label}",
    )
