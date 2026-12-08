"""
Routing decision engine for cheaprouter.

Selects the cheapest available (provider, model) pair given a tier and
constraints. A provider may list several models in a tier (SC3a); each is a
separate candidate. Priority order (configurable via env):
  1. Price (always primary). Exact cost ties break on latency, then provider_id,
     then model_id (pricing.ranking_key, ST6/SC3a), so the result never depends
     on the order of providers or models in prices.json.
  2. Availability (provider must have API key configured)
  3. Latency (exclude high-latency providers when latency_sensitive=True)
  4. Region preference (optional allow/block lists)

Latency sensitivity: when True, providers with latency > LATENCY_THRESHOLD_MS
are excluded from the routing pool entirely. This mainly affects Chinese providers
(DeepSeek, Qwen) which add ~390ms RTT from Buenos Aires.
"""

import os
from dataclasses import dataclass
from typing import Optional

from providers import ProviderConfig, VALID_TIERS, resolve_api_key
from datetime import datetime

from pricing import CostEstimate, estimate_all_providers, compute_savings, resolve_now

# Providers with latency above this threshold are excluded when latency_sensitive=True
LATENCY_THRESHOLD_MS = int(os.getenv("LATENCY_THRESHOLD_MS", "300"))

# Providers in these regions are always blocked (comma-separated env var)
# e.g. BLOCKED_REGIONS=cn  would disable DeepSeek and Qwen globally
_blocked_regions_env = os.getenv("BLOCKED_REGIONS", "")
GLOBALLY_BLOCKED_REGIONS: set[str] = {
    r.strip() for r in _blocked_regions_env.split(",") if r.strip()
}


@dataclass
class RoutingDecision:
    winner: Optional[CostEstimate]
    all_estimates: list[CostEstimate]
    excluded: list[dict]          # providers that were filtered out and why
    savings: Optional[dict]       # vs. the most expensive other eligible provider
    tier: str
    latency_sensitive: bool
    deprioritized: list = None    # provider_ids sunk to the back for poor health (S8)
    ranked_pool: list = None      # eligible provider_ids in routing order, each once (S2)
    ranked_entries: list = None   # eligible {provider_id, model_id} in routing order — the failover sequence (SC3a)
    priced_at: Optional[datetime] = None   # the instant every estimate was priced at (SC4a)

    def to_dict(self) -> dict:
        return {
            "winner": self.winner.to_dict() if self.winner else None,
            "all_estimates": [e.to_dict() for e in self.all_estimates],
            "excluded": self.excluded,
            "savings": self.savings,
            "tier": self.tier,
            "latency_sensitive": self.latency_sensitive,
            "deprioritized": self.deprioritized or [],
            "ranked_pool": self.ranked_pool or [],
            "ranked_entries": [dict(e) for e in (self.ranked_entries or [])],
        }


