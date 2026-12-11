"""
Pricing utilities for cheaprouter.

Cost calculation, comparison tables, and savings reporting.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional
from bands import PriceBand, to_utc
from providers import ProviderConfig, ModelConfig, VALID_TIERS, resolve_api_key


def now() -> datetime:
    """The pricing clock (SC4a): the current time in UTC.

    The ONLY place cheaprouter reads the wall clock to choose a time-of-day price
    band. A request captures it once (server.py, at request start) and passes the
    same instant to routing, actual cost and savings, so the estimate and the
    actual bill use the same band. Tests replace this function (or pass `now=`)
    to pin the clock."""
    return datetime.now(timezone.utc)


def resolve_now(at: Optional[datetime] = None) -> datetime:
    """`at` in UTC, or the pricing clock (now()) when `at` is None."""
    return to_utc(at) if at is not None else to_utc(now())


@dataclass
class CostEstimate:
    provider_id: str
    provider_name: str
    region: str
    tier: str
    model_id: str
    input_tokens: int
    output_tokens: int
    input_cost_usd: float
    output_cost_usd: float
    total_cost_usd: float
    latency_ms: int
    is_configured: bool
    cached_input_tokens: int = 0          # of input_tokens, how many were cache hits (S3)
    cache_supported: bool = False         # do the applied rates have a cache-hit price?
    price_band: PriceBand = field(default_factory=PriceBand)   # which band priced this (SC4a)

    @classmethod
    def compute(
        cls,
        provider_id: str,
        provider: ProviderConfig,
        model: ModelConfig,
        tier: str,
        input_tokens: int,
        output_tokens: int,
        user_keys: dict[str, str],
        cached_input_tokens: int = 0,
        now: Optional[datetime] = None,
    ) -> "CostEstimate":
        # Price bands (SC4a): the rates are the model's base prices unless a time
        # band contains `now` or the prompt (input_tokens, cached included) exceeds
        # a prompt tier's threshold; see bands.py. `now` defaults to the pricing
        # clock; callers pricing one request pass the instant they captured.
        rates, band = model.rates_for(input_tokens, resolve_now(now))

        # Split input into fresh vs cached. Cached tokens are billed at the applied
        # rates' cache-hit price when they have one; otherwise they fall back to the
        # applied input price (a provider, or a band, with no cache discount is
        # never wrongly advantaged). (S3, SC4a)
        cached = max(0, min(cached_input_tokens, input_tokens))
        fresh = input_tokens - cached
        cache_supported = rates.cached_input_price_per_1m is not None
        cache_rate = rates.cached_input_price_per_1m if cache_supported else rates.input_price_per_1m

        input_cost = (
            (fresh / 1_000_000) * rates.input_price_per_1m
            + (cached / 1_000_000) * cache_rate
        )
        output_cost = (output_tokens / 1_000_000) * rates.output_price_per_1m
        return cls(
            provider_id=provider_id,
            provider_name=provider.name,
            region=provider.region,
            tier=tier,
            model_id=model.model_id,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            input_cost_usd=round(input_cost, 8),
            output_cost_usd=round(output_cost, 8),
            total_cost_usd=round(input_cost + output_cost, 8),
            latency_ms=provider.latency_ms,
            is_configured=bool(resolve_api_key(provider_id, user_keys)),
            cached_input_tokens=cached,
            cache_supported=cache_supported,
            price_band=band,
        )

    def to_dict(self) -> dict:
        return {
            "provider_id": self.provider_id,
            "provider_name": self.provider_name,
            "region": self.region,
            "tier": self.tier,
            "model_id": self.model_id,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "input_cost_usd": self.input_cost_usd,
            "output_cost_usd": self.output_cost_usd,
            "total_cost_usd": self.total_cost_usd,
            "latency_ms": self.latency_ms,
            "is_configured": self.is_configured,
            "cached_input_tokens": self.cached_input_tokens,
            "cache_supported": self.cache_supported,
            # SC4a: the band that priced this estimate; null on an axis = base prices.
            "price_band": self.price_band.to_dict(),
        }


def ranking_key(e: "CostEstimate") -> tuple:
    """Sort key for routing: cost, then latency, then provider_id, then model_id
    (see estimate_all_providers for why)."""
    return (e.total_cost_usd, e.latency_ms, e.provider_id, e.model_id)


def estimate_all_providers(
    providers: dict,
    tier: str,
    input_tokens: int,
    output_tokens: int,
    user_keys: dict[str, str] = None,
    cached_input_tokens: int = 0,
    now: Optional[datetime] = None,
) -> list[CostEstimate]:
    """
    Compute cost estimates for every (provider, model) pair at a given tier,
    cheapest first. A provider that lists several models in the tier (SC3a)
    contributes one estimate per model; one listing a single model contributes
    one, exactly as before.

    The order is total, deterministic and independent of the order of providers
    and models in prices.json (ST6, SC3a):
      1. total_cost_usd (cache-aware, at these token counts) — always primary;
      2. latency_ms (the provider's region latency class), lower first — among
         providers that cost exactly the same for this request, the one that
         answers sooner is strictly better for the caller. The other fields were
         considered and rejected: the cache rate is already priced into the total
         at this request's cache split, so preferring a cheaper cache rate on a
         cost tie would reward a discount this request does not use; a larger
         context window or a region label says nothing about which tied provider
         serves *this* request better;
      3. provider_id, alphabetically — a stable key so two providers tied
         on cost and latency still sort the same on every load;
      4. model_id, alphabetically (SC3a) — the final key, for two models of the
         same provider at the same cost (latency is per provider, so it can't
         separate them). Before SC3a no two estimates shared a provider_id, so
         this key never decides between single-model providers and the order
         of a single-model table is unchanged.

    Every estimate is priced at the same instant (SC4a): `now`, or the pricing
    clock read once here, so a time band can't start halfway through a ranking.
    """
    if user_keys is None:
        user_keys = {}
    at = resolve_now(now)
    if tier not in VALID_TIERS:
        raise ValueError(f"Invalid tier '{tier}'. Must be one of: {sorted(VALID_TIERS)}")

    estimates = []
    for provider_id, provider in providers.items():
        for model in provider.models_for(tier):
            estimates.append(
                CostEstimate.compute(
                    provider_id=provider_id,
                    provider=provider,
                    model=model,
                    tier=tier,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    user_keys=user_keys,
                    cached_input_tokens=cached_input_tokens,
                    now=at,
                )
            )

    return sorted(estimates, key=ranking_key)


def compute_savings(chosen: CostEstimate, baseline: CostEstimate) -> dict:
    """
    Compute savings of chosen provider vs. a baseline (typically the most expensive).
    Returns absolute savings in USD and percentage.
    """
    saved_usd = baseline.total_cost_usd - chosen.total_cost_usd
    pct = (saved_usd / baseline.total_cost_usd * 100) if baseline.total_cost_usd > 0 else 0.0
    return {
        "saved_usd": round(saved_usd, 8),
        "saved_pct": round(pct, 2),
        "vs_provider": baseline.provider_name,
        "vs_model_id": baseline.model_id,
        "vs_cost_usd": baseline.total_cost_usd,
    }


def format_pricing_table(estimates: list[CostEstimate], too_small=frozenset()) -> str:
    """Render a markdown table of all provider estimates for a given tier.
    `too_small` holds the (provider_id, model_id) pairs whose context window
    can't hold the request (SC4a): their Configured cell says so, key or not."""
    lines = [
        "| # | Provider | Region | Model | Input cost | Output cost | Total | Latency | Configured |",
        "|---|----------|--------|-------|-----------|------------|-------|---------|------------|",
    ]
    for i, e in enumerate(estimates, 1):
        if (e.provider_id, e.model_id) in too_small:
            configured = "⛔ too small (✅ key)" if e.is_configured else "⛔ too small (no key)"
        else:
            configured = "✅" if e.is_configured else "⚠️ no key"
        lines.append(
            f"| {i} | {e.provider_name} | {e.region.upper()} | `{e.model_id}` "
            f"| ${e.input_cost_usd:.6f} | ${e.output_cost_usd:.6f} "
            f"| **${e.total_cost_usd:.6f}** | ~{e.latency_ms}ms | {configured} |"
        )
    return "\n".join(lines)
