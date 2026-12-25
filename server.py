"""
cheaprouter — MCP server for cheap token routing.

BYOK (Bring Your Own Keys): callers supply their provider API keys per request.
The server holds no credentials — routing intelligence is the value, not API access.

Tools:
  arbitrage_get_pricing        — Full price comparison table for a tier + volume
  arbitrage_estimate_cost      — Pre-flight cost estimate before committing a request
  arbitrage_route_completion   — Route and execute a completion on the cheapest provider
  arbitrage_provider_status    — Availability and config status per provider
  arbitrage_get_history        — Past routing decisions with spend and savings summary
  arbitrage_spend_report       — Spend by provider / tier / day
  arbitrage_set_budget         — Monthly budget alert for a session token
  arbitrage_provider_health    — Recent success rate per provider
  arbitrage_count_tokens       — Count input tokens (o200k_base)
  arbitrage_check_price_drift  — Compare fetchable prices against prices.json

Run (local):
  python server.py --stdio     (stdio — for Claude Desktop / local MCP clients;
                                provider env keys may fill in for missing api_keys)
  python server.py             (streamable HTTP on $PORT, default 8081 — matches MCPize
                                cloud; only per-request api_keys count unless
                                ARBITRAGE_ALLOW_ENV_KEYS=1)

Deploy (MCPize):
  mcpize deploy                (no secrets needed — users supply keys per request)
"""

import asyncio
import json
import sys
import time
from typing import Optional

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

import os
_PORT = int(os.environ.get("PORT", 8081))

from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, Field, ConfigDict, field_validator

from providers import PROVIDERS, VALID_TIERS, resolve_api_key
from pricing import (CostEstimate, compute_savings, estimate_all_providers, format_pricing_table,
                     resolve_now)
from bands import bands_view
from pricing_table import price_table_status, is_stale, age_days, _allow_stale, VERIFIED_AT, MAX_AGE_DAYS
from router import CONTEXT_WINDOW_REASON, NO_KEY_REASON, context_window_reason, route
from health import provider_health
from client import (call_provider, is_model_unavailable_error, is_transient_error,
                    stream_provider, stream_supported, CompletionResult)
from tokens import count_message_tokens
from history import (
    log_decision, read_history, history_summary,
    spend_report, set_budget, budget_status, caller_scope,
)

mcp = FastMCP(
    "cheaprouter",
    host="0.0.0.0",
    port=_PORT,
)

# ─── Shared field definitions ─────────────────────────────────────────────────

TIER_DESC = "Capability tier: 'tier_fast' (cheap/fast), 'tier_balanced' (mid-range), 'tier_powerful' (flagship)"

CACHE_DESC = "Of input_tokens, how many are expected to be cache hits. Models with a cache-read price in prices.json (Anthropic, OpenAI, Gemini, Groq, Mistral, DeepSeek, Grok, and qwen-max) bill these far cheaper, which can change which provider is cheapest. Models without one (currently mistral-small-latest, qwen-flash, qwen3.7-flash and qwen-plus) bill them at the full input rate. Default 0."

API_KEYS_DESC = (
    "Your provider API keys as a dict. Supply only the providers you want eligible. "
    'Example: {"anthropic": "sk-ant-...", "openai": "sk-...", "groq": "gsk_...", '
    '"deepseek": "sk-...", "gemini": "AIza...", "mistral": "...", "qwen": "sk-...", "grok": "xai-..."}. '
    "Keys are used only for this request and never stored or logged. A hosted (HTTP) "
    "server never falls back to the operator's environment keys."
)

PROVIDER_IDS = ["anthropic", "openai", "gemini", "groq", "mistral", "deepseek", "qwen", "grok"]


# ─── Input models ─────────────────────────────────────────────────────────────

class GetPricingInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    tier: str = Field(..., description=TIER_DESC)
    input_tokens: int = Field(1000, description="Estimated input token count", ge=1, le=2_000_000)
    output_tokens: int = Field(500, description="Estimated output token count", ge=1, le=500_000)
    cached_input_tokens: int = Field(0, description=CACHE_DESC, ge=0, le=2_000_000)
    api_keys: dict[str, str] = Field(default_factory=dict, description=API_KEYS_DESC)

    @field_validator("tier")
    @classmethod
    def validate_tier(cls, v: str) -> str:
        if v not in VALID_TIERS:
            raise ValueError(f"tier must be one of: {sorted(VALID_TIERS)}")
        return v


class EstimateCostInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    tier: str = Field(..., description=TIER_DESC)
    input_tokens: int = Field(..., description="Estimated input token count", ge=1, le=2_000_000)
    output_tokens: int = Field(..., description="Estimated output token count", ge=1, le=500_000)
    cached_input_tokens: int = Field(0, description=CACHE_DESC, ge=0, le=2_000_000)
    api_keys: dict[str, str] = Field(default_factory=dict, description=API_KEYS_DESC)
    latency_sensitive: bool = Field(False, description="Exclude high-latency providers (>300ms, mainly CN region)")
    excluded_providers: list[str] = Field(default_factory=list, description="Provider IDs to exclude")
    allowed_regions: Optional[list[str]] = Field(None, description="Restrict to these regions only, e.g. ['us', 'eu']")

    @field_validator("tier")
    @classmethod
    def validate_tier(cls, v: str) -> str:
        if v not in VALID_TIERS:
            raise ValueError(f"tier must be one of: {sorted(VALID_TIERS)}")
        return v


class RouteCompletionInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    messages: list[dict] = Field(..., description='Conversation messages: [{"role": "user", "content": "..."}]', min_length=1)
    tier: str = Field("tier_fast", description=TIER_DESC)
    api_keys: dict[str, str] = Field(..., description=API_KEYS_DESC)
    system_prompt: Optional[str] = Field(None, description="Optional system prompt")
    max_tokens: int = Field(2048, description="Max output tokens", ge=1, le=32_000)
    latency_sensitive: bool = Field(False, description="Exclude high-latency providers (>300ms)")
    excluded_providers: list[str] = Field(default_factory=list, description="Provider IDs to skip")
    allowed_regions: Optional[list[str]] = Field(None, description="Restrict routing to these regions")
    estimated_output_tokens: int = Field(500, description="Estimated output tokens for pre-flight cost routing", ge=1, le=500_000)
    cached_input_tokens: int = Field(0, description=CACHE_DESC, ge=0, le=2_000_000)
    stream: bool = Field(False, description="Consume the provider's streaming endpoint (S5). Lowers time-to-first-token and reports it; the full text is still returned as one result at the end. Failover applies only before the first streamed token — a mid-stream error is terminal. Only Anthropic and OpenAI-compatible providers can stream; others fall back to a normal call.")
    session: Optional[str] = Field(None, description="Opaque session token to attribute spend to you. Reused across requests to track your own cumulative spend; never mapped to your identity.")
    health_aware: bool = Field(True, description="When True (default), providers that have been failing recently are deprioritized — moved behind all healthy providers whatever their price, but never excluded. Health is scored on the server's global history, shared across users, counting only provider-side failures (429/5xx/timeouts/connection errors, never bad keys or bad requests), capping how much any one session contributes, and requiring failures from at least two sessions by default. Set False for pure cheapest-first routing.")
    max_failover: int = Field(2, description="On a transient error (429/5xx/timeout/connection error) or when a provider reports the model retired or unavailable, how many additional attempts to make, in ranked order, before giving up. A candidate is one provider's model: a provider listing several models in the tier can be tried once per model, so a retired model can fall back to the same provider's next model. A transient error skips the rest of that provider's models and goes to the next provider. 0 disables failover. Other non-transient errors (bad key, bad request) never fail over.", ge=0, le=7)

    @field_validator("tier")
    @classmethod
    def validate_tier(cls, v: str) -> str:
        if v not in VALID_TIERS:
            raise ValueError(f"tier must be one of: {sorted(VALID_TIERS)}")
        return v


class ProviderStatusInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider_id: Optional[str] = Field(None, description="Specific provider to check. If omitted, returns all providers.")
    api_keys: dict[str, str] = Field(default_factory=dict, description=API_KEYS_DESC)


class GetHistoryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    limit: int = Field(20, description="Number of recent records to return", ge=1, le=100)
    summary_only: bool = Field(False, description="If True, return aggregated stats only")
    session: Optional[str] = Field(None, description="Your session token; you see only that token's records. Omit to see only the shared 'anon' session's records (calls made without a token), never other sessions'. An all-sessions view exists only when the operator sets ARBITRAGE_ALLOW_GLOBAL_READS=1.")


class SpendReportInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    session: Optional[str] = Field(None, description="Your session token; the report covers only that token's spend. Omit to report only the shared 'anon' session's spend (calls made without a token), never other sessions'. An all-sessions report exists only when the operator sets ARBITRAGE_ALLOW_GLOBAL_READS=1.")
    limit: int = Field(500, description="Max records to aggregate", ge=1, le=2000)
    since: Optional[str] = Field(None, description="ISO date/datetime (e.g. '2026-09-01'); exclude older records.")


class SetBudgetInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    session: str = Field(..., description="Your session token — the budget is scoped to it.")
    monthly_usd: float = Field(..., description="Monthly spend budget in USD.", gt=0)


class ProviderHealthInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    window: Optional[int] = Field(None, description="How many recent routing records to score over (default 50).", ge=1, le=2000)


class CountTokensInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    messages: list[dict] = Field(..., description='Conversation messages: [{"role": "user", "content": "..."}]', min_length=1)
    system_prompt: Optional[str] = Field(None, description="Optional system prompt to include in the count.")


class CheckPriceDriftInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    propose: bool = Field(False, description="If True, also return a candidate updated price table applying the detected drifts (for human review — not written to disk, verified_at not advanced).")


async def _run_streaming(provider, model, api_key, messages, system_prompt, max_tokens):
    """
    Consume a provider's stream into a CompletionResult, tracking time-to-first-token.

    Errors raised BEFORE the first text chunk propagate normally so the caller's
    failover can classify them. Once any text has arrived, an error is terminal
    (the caller must not fail over — partial output may already be committed).
    Returns (CompletionResult, ttft_ms, started) where `started` is True once the
    first chunk arrived — the caller uses it to decide whether failover is allowed.
    """
    t0 = time.monotonic()
    parts: list[str] = []
    in_tok = out_tok = 0
    model_id = model.model_id
    ttft_ms = None
    started = False

    agen = stream_provider(provider, model, api_key, messages, system_prompt, max_tokens)
    try:
        async for chunk in agen:
            if chunk.text:
                if not started:
                    started = True
                    ttft_ms = int((time.monotonic() - t0) * 1000)
                parts.append(chunk.text)
            if chunk.model_id:
                model_id = chunk.model_id
            if chunk.done:
                in_tok = chunk.input_tokens_used or in_tok
                out_tok = chunk.output_tokens_used or out_tok
    except Exception as exc:
        # Mark whether output had already begun, so the caller can decide if
        # failover is still safe (it is not, once tokens have been streamed).
        setattr(exc, "_cheaprouter_stream_started", started)
        raise

    latency_ms = int((time.monotonic() - t0) * 1000)
    result = CompletionResult(
        text="".join(parts),
        input_tokens_used=in_tok,
        output_tokens_used=out_tok,
        latency_ms=latency_ms,
        model_id=model_id,
        raw_response={},
    )
    return result, (ttft_ms if ttft_ms is not None else latency_ms), started


def _price_at(pid: str, model_id: str, tier: str, input_tokens: int, output_tokens: int,
              cached_input_tokens: int, now) -> CostEstimate:
    """Price one (provider, model) at the given token counts with the same
    cache- and band-aware formula routing uses (pricing.CostEstimate.compute).
    `now` is the instant captured at request start (SC4a), so actual cost and
    savings fall in the same time band as the routing estimate; the prompt tier
    follows these (actual) input tokens, which is what the provider bills."""
    provider = PROVIDERS[pid]
    return CostEstimate.compute(
        provider_id=pid, provider=provider, model=provider.model_for(tier, model_id), tier=tier,
        input_tokens=input_tokens, output_tokens=output_tokens, user_keys={},
        cached_input_tokens=cached_input_tokens, now=now,
    )