def route(
    providers: dict[str, ProviderConfig],
    tier: str,
    input_tokens: int,
    output_tokens: int,
    user_keys: dict[str, str] = None,
    latency_sensitive: bool = False,
    excluded_providers: Optional[list[str]] = None,
    allowed_regions: Optional[list[str]] = None,
    health_aware: bool = True,
    health_snapshot: Optional[dict] = None,
    cached_input_tokens: int = 0,
    now: Optional[datetime] = None,
    reserve_output_tokens: Optional[int] = None,
) -> RoutingDecision:
    """
    Select the cheapest available provider for the given tier and constraints.

    Args:
        providers:           Full provider registry (from providers.py)
        tier:                Capability tier (tier_fast | tier_balanced | tier_powerful)
        input_tokens:        Estimated input token count
        output_tokens:       Estimated output token count
        user_keys:           BYOK dict of {provider_id: api_key} from the caller
        latency_sensitive:   Exclude providers above LATENCY_THRESHOLD_MS
        excluded_providers:  Provider IDs to skip (e.g. ["openai", "groq"])
        allowed_regions:     If set, only consider providers in these regions
        health_aware:        When True (default), providers failing recently are
                             deprioritized — moved behind healthy providers while
                             staying eligible. Never excludes; a blip won't strand
                             a caller. Set False for pure cost ordering.
        health_snapshot:     Precomputed health map (from health.provider_health()).
                             When None and health_aware is True, it is computed here.
        now:                 The instant to price at (SC4a time bands), UTC. None
                             reads the pricing clock (pricing.now) once. Pass the
                             instant captured at request start so actual cost and
                             savings use the same band as this estimate.
        reserve_output_tokens: Output tokens the request must leave room for in
                             a model's context window (SC4a context check).
                             None = output_tokens. route_completion passes its
                             max_tokens, the cap the provider checks.

    Returns:
        RoutingDecision with winner, full ranking, exclusion reasons, and savings.
    """
    if user_keys is None:
        user_keys = {}
    if tier not in VALID_TIERS:
        raise ValueError(f"Invalid tier '{tier}'. Valid: {sorted(VALID_TIERS)}")

    excluded_ids = set(excluded_providers or [])
    at = resolve_now(now)
    all_estimates = estimate_all_providers(providers, tier, input_tokens, output_tokens, user_keys,
                                           cached_input_tokens, now=at)

    pool: list[CostEstimate] = []
    excluded_raw: list[tuple[CostEstimate, str]] = []

    reserve = output_tokens if reserve_output_tokens is None else reserve_output_tokens
    for est in all_estimates:
        reason = _exclusion_reason(
            est,
            excluded_ids=excluded_ids,
            latency_sensitive=latency_sensitive,
            allowed_regions=allowed_regions,
        ) or context_window_reason(
            _context_window(providers, est), input_tokens, reserve)
        if reason:
            excluded_raw.append((est, reason))
        else:
            pool.append(est)
    excluded = _excluded_rows(excluded_raw)

    if not pool:
        return RoutingDecision(
            winner=None,
            all_estimates=all_estimates,
            excluded=excluded,
            savings=None,
            tier=tier,
            latency_sensitive=latency_sensitive,
            priced_at=at,
        )

    # Health-aware reordering (S8): keep the cost order, but sink providers that
    # are failing recently to the back of the pool. Never removes them — an
    # unhealthy provider is still chosen if it's the only option left.
    deprioritized: list[str] = []
    if health_aware:
        snap = health_snapshot
        if snap is None:
            try:
                from health import provider_health
                snap = provider_health()
            except Exception:
                snap = {}
        from health import is_healthy
        # stable partition: healthy first (cost order preserved), unhealthy after.
        # Health is per provider (ST5): every model of an unhealthy provider sinks.
        healthy_pool = [e for e in pool if is_healthy(e.provider_id, snap)]
        unhealthy_pool = [e for e in pool if not is_healthy(e.provider_id, snap)]
        deprioritized = _unique(e.provider_id for e in unhealthy_pool)
        pool = healthy_pool + unhealthy_pool

    winner = pool[0]

    # Savings vs. the most expensive eligible OTHER provider, each represented by
    # its cheapest eligible model in the tier (what switching to it would cost).
    # The winner's own pricier models are not a baseline; with no other eligible
    # provider there is nothing to compare against. On a one-model-per-provider
    # pool this is exactly the pre-SC3a "most expensive in the pool".
    savings = None
    others = cheapest_per_provider(e for e in pool if e.provider_id != winner.provider_id)
    if others:
        most_expensive = max(others, key=lambda e: e.total_cost_usd)
        if most_expensive.total_cost_usd > winner.total_cost_usd:
            savings = compute_savings(winner, most_expensive)

    decision = RoutingDecision(
        winner=winner,
        all_estimates=all_estimates,
        excluded=excluded,
        savings=savings,
        tier=tier,
        latency_sensitive=latency_sensitive,
        priced_at=at,
    )
    decision.deprioritized = deprioritized
    # ranked_pool keeps its pre-SC3a meaning and type: provider_ids, each once,
    # in the order their first (cheapest) model ranks. ranked_entries is the full
    # failover sequence, one entry per (provider, model).
    decision.ranked_pool = _unique(e.provider_id for e in pool)
    decision.ranked_entries = [{"provider_id": e.provider_id, "model_id": e.model_id}
                               for e in pool]
    return decision


def cheapest_per_provider(estimates) -> list[CostEstimate]:
    """One estimate per provider, its cheapest (the first listed on an exact tie),
    in the order each provider first appears."""
    best: dict[str, CostEstimate] = {}
    for e in estimates:
        cur = best.get(e.provider_id)
        if cur is None or e.total_cost_usd < cur.total_cost_usd:
            best[e.provider_id] = e
    return list(best.values())


def _excluded_rows(rows: list[tuple[CostEstimate, str]]) -> list[dict]:
    """Exclusion rows, one per (provider, reason) in first-seen order. Every
    reason _exclusion_reason gives is provider-level (key, caller exclusion,
    region, latency), so a provider listing several models in the tier gets one
    row: `model_id` is its first (cheapest) model, as for a one-model tier, and
    `model_ids` lists them all in ranked order. A one-model tier's row is
    unchanged: no `model_ids`. The context-window reason (SC4a) is per model and
    names the window, so models of one provider sharing a window share a row;
    a provider-level reason, checked first, always wins over it."""
    grouped: dict[tuple[str, str], list[str]] = {}
    for est, reason in rows:
        grouped.setdefault((est.provider_id, reason), []).append(est.model_id)
    out = []
    for (pid, reason), mids in grouped.items():
        row = {"provider_id": pid, "model_id": mids[0]}
        if len(mids) > 1:
            row["model_ids"] = mids
        row["reason"] = reason
        out.append(row)
    return out


# Exclusion reasons callers classify (server.py's "no eligible providers" message).
NO_KEY_REASON = "no API key provided for this provider"
CONTEXT_WINDOW_REASON = "prompt exceeds context window"


def context_window_reason(context_window: Optional[int], input_tokens: int,
                          reserve_output_tokens: int) -> Optional[str]:
    """SC4a context-window eligibility: a model is ineligible when the request's
    input tokens (cached included) plus the output tokens it must leave room for
    exceed its context_window. Exactly at the window still fits (strict >). A
    model with no (or a zero) context_window is never excluded on this ground.
    Model-level, unlike every other reason: only the models too small for the
    request are excluded, never their whole provider."""
    if not context_window:
        return None
    need = input_tokens + max(0, reserve_output_tokens)
    if need > context_window:
        return (f"{CONTEXT_WINDOW_REASON} ({need:,} tokens incl. "
                f"{max(0, reserve_output_tokens):,} reserved for output > {context_window:,})")
    return None


def _context_window(providers: dict, est: CostEstimate) -> Optional[int]:
    prov = providers.get(est.provider_id)
    model = prov.model_for(est.tier, est.model_id) if prov else None
    return getattr(model, "context_window", None)


def _unique(items) -> list:
    """Items in first-seen order, each once."""
    out: list = []
    for x in items:
        if x not in out:
            out.append(x)
    return out


def _exclusion_reason(
    est: CostEstimate,
    excluded_ids: set[str],
    latency_sensitive: bool,
    allowed_regions: Optional[list[str]],
) -> Optional[str]:
    """Return an exclusion reason string, or None if the provider is eligible."""
    if not est.is_configured:
        return NO_KEY_REASON
    if est.provider_id in excluded_ids:
        return "explicitly excluded by caller"
    if est.region in GLOBALLY_BLOCKED_REGIONS:
        return f"region '{est.region}' is globally blocked (BLOCKED_REGIONS env)"
    if allowed_regions and est.region not in allowed_regions:
        return f"region '{est.region}' not in allowed_regions={allowed_regions}"
    if latency_sensitive and est.latency_ms > LATENCY_THRESHOLD_MS:
        return (
            f"latency {est.latency_ms}ms exceeds threshold {LATENCY_THRESHOLD_MS}ms "
            f"(latency_sensitive=True)"
        )
    return None