def _actual_savings(pool: list[dict], used: CostEstimate, tier: str, input_tokens: int,
                    output_tokens: int, cached_input_tokens: int, now) -> Optional[dict]:
    """
    Savings of the (provider, model) that actually answered, at the actual
    token counts.

    Baseline: the most expensive OTHER eligible (keyed, not excluded) provider,
    each represented by its cheapest model in the pool (what switching to it
    would cost) — `pool` is decision.ranked_entries, one {provider_id, model_id}
    per candidate model — all priced at the same actual token counts and cache
    split. The used provider's other models are never a baseline. None when no
    other provider is eligible. Never negative: the used entry is itself a
    candidate. On a one-model-per-provider pool this is the pre-SC3a figure.
    Every baseline is priced at the same `now` as `used` (SC4a), so a time band
    applies to both sides of the comparison alike.
    """
    key = (used.provider_id, used.model_id)
    ordered: list[CostEstimate] = []   # used + one per other provider, in pool order
    slot: dict[str, int] = {}          # other provider -> its index in `ordered`
    for e in pool:
        pid = e["provider_id"]
        if (pid, e["model_id"]) == key:
            ordered.append(used)
        elif pid != used.provider_id:
            est = _price_at(pid, e["model_id"], tier, input_tokens, output_tokens,
                            cached_input_tokens, now)
            if pid not in slot:
                slot[pid] = len(ordered)
                ordered.append(est)
            elif est.total_cost_usd < ordered[slot[pid]].total_cost_usd:
                ordered[slot[pid]] = est   # the provider's cheapest model represents it
    if not slot:
        return None
    baseline = max(ordered, key=lambda e: e.total_cost_usd)
    savings = compute_savings(used, baseline)
    savings["vs_provider_id"] = baseline.provider_id
    return savings


# ─── Tools ────────────────────────────────────────────────────────────────────

def _stale_price_refusal() -> Optional[str]:
    """
    Return a JSON refusal string if prices are stale and the override is off,
    else None. Routing and cost estimation must not run on a stale table —
    a wrong savings figure is worse than a visible refusal.
    """
    import pricing_table as _pt
    if not _pt.is_stale():
        return None
    if _pt._allow_stale():
        return None
    return json.dumps({
        "error": "price_table_stale",
        "message": (
            f"Provider prices were last verified on {_pt.VERIFIED_AT.isoformat()} "
            f"({_pt.age_days()} days ago), exceeding the {_pt.MAX_AGE_DAYS}-day limit. "
            f"Routing and cost estimation are refused because a savings figure "
            f"computed from stale prices cannot be trusted. Re-verify prices in "
            f"prices.json (update 'verified_at'), or set "
            f"ARBITRAGE_ALLOW_STALE_PRICES=1 to proceed with a warning."
        ),
        "price_table": _pt.price_table_status(),
    }, indent=2)

@mcp.tool(
    name="arbitrage_get_pricing",
    annotations={
        "title": "Get Provider Pricing Comparison",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def arbitrage_get_pricing(params: GetPricingInput) -> str:
    """
    Return a full price comparison table across all 8 providers for a given
    capability tier and token volume, one row per model (a provider can list
    several models in a tier).

    Pass api_keys to see which providers you have access to. Providers without
    a key are shown with a warning but pricing is still displayed for comparison.

    Args:
        params (GetPricingInput):
            - tier (str): Capability tier
            - input_tokens (int): Estimated input tokens (default 1000)
            - output_tokens (int): Estimated output tokens (default 500)
            - api_keys (dict): Your provider API keys (optional — for availability info)

    Returns:
        str: Markdown table sorted cheapest first, plus a cost spread summary.
             Models whose context window can't hold input_tokens + output_tokens
             are listed last, marked "⛔ too small", and never named cheapest.
    """
    now = resolve_now()   # one instant for the whole table (SC4a)
    estimates = estimate_all_providers(PROVIDERS, params.tier, params.input_tokens, params.output_tokens, params.api_keys, params.cached_input_tokens, now=now)

    # Context window (SC4a): a model too small for this request is still listed
    # for comparison, after every model that fits and marked as too small, but
    # no "cheapest" label applies to it: routing excludes it.
    too_small = {}
    windows = {}
    for e in estimates:
        m = PROVIDERS[e.provider_id].model_for(params.tier, e.model_id)
        reason = context_window_reason(m.context_window, params.input_tokens, params.output_tokens)
        if reason:
            too_small[(e.provider_id, e.model_id)] = reason
            windows[(e.provider_id, e.model_id)] = m.context_window
    fits = [e for e in estimates if (e.provider_id, e.model_id) not in too_small]
    estimates = fits + [e for e in estimates if (e.provider_id, e.model_id) in too_small]
    table = format_pricing_table(estimates, too_small)
    configured = [e for e in fits if e.is_configured]
    keyed_too_small = [(e.provider_id, e.model_id) for e in estimates
                       if e.is_configured and (e.provider_id, e.model_id) in too_small]

    lines = []
    pt = price_table_status()
    if pt["stale"]:
        lines.append(
            f"> ⚠️ **Stale prices.** Last verified {pt['verified_at']} "
            f"({pt['age_days']} days ago, limit {pt['max_age_days']}). "
            f"These figures may be inaccurate — routing is refused until prices are re-verified.\n"
        )
    lines += [
        f"## Token pricing — `{params.tier}` tier",
        f"**Volume:** {params.input_tokens:,} input · {params.output_tokens:,} output tokens\n",
        table,
        "",
    ]
    if configured:
        cheapest_cfg = configured[0]
        lines.append(f"**Cheapest (your keys):** {cheapest_cfg.provider_name} (`{cheapest_cfg.model_id}`) — ${cheapest_cfg.total_cost_usd:.6f}")
    elif keyed_too_small:
        lines.append(
            f"**No keyed model fits this request:** {_request_size(params.input_tokens, params.output_tokens)} "
            f"exceeds the context window of every model you have keys for "
            f"(largest: {max(windows[k] for k in keyed_too_small):,}).")
    else:
        lines.append("**No api_keys supplied** — pass your keys to see availability and get routing.")
    if fits:
        cheapest, priciest = fits[0], fits[-1]
        lines.append(f"**Overall cheapest:** {cheapest.provider_name} (`{cheapest.model_id}`) — ${cheapest.total_cost_usd:.6f}")
        lines.append(f"**Most expensive:** {priciest.provider_name} (`{priciest.model_id}`) — ${priciest.total_cost_usd:.6f}")
        if priciest.total_cost_usd > 0 and cheapest.total_cost_usd > 0:
            ratio = priciest.total_cost_usd / cheapest.total_cost_usd
            lines.append(f"**Price spread:** {ratio:.1f}× between cheapest and most expensive")
    else:
        lines.append("**Overall cheapest:** none — no model's context window fits this request.")
    if too_small:
        lines += ["", "**Too small for this request** (routing excludes these):"]
        lines += [f"- {PROVIDERS[pid].name} `{mid}`: {reason}"
                  for (pid, mid), reason in too_small.items()]
    lines += _band_lines(params.tier, estimates, now)

    return "\n".join(lines)


def _request_size(input_tokens: int, output_tokens: int) -> str:
    return f"the request ({input_tokens:,} input + {output_tokens:,} output tokens)"


def _no_eligible_error(excluded: list, tier: str, input_tokens: int,
                       reserve_output_tokens: int, missing_keys_msg: str) -> str:
    """The headline of a "no eligible providers" error (SC4a review). When no
    keyed model was excluded for its context window, the reason is a missing
    key (or a filter on the providers you have keys for): `missing_keys_msg`,
    as before. When the context window is the only reason any keyed model was
    excluded, say so and name the largest window; when filters excluded the
    other keyed providers, say both. `excluded` always carries the details."""
    ctx = [r for r in excluded if r["reason"].startswith(CONTEXT_WINDOW_REASON)]
    if not ctx:
        return missing_keys_msg
    largest = max(PROVIDERS[r["provider_id"]].model_for(tier, mid).context_window or 0
                  for r in ctx for mid in r.get("model_ids", [r["model_id"]]))
    size = _request_size(input_tokens, reserve_output_tokens)
    filtered = [r for r in excluded
                if r not in ctx and r["reason"] != NO_KEY_REASON]
    if not filtered:
        return (f"No eligible providers: {size} exceeds the context window of every "
                f"model you have keys for (largest: {largest:,}).")
    return (f"No eligible providers: {size} exceeds the context window of every keyed "
            f"model your filters left (largest: {largest:,}), and your other keyed "
            f"providers were filtered out (excluded_providers, allowed_regions, "
            f"latency_sensitive or a blocked region). See `excluded` for each reason.")


def _band_lines(tier: str, estimates: list, now) -> list:
    """SC4a: which price band priced each row, for a tier where any model has
    bands. Nothing for a tier without bands, so its output is unchanged."""
    if not any(m.time_bands or m.prompt_tiers
               for p in PROVIDERS.values() for m in p.models_for(tier)):
        return []
    applied = []
    for e in estimates:
        b = e.price_band
        if b.time is not None:
            applied.append(f"- {e.provider_name} `{e.model_id}`: time band `{b.time}`")
        if b.prompt_tier_above is not None:
            applied.append(f"- {e.provider_name} `{e.model_id}`: prompt above "
                           f"{b.prompt_tier_above:,} input tokens")
    head = f"**Price bands** (priced at {now.strftime('%a %Y-%m-%d %H:%M')} UTC):"
    if not applied:
        return ["", head + " none applies to this request; base prices shown."]
    return ["", head, *applied]


@mcp.tool(
    name="arbitrage_estimate_cost",
    annotations={
        "title": "Pre-flight Cost Estimate",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def arbitrage_estimate_cost(params: EstimateCostInput) -> str:
    """
    Pre-flight cost estimate: given your API keys, token counts, and constraints,
    return the recommended provider and full cost breakdown without executing the request.

    Args:
        params (EstimateCostInput):
            - tier (str): Capability tier
            - input_tokens (int): Estimated input tokens
            - output_tokens (int): Estimated output tokens
            - api_keys (dict): Your provider API keys
            - latency_sensitive (bool): Exclude high-latency providers
            - excluded_providers (list[str]): Provider IDs to skip
            - allowed_regions (list[str]): Restrict to these regions

    Returns:
        str: JSON routing decision — winner, ranked alternatives, exclusions, savings.
             Each estimate carries `price_band` ({"time", "prompt_tier_above"}, null =
             base prices) and `priced_at` gives the UTC instant time bands were chosen
             at. A model whose context_window can't hold input_tokens + output_tokens
             is listed in `excluded` ("prompt exceeds context window").
    """
    refusal = _stale_price_refusal()
    if refusal:
        return refusal

    decision = await asyncio.to_thread(
        route,
        providers=PROVIDERS,
        tier=params.tier,
        input_tokens=params.input_tokens,
        output_tokens=params.output_tokens,
        user_keys=params.api_keys,
        latency_sensitive=params.latency_sensitive,
        excluded_providers=params.excluded_providers,
        allowed_regions=params.allowed_regions,
        cached_input_tokens=params.cached_input_tokens,
        now=resolve_now(),
    )

    if not decision.winner:
        return json.dumps({
            "error": _no_eligible_error(
                decision.excluded, params.tier, params.input_tokens, params.output_tokens,
                "No eligible providers found. Check that you supplied api_keys for at least one provider. A hosted (HTTP) server never uses the operator's environment keys."),
            "excluded": decision.excluded,
            "known_providers": PROVIDER_IDS,
        }, indent=2)

    result = decision.to_dict()
    # SC4a: the instant the estimates were priced at (time bands are chosen by it).
    result["priced_at"] = decision.priced_at.isoformat()
    result["price_table"] = price_table_status()
    return json.dumps(result, indent=2)


@mcp.tool(
    name="arbitrage_route_completion",
    annotations={
        "title": "Route and Execute Completion",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": True,
    },
)
async def arbitrage_route_completion(params: RouteCompletionInput) -> str:
    """
    Route a completion request to the cheapest available provider (from your keys)
    and execute it. Returns the response with a full routing audit record.

    API keys are used only for this request and are never stored or logged.

    Args:
        params (RouteCompletionInput):
            - messages (list[dict]): Conversation messages
            - tier (str): Capability tier (default: tier_fast)
            - api_keys (dict): Your provider API keys — required
            - system_prompt (str, optional): System prompt
            - max_tokens (int): Max output tokens (default 2048)
            - latency_sensitive (bool): Exclude high-latency providers
            - excluded_providers (list[str]): Provider IDs to skip
            - allowed_regions (list[str]): Restrict to these regions
            - estimated_output_tokens (int): Used for pre-flight routing

    Returns:
        str: JSON with completion text, routing metadata, actual token usage,
             actual cost (cache-aware), and savings of the provider that answered
             vs. the most expensive other eligible provider (each represented by
             its cheapest model in the tier), priced at the actual token counts
             (`savings.vs_provider_id` names it; null when no other provider is
             eligible). `estimated_savings` is the
             pre-flight figure for the routed winner. `routing.model_id` is
             the prices.json model that answered (`routing.model` is the ID
             the provider reported). `routing.attempts` lists each
             (provider, model) tried with its outcome (success,
             transient_error, model_unavailable, error, mid_stream_error);
             `routing.warnings` appears when a provider reported its prices.json
             model retired or unavailable. `cost.price_band` names the price band
             (time of day / prompt size) of the actual cost, and `cost.priced_at`
             the instant captured at request start that routing, actual cost and
             savings all use. Models whose context_window can't hold the prompt
             plus max_tokens are excluded before routing.
    """
    refusal = _stale_price_refusal()
    if refusal:
        return refusal

    # One instant for the whole request (SC4a): routing estimate, actual cost and
    # savings all use the time band in force when the request started.
    now = resolve_now()
    estimated_input = count_message_tokens(params.messages, params.system_prompt)

    decision = await asyncio.to_thread(
        route,
        providers=PROVIDERS,
        tier=params.tier,
        input_tokens=estimated_input,
        output_tokens=params.estimated_output_tokens,
        user_keys=params.api_keys,
        latency_sensitive=params.latency_sensitive,
        excluded_providers=params.excluded_providers,
        allowed_regions=params.allowed_regions,
        health_aware=params.health_aware,
        cached_input_tokens=params.cached_input_tokens,
        now=now,
        # Context-window check (SC4a): leave room for the max_tokens cap the
        # provider checks, not just the routing estimate of the output.
        reserve_output_tokens=params.max_tokens,
    )

    if not decision.winner:
        return json.dumps({
            "error": _no_eligible_error(
                decision.excluded, params.tier, estimated_input, params.max_tokens,
                "No eligible providers found. Check that api_keys includes at least one valid provider key. A hosted (HTTP) server never uses the operator's environment keys."),
            "excluded": decision.excluded,
            "known_providers": PROVIDER_IDS,
        }, indent=2)

    # Failover loop (S2): walk the ranked (provider, model) entries in order
    # (SC3a: a provider listing several models in the tier has one entry per
    # model, so a retired model falls through to the next-cheapest entry, which
    # may be the same provider's next model). A transient error
    # (429/5xx/timeout/connection error) is a provider-level failure: skip that
    # provider's remaining entries and move to the next provider's, so one
    # provider's outage cannot use up the whole max_failover budget. On a
    # model-unavailable error (the provider retired or never had the prices.json
    # model, ST6) move to the next entry, which may be the same provider's next
    # model: the provider itself is up. On any other non-transient
    # error (bad key/request) stop immediately since it would fail identically
    # everywhere. Every failed attempt is logged as a failure with its transient
    # flag; only transient (provider-side) failures count against S8 health
    # (ST5). Model-unavailable failures are logged transient=False, so they do
    # not count: a caller can trigger one (OpenAI-style APIs return
    # model_not_found for a key without access), and deprioritizing would only
    # hide the configuration problem that routing.warnings reports.
    ranked = decision.ranked_entries or [{"provider_id": decision.winner.provider_id,
                                          "model_id": decision.winner.model_id}]
    # max_failover counts attempts actually made; entries skipped because their
    # provider already failed transiently cost nothing.
    max_attempts = 1 + max(0, params.max_failover)
    down: set[str] = set()      # providers that failed transiently in this request

    completion = None
    used = None                 # CostEstimate of the provider that succeeded
    attempts: list[dict] = []   # per-provider attempt log for the response
    warnings: list[str] = []    # operator-facing notes, e.g. a retired model (ST6)
    stream_ttft_ms = None       # time-to-first-token, set on a successful stream

    for entry in ranked:
        if len(attempts) >= max_attempts:
            break
        pid = entry["provider_id"]
        if pid in down:
            continue
        est = next((e for e in decision.all_estimates
                    if (e.provider_id, e.model_id) == (pid, entry["model_id"])), None)
        if est is None:
            continue
        provider = PROVIDERS[pid]
        model = provider.model_for(params.tier, est.model_id)
        api_key = resolve_api_key(pid, params.api_keys)

        use_stream = params.stream and stream_supported(provider.protocol)
        try:
            if use_stream:
                completion, stream_ttft_ms, started = await _run_streaming(
                    provider, model, api_key, params.messages,
                    params.system_prompt, params.max_tokens,
                )
            else:
                completion = await call_provider(
                    provider=provider,
                    model=model,
                    api_key=api_key,
                    messages=params.messages,
                    system_prompt=params.system_prompt,
                    max_tokens=params.max_tokens,
                )
            used = est
            attempts.append({"provider_id": pid, "model_id": model.model_id,
                             "outcome": "success", "streamed": bool(use_stream)})
            # Actual cost and savings for the provider that answered, at the
            # actual token counts, with the same cache-aware pricing as routing.
            actual = _price_at(pid, model.model_id, params.tier, completion.input_tokens_used,
                               completion.output_tokens_used, params.cached_input_tokens, now)
            actual_savings = _actual_savings(
                ranked, actual, params.tier, completion.input_tokens_used,
                completion.output_tokens_used, params.cached_input_tokens, now)
            # Log the successful decision, attributed to the provider that worked.
            log_decision(
                decision_dict={**decision.to_dict(),
                               "winner": {**decision.to_dict()["winner"],
                                          "provider_id": pid,
                                          "provider_name": provider.name,
                                          "model_id": model.model_id,
                                          "region": provider.region},
                               "savings": actual_savings},
                session=params.session,
                actual_input_tokens=completion.input_tokens_used,
                actual_output_tokens=completion.output_tokens_used,
                actual_latency_ms=completion.latency_ms,
                actual_cost_usd=actual.total_cost_usd,
            )
            break
        except Exception as exc:
            transient = is_transient_error(exc)
            mid_stream = getattr(exc, "_cheaprouter_stream_started", False)
            unavailable = (not transient and not mid_stream
                           and is_model_unavailable_error(exc))
            if mid_stream:
                outcome = "mid_stream_error"
            elif transient:
                outcome = "transient_error"
            elif unavailable:
                outcome = "model_unavailable"
            else:
                outcome = "error"
            attempts.append({
                "provider_id": pid,
                "model_id": model.model_id,
                "outcome": outcome,
                "error_class": str(exc).split(":")[0][:60],
            })
            if unavailable:
                # Provider and model IDs come from prices.json, never from the
                # error body, so nothing the caller sent can appear here.
                warnings.append(f"{pid} model {model.model_id} reported unavailable; "
                                f"update prices.json")
            # Log this provider's failure (feeds S8 health), attributed to it.
            # A failed attempt bills nothing and saves nothing: cost 0, saved 0,
            # so spend and savings totals are not inflated by failover.
            log_decision(
                decision_dict={**decision.to_dict(),
                               "winner": {"provider_id": pid,
                                          "provider_name": provider.name,
                                          "model_id": model.model_id,
                                          "region": provider.region,
                                          "total_cost_usd": 0.0},
                               "savings": {"saved_usd": 0.0}},
                session=params.session,
                actual_cost_usd=0.0,
                error=str(exc),
                transient=transient,
            )
            if mid_stream:
                # Tokens already streamed — failover is unsafe. Terminal.
                break
            if transient:
                down.add(pid)   # provider-level: skip its other models (SC3a)
            elif not unavailable:
                break   # bad key/request → no point trying other entries

    if completion is None:
        routing = decision.to_dict()
        if warnings:
            routing["warnings"] = warnings
        return json.dumps({
            "error": "All attempted providers failed.",
            "attempts": attempts,
            "routing": routing,
        }, indent=2)

    model = PROVIDERS[used.provider_id].model_for(params.tier, used.model_id)

    # SP1d — waist interaction: publish the OBSERVED signal (metadata-only) to the
    # shared price-history spine. The unit rates are the TABLE prices for the model
    # that answered (prices.json), not a rate read from the provider's bill — so it
    # records which model real traffic used at what listed price, NEVER a published
    # price and not an independent measurement. Opt-in via ARBITRAGE_EMIT_OBSERVED to avoid overhead by
    # default. Carries only provider/model/tier/unit-price — no content, no keys.
    if os.getenv("ARBITRAGE_EMIT_OBSERVED", "").strip() in ("1", "true", "TRUE", "yes"):
        try:
            from price_history import record_observed
            record_observed(
                provider=used.provider_id,
                # The table's model ID, so observed_validation can match it
                # against prices.json; the provider may answer with a dated
                # snapshot ID, kept separately (ST5).
                model_id=model.model_id,
                served_model_id=completion.model_id,
                tier=params.tier,
                observed_input_per_1m=model.input_price_per_1m,
                observed_output_per_1m=model.output_price_per_1m,
            )
        except Exception:
            pass  # observed signal is best-effort; never affects the response

    result = {
        "response": completion.text,
        "routing": {
            "provider": used.provider_name,
            "provider_id": used.provider_id,
            "model": completion.model_id,
            "model_id": used.model_id,   # the prices.json model routed to (SC3a)
            "tier": params.tier,
            "region": used.region,
            "failed_over": len(attempts) > 1,
            "attempts": attempts,
            "streamed": bool(params.stream and stream_supported(PROVIDERS[used.provider_id].protocol)),
        },
        "cost": {
            "actual_input_tokens": completion.input_tokens_used,
            "actual_output_tokens": completion.output_tokens_used,
            "actual_cost_usd": actual.total_cost_usd,
            "actual_cached_input_tokens": actual.cached_input_tokens,
            # SC4a: the band that priced the actual cost (null = base prices), at
            # the instant captured when the request started.
            "price_band": actual.price_band.to_dict(),
            "priced_at": now.isoformat(),
            # Savings of the provider that answered vs. the most expensive other
            # eligible provider (its cheapest model), all at the actual token counts.
            "savings": actual_savings,
            "estimated_savings": decision.savings,
        },
        "latency_ms": completion.latency_ms,
        "excluded_providers": decision.excluded,
        "deprioritized_providers": decision.deprioritized or [],
    }

    if warnings:
        result["routing"]["warnings"] = warnings

    if stream_ttft_ms is not None and result["routing"]["streamed"]:
        result["time_to_first_token_ms"] = stream_ttft_ms

    # Price-table provenance on every response. If we got here while stale, the
    # override must be on — surface a loud warning alongside the result.
    result["price_table"] = price_table_status()
    if result["price_table"]["stale"]:
        result["price_table"]["warning"] = (
            "Prices are stale; routing proceeded because ARBITRAGE_ALLOW_STALE_PRICES is set. "
            "The cost and savings figures may be inaccurate."
        )

    # Budget alert (S1.5): if the caller set a budget for this session, surface usage.
    if params.session:
        status = await asyncio.to_thread(budget_status, params.session)
        if status:
            result["budget"] = status
            if status["over_budget"]:
                result["budget"]["alert"] = "You are over your monthly budget."
            elif status["used_pct"] >= 80:
                result["budget"]["alert"] = f"You've used {status['used_pct']}% of your monthly budget."

    return json.dumps(result, indent=2)


def _status_bands(m, now) -> dict:
    """SC4a: a banded model's bands and the time band in force now (null = base
    prices). Status takes no token count, so no prompt tier is chosen here.
    Nothing for a model without bands: its status is unchanged."""
    view = bands_view(m.time_bands, m.prompt_tiers)
    if not view:
        return {}
    if m.time_bands:
        _rates, band = m.rates_for(0, now)
        view["price_band"] = {"time": band.time, "at": now.isoformat()}
    return view


def _tier_view(items: list):
    """A tier's models for a response: the single object when the tier lists one
    model (the pre-SC3a shape), else the list."""
    return items[0] if len(items) == 1 else items


@mcp.tool(
    name="arbitrage_provider_status",
    annotations={
        "title": "Provider Availability Status",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def arbitrage_provider_status(params: ProviderStatusInput) -> str:
    """
    Return configuration and availability status for one or all providers.

    Pass your api_keys to see which providers you have access to. Shows
    region, latency, and pricing per tier for each provider.

    Args:
        params (ProviderStatusInput):
            - provider_id (str, optional): Specific provider ID. If omitted, returns all.
            - api_keys (dict): Your provider API keys (to show availability)

    Returns:
        str: JSON with per-provider status, model IDs, pricing per tier.
    """
    targets = {}
    if params.provider_id:
        if params.provider_id not in PROVIDERS:
            return json.dumps({"error": f"Unknown provider '{params.provider_id}'. Known: {PROVIDER_IDS}"})
        targets = {params.provider_id: PROVIDERS[params.provider_id]}
    else:
        targets = PROVIDERS

    now = resolve_now()
    statuses = {}
    for pid, prov in targets.items():
        key_available = bool(resolve_api_key(pid, params.api_keys))
        statuses[pid] = {
            "name": prov.name,
            "key_provided": key_available,
            "region": prov.region,
            "latency_ms_from_bsas": prov.latency_ms,
            "protocol": prov.protocol,
            # One object per tier, as before; a tier listing several models
            # (SC3a) is a list of those objects, mirroring prices.json.
            "models": {
                tier: _tier_view([{
                    "model_id": m.model_id,
                    "input_price_per_1m_usd": m.input_price_per_1m,
                    "output_price_per_1m_usd": m.output_price_per_1m,
                    "context_window": m.context_window,
                    **_status_bands(m, now),
                } for m in ms])
                for tier, ms in prov.models.items()
            },
        }

    keyed_count = sum(1 for s in statuses.values() if s["key_provided"])
    return json.dumps({
        "providers": statuses,
        "summary": {
            "total": len(statuses),
            "keys_provided": keyed_count,
            "keys_missing": len(statuses) - keyed_count,
        },
        "price_table": price_table_status(),
    }, indent=2)


@mcp.tool(
    name="arbitrage_get_history",
    annotations={
        "title": "Routing History and Spend Summary",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def arbitrage_get_history(params: GetHistoryInput) -> str:
    """
    Return past routing decisions with cost tracking and savings analysis.

    Records carry routing metadata only — provider, tier, region, token counts,
    cost, latency, savings — never API keys and never message content.

    You only ever see your own records. Pass a `session` token to see that
    token's records. Without one you see only the shared "anon" session (every
    call made without a token), never other sessions' records. An all-sessions
    view exists only when the operator sets ARBITRAGE_ALLOW_GLOBAL_READS=1. The
    response's `scope` says which view you got.

    Args:
        params (GetHistoryInput):
            - limit (int): Number of recent records (default 20, max 100)
            - summary_only (bool): If True, return aggregate stats only
            - session (str, optional): Your session token

    Returns:
        str: JSON with routing history or aggregate summary, plus `scope`
             ("session", "anon" or "all_sessions").
    """
    key, scope = caller_scope(params.session)
    if params.summary_only:
        summary = await asyncio.to_thread(history_summary, params.limit, key=key)
        return json.dumps({**summary, "scope": scope}, indent=2)

    records = await asyncio.to_thread(read_history, params.limit, key=key)
    if not records:
        return json.dumps({"message": "No routing history found.", "records": [],
                           "scope": scope})

    return json.dumps(
        {"summary": await asyncio.to_thread(history_summary, params.limit, key=key),
         "records": records,
         "scope": scope},
        indent=2,
    )


@mcp.tool(
    name="arbitrage_spend_report",
    annotations={
        "title": "Spend Report",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def arbitrage_spend_report(params: SpendReportInput) -> str:
    """
    Break down spend by provider, by tier, and by day, with total saved vs. the
    most expensive alternative at each routing decision.

    The report covers only your own spend: pass a `session` token for that
    token's spend. Without one it covers only the shared "anon" session (every
    call made without a token), never other sessions'. An all-sessions report
    exists only when the operator sets ARBITRAGE_ALLOW_GLOBAL_READS=1; the
    response's `scope` says which you got. Requires the persistent store
    (Upstash) to be useful across redeploys; with local JSONL it reflects only
    the current container's history.

    Args:
        params (SpendReportInput):
            - session (str, optional): Your session token
            - limit (int): Max records to aggregate (default 500)
            - since (str, optional): ISO date; exclude older records

    Returns:
        str: JSON with spend_by_provider, spend_by_tier, spend_by_day, and totals.
    """
    key, scope = caller_scope(params.session)
    report = await asyncio.to_thread(spend_report, None, params.limit, params.since, key=key)
    return json.dumps({**report, "scope": scope}, indent=2)


@mcp.tool(
    name="arbitrage_set_budget",
    annotations={
        "title": "Set Monthly Budget",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": False,
    },
)
async def arbitrage_set_budget(params: SetBudgetInput) -> str:
    """
    Set a monthly USD spend budget for your session. Once set, every
    arbitrage_route_completion call made with the same session token returns a
    budget status, with an alert when you cross 80% or go over. The budget is an
    alert only: requests over budget still run.

    Args:
        params (SetBudgetInput):
            - session (str): Your session token (required — the budget is scoped to it)
            - monthly_usd (float): Monthly budget in USD

    Returns:
        str: JSON confirming the stored budget, plus current status.
    """
    stored = await asyncio.to_thread(set_budget, params.session, params.monthly_usd)
    status = await asyncio.to_thread(budget_status, params.session)
    return json.dumps({"budget_set": stored, "current_status": status}, indent=2)


@mcp.tool(
    name="arbitrage_provider_health",
    annotations={
        "title": "Provider Health",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def arbitrage_provider_health(params: ProviderHealthInput) -> str:
    """
    Report recent health per provider, derived from routing history.

    For each provider seen in the recent window, returns its success rate, the
    number of records scored, how many distinct sessions they came from, and
    whether it is currently healthy. A provider is marked unhealthy only once it
    has enough recent samples and its success rate has dropped to or below the
    threshold — at which point routing automatically deprioritizes it (moves it
    behind healthy providers, without excluding it).

    Only provider-side failures count (429, 5xx, timeouts, connection errors).
    Caller errors such as a bad key (401/403) or a bad request (400/404) are
    ignored, each session contributes at most `max_per_session` records per
    provider, and a provider is marked unhealthy only when failures come from at
    least `min_failing_sessions` distinct sessions (2 over HTTP; 1 on a local
    stdio server, which has one user; HEALTH_MIN_SESSIONS overrides both), so no
    single caller of a hosted server can make a provider look unhealthy for
    others. A provider reporting its model retired is not counted either.

    Providers absent from the report have no recent history and are treated as
    healthy by the router.

    Args:
        params (ProviderHealthInput):
            - window (int, optional): How many recent records to score (default 50)

    Returns:
        str: JSON mapping provider_id -> {score, samples, healthy, sessions,
             failing_sessions}, plus the thresholds in effect.
    """
    from health import (HEALTH_MAX_PER_SESSION, HEALTH_MIN_SAMPLES, HEALTH_SCAN_FACTOR,
                        HEALTH_THRESHOLD, HEALTH_WINDOW, min_sessions)
    snap = await asyncio.to_thread(provider_health, limit=params.window)
    unhealthy = [pid for pid, h in snap.items() if not h["healthy"]]
    return json.dumps({
        "providers": snap,
        "unhealthy": unhealthy,
        "thresholds": {
            "window": params.window or HEALTH_WINDOW,
            "min_samples": HEALTH_MIN_SAMPLES,
            "unhealthy_at_success_rate_below_or_equal": HEALTH_THRESHOLD,
            "max_per_session": HEALTH_MAX_PER_SESSION,
            # Effective value: HEALTH_MIN_SESSIONS if set, else 1 over local
            # stdio, else 2 (ST6).
            "min_failing_sessions": min_sessions(),
            "scan_factor": HEALTH_SCAN_FACTOR,
        },
        "counts": "Successes and provider-side transient failures (429, 5xx, timeouts, "
                  "connection errors). Caller errors (bad key, bad request), "
                  "model-unavailable errors and unclassified pre-ST5 failures are "
                  "ignored.",
        "note": "Unhealthy providers are deprioritized in routing, never excluded.",
    }, indent=2)


@mcp.tool(
    name="arbitrage_count_tokens",
    annotations={
        "title": "Count Input Tokens",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def arbitrage_count_tokens(params: CountTokensInput) -> str:
    """
    Count the input tokens for a set of messages (plus optional system prompt),
    using the same tokenizer cheaprouter uses for pre-flight cost routing.

    Useful for previewing how large a request is before sending it, or feeding
    the count into arbitrage_estimate_cost for an exact price comparison.

    Args:
        params (CountTokensInput):
            - messages (list[dict]): Conversation messages
            - system_prompt (str, optional): System prompt to include

    Returns:
        str: JSON with the total input token count and the counting method in use.
    """
    from tokens import _get_encoder
    total = count_message_tokens(params.messages, params.system_prompt)
    method = "tiktoken:o200k_base" if _get_encoder() is not None else "heuristic"
    return json.dumps({"input_tokens": total, "method": method}, indent=2)


@mcp.tool(
    name="arbitrage_check_price_drift",
    annotations={
        "title": "Check Price Drift",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": True,
    },
)
async def arbitrage_check_price_drift(params: CheckPriceDriftInput) -> str:
    """
    Compare fetchable provider prices against the current price table and report
    drift. This is the S4b refresh path: it fetches prices for providers that
    declare a programmatic source, flags any that differ, and lists the providers
    that still need manual human verification.

    It never writes prices.json and never advances verified_at — it proposes
    changes for review. To clear the staleness guard, a human verifies the
    proposed prices against each provider's pricing page, edits prices.json, and
    sets verified_at to today. No price is ever invented or silently accepted.

    Args:
        params (CheckPriceDriftInput):
            - propose (bool): also return a candidate updated table applying the
              detected drifts (for review only)

    Returns:
        str: JSON drift report — per-provider status (match/drift/fetch_failed/
             manual), summary counts, and optionally a candidate table.
    """
    from refresh import check_drift, propose_updated_table
    report = check_drift()
    out = {"report": report}
    if params.propose and report["any_drift"]:
        out["candidate_table"] = propose_updated_table(report)
        out["candidate_note"] = (
            "This candidate is for review only. It has NOT been written to disk and "
            "verified_at was NOT advanced. Verify each changed price against the "
            "provider's pricing page, then edit prices.json and set verified_at."
        )
    return json.dumps(out, indent=2)


# ─── Entry point ──────────────────────────────────────────────────────────────

def main(argv: Optional[list[str]] = None) -> None:
    argv = sys.argv if argv is None else argv
    if "--stdio" in argv:
        # Local single-user transport: provider env keys may fill in for
        # missing api_keys. Never enabled for HTTP unless ARBITRAGE_ALLOW_ENV_KEYS=1.
        import providers as _providers
        _providers.allow_env_keys_for_local_transport()
        mcp.run(transport="stdio")
    else:
        mcp.run(transport="streamable-http")


if __name__ == "__main__":
    main()
