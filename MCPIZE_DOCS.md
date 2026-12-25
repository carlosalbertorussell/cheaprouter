# cheaprouter — Documentation

## Overview

cheaprouter is a BYOK (Bring Your Own Keys) MCP server that routes LLM completion
requests to the cheapest available provider in real time. You supply your own API
keys for whichever providers you have accounts with — cheaprouter compares prices,
checks availability, applies your constraints, and sends the request to the winner.

Your keys are used only for the duration of the request. They are never stored,
logged, or retained by the server in any form. The hosted server never falls back
to keys of its own: a provider you don't pass a key for is not eligible.

---

## Connecting

Once installed via MCPize, connect using your MCP client's remote server URL field.

**Claude Desktop** — add to `claude_desktop_config.json`:
```json
{
  "mcpServers": {
    "cheaprouter": {
      "type": "http",
      "url": "https://cheaprouter.mcpize.run/mcp"
    }
  }
}
```

**Claude.ai** — go to Settings → Connectors → Add custom connector and paste the endpoint URL `https://cheaprouter.mcpize.run/mcp`.

---

## Providers

cheaprouter supports eight providers across three regions:

| Provider | Region | API key field |
|----------|--------|---------------|
| Anthropic | US | `anthropic` |
| OpenAI | US | `openai` |
| Google Gemini | US | `gemini` |
| Groq | US | `groq` |
| Mistral AI | EU | `mistral` |
| DeepSeek | CN | `deepseek` |
| Alibaba Qwen | CN | `qwen` |
| xAI Grok | US | `grok` |

You only need keys for the providers you want to use. Any provider without a key
is automatically excluded from routing.

---

## Capability Tiers

Rather than specifying model names directly, cheaprouter uses three tiers. Each
tier groups comparable models from each provider; it is a price bucket, not a claim
that the models are equivalent in quality. A provider can list several models in a
tier, and each is then priced and ranked on its own. The shipped table does this
for Gemini in every tier, and for Anthropic and OpenAI in `tier_powerful`. The router
picks the cheapest model in the tier you ask for, so choose the tier your task needs
and use `excluded_providers` for providers you don't want.

| Tier | Best for | Example models |
|------|----------|----------------|
| `tier_fast` | Simple tasks, high volume, cost-sensitive | Haiku 5.5, GPT-6 Luna, Gemini 3.1 Flash-Lite, Gemini 3.5 Flash-Lite, GPT-OSS 20B (Groq), Qwen Flash, Qwen 3.7 Flash, DeepSeek Flash, Grok 4.3 |
| `tier_balanced` | Most everyday tasks | Sonnet 5.5, GPT-6.1 Terra, Gemini 3.1 Flash-Lite, Gemini 4 Hydrogen, GPT-OSS 120B (Groq), Mistral Large 4, Qwen Plus, DeepSeek Flash, Grok 4.3 |
| `tier_powerful` | Complex reasoning, long context | Opus 5.5, Fable 5.2, GPT-6.1 Sol, GPT-6.2 Sol, GPT-6.2 Astra, Gemini 3.1 Pro (preview), Gemini 4 Neon, GPT-OSS 120B (Groq), Mistral Large 4, DeepSeek V4 Pro, Qwen Max, Grok 4.7 |

The fast tier also includes Mistral Small. Exact model IDs and prices are in
`prices.json` and returned by `arbitrage_provider_status`.

---

## Tools

### `arbitrage_get_pricing`

Returns a full price comparison table across all providers for a given tier and
token volume. Pass your `api_keys` to see which providers you have access to —
pricing is shown for all providers regardless, so you can evaluate providers you
don't yet have keys for.

**Parameters:**

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `tier` | string | ✅ | — | `tier_fast`, `tier_balanced`, or `tier_powerful` |
| `input_tokens` | integer | — | 1000 | Estimated input token count |
| `output_tokens` | integer | — | 500 | Estimated output token count |
| `cached_input_tokens` | integer | — | 0 | Of the input tokens, how many are expected cache hits |
| `api_keys` | object | — | `{}` | Your provider API keys |

**Example:**
```json
{
  "tier": "tier_balanced",
  "input_tokens": 5000,
  "output_tokens": 1000,
  "api_keys": {
    "anthropic": "sk-ant-...",
    "groq": "gsk_...",
    "deepseek": "sk-..."
  }
}
```

**Returns:** Markdown table sorted cheapest first, with input cost, output cost,
total cost, estimated latency, and availability per provider.

---

### `arbitrage_estimate_cost`

Pre-flight routing decision: given your keys and constraints, returns the
recommended provider and full cost breakdown without executing the request.
Use this to preview routing decisions before committing.

**Parameters:**

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `tier` | string | ✅ | — | Capability tier |
| `input_tokens` | integer | ✅ | — | Estimated input tokens |
| `output_tokens` | integer | ✅ | — | Estimated output tokens |
| `cached_input_tokens` | integer | — | 0 | Of the input tokens, how many are expected cache hits |
| `api_keys` | object | — | `{}` | Your provider API keys. With none, no provider is eligible and the tool returns an error listing the exclusions |
| `latency_sensitive` | boolean | — | `false` | Exclude providers above 300ms latency |
| `excluded_providers` | array | — | `[]` | Provider IDs to skip, e.g. `["openai"]` |
| `allowed_regions` | array | — | `null` | Restrict to regions, e.g. `["us", "eu"]` |

**Example:**
```json
{
  "tier": "tier_fast",
  "input_tokens": 2000,
  "output_tokens": 500,
  "api_keys": { "groq": "gsk_...", "deepseek": "sk-..." },
  "latency_sensitive": true
}
```

**Returns:** JSON routing decision with winner, ranked alternatives (one estimate
per provider model), excluded providers with reasons (one row per provider; `model_ids` lists the
tier's models when it has several), and savings vs. the most expensive other
eligible provider, each represented by its cheapest model in the tier, at the
estimated token counts (`null` when no other provider is eligible). `ranked_pool` lists the
eligible provider IDs once each in routing order; `ranked_entries` is the failover
sequence, one `{provider_id, model_id}` per candidate model.

---

### `arbitrage_route_completion`

Routes and executes a completion on the cheapest eligible provider. This is the
core tool — it selects the winner and makes the actual API call on your behalf.

**Parameters:**

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `messages` | array | ✅ | — | `[{"role": "user", "content": "..."}]` |
| `api_keys` | object | ✅ | — | Your provider API keys |
| `tier` | string | — | `tier_fast` | Capability tier |
| `system_prompt` | string | — | `null` | Optional system prompt |
| `max_tokens` | integer | — | 2048 | Maximum output tokens |
| `latency_sensitive` | boolean | — | `false` | Exclude high-latency providers |
| `excluded_providers` | array | — | `[]` | Provider IDs to skip |
| `allowed_regions` | array | — | `null` | Restrict to these regions |
| `estimated_output_tokens` | integer | — | 500 | Used for pre-flight cost routing |
| `health_aware` | boolean | — | `true` | Deprioritize providers with recent provider-side failures (never excludes) |
| `max_failover` | integer | — | 2 | On a transient error (429/5xx/timeout) or a retired/unavailable model, how many further attempts to make in ranked order. A transient error moves to the next provider; a retired model can fall back to the same provider's next model. 0 disables. |
| `cached_input_tokens` | integer | — | 0 | Of the input tokens, how many are expected cache hits. Priced at each model's cache-read rate where `prices.json` has one (Anthropic, Gemini, Groq, Mistral, DeepSeek, Grok, qwen-max), which can change the cheapest choice. |
| `stream` | boolean | — | `false` | Consume the provider's streaming endpoint. Lowers time-to-first-token (reported as `time_to_first_token_ms`); the full text still returns as one result. Failover applies only before the first token. Anthropic and OpenAI-compatible providers only; Gemini falls back to a normal call. |
| `session` | string | — | `null` | Opaque token to attribute spend to (see Sessions below). Required for budget alerts |

**Example:**
```json
{
  "messages": [
    { "role": "user", "content": "Summarise this report in three bullet points." }
  ],
  "tier": "tier_balanced",
  "api_keys": {
    "anthropic": "sk-ant-...",
    "openai": "sk-...",
    "groq": "gsk_...",
    "deepseek": "sk-..."
  },
  "system_prompt": "You are a concise summariser.",
  "latency_sensitive": false,
  "estimated_output_tokens": 200
}
```

**Returns:** JSON with the completion text, routing metadata (which provider was
selected, model, region), actual token usage, and:

- `cost.actual_cost_usd` — the provider's reported tokens at its `prices.json` rates,
  with the cache-read rate applied to `cached_input_tokens` (capped at the actual
  input tokens).
- `cost.savings` — the provider that actually answered (after any failover) vs. the
  **baseline**: the most expensive other eligible provider, each represented by
  its cheapest model in the tier (what switching to it would cost), every
  provider priced at the actual token counts. The answering provider's own
  pricier models are never the baseline. `vs_provider_id` and `vs_model_id` name
  the baseline. `null` when no other provider was eligible; 0 when the answering
  provider was the most expensive.
- `cost.estimated_savings` — the pre-flight figure for the routed winner.

These are list-price figures from `prices.json`, not your provider invoice.

**Failover:** if the first-choice provider returns a transient error (rate limit,
server error, or timeout), cheaprouter automatically retries the next provider in
ranked order, up to `max_failover` times. A transient error is a provider-level
failure, so that provider's other models in the tier are skipped and the next
provider is tried.
The same happens when a provider says
the *model* is retired or unavailable (a 404 from the completion endpoint, or a
400 carrying `model_not_found`, `model_decommissioned`, `not_found_error`,
`NOT_FOUND` or a "does not exist" / "deprecated" message), except that the next
candidate model is tried even if it is the same provider's: a provider listing
several models in the tier has one entry per model, and the next one serves a
different model, so it is worth trying. Other non-transient errors (bad key,
malformed request, 422) stop immediately, since they'd fail the same way
everywhere. The response includes `failed_over` (bool) and an `attempts` list
showing each provider tried, its model ID and its outcome (`success`,
`transient_error`, `model_unavailable`, `error`, `mid_stream_error`). When any
attempt was `model_unavailable`, `routing.warnings` says so, e.g. "groq model
openai/gpt-oss-20b reported unavailable; update prices.json". A retired model is
a server-configuration problem, so it does not count against provider health. Every transient failure (rate limit, server error, timeout,
connection error) also feeds provider health tracking, so a provider having a bad
spell gets deprioritized on subsequent calls; errors caused by the caller (bad
key, bad request) never count against a provider. A failed
attempt is recorded in history with cost 0 and savings 0.

---

### `arbitrage_provider_status`

Returns configuration and pricing details for one or all providers. Use this
to check which of your keys are recognised and what models are available per tier.

**Parameters:**

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `api_keys` | object | — | `{}` | Your provider API keys |
| `provider_id` | string | — | `null` | Specific provider: `anthropic`, `openai`, `gemini`, `groq`, `mistral`, `deepseek`, `qwen`, `grok`. If omitted, returns all. |

**Example:**
```json
{
  "api_keys": { "deepseek": "sk-..." },
  "provider_id": "deepseek"
}
```

**Returns:** JSON with name, key availability, region, latency estimate, and
model IDs with pricing per tier.

---

### `arbitrage_get_history`

Returns aggregated routing history — which providers were selected, actual token
usage, cost, latency, and cumulative savings. History is server-side; it records
routing metadata only, never request content or API keys. You see only your own
records: with `session`, that token's records; without it, only the shared `anon`
session's records (every call made without a token), never other sessions'. An
all-sessions view exists only when the operator sets
`ARBITRAGE_ALLOW_GLOBAL_READS=1`. The response's `scope` field (`session`,
`anon` or `all_sessions`) says which view you got.

**Parameters:**

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `limit` | integer | — | 20 | Number of recent records (max 100) |
| `summary_only` | boolean | — | `false` | Return aggregate stats only |
| `session` | string | — | `null` | Your session token; you see only its records. Omit to see only the shared `anon` session's records, never other sessions' |

**Example:**
```json
{ "summary_only": true, "session": "my-app-prod" }
```

**Returns:** JSON with total records, successful/failed counts, total cost,
total savings, and per-provider usage counts. With `summary_only: false`,
includes individual routing records.

---

### `arbitrage_spend_report`

Breaks your spend down by provider, by tier, and by day, with total saved versus
the most expensive alternative at each routing decision. This is the analytics
view for tracking cost over time.

**Parameters:**

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `session` | string | — | `null` | Your session token; the report covers only its spend. Omit to report only the shared `anon` session's spend, never other sessions'. |
| `limit` | integer | — | 500 | Max records to aggregate |
| `since` | string | — | `null` | ISO date (e.g. `2026-09-01`); exclude older records |

**Example:**
```json
{ "session": "my-app-prod", "since": "2026-09-01" }
```

**Returns:** JSON with `spend_by_provider`, `spend_by_tier`, `spend_by_day`, and
totals for cost and savings.

> **Note:** durable spend across redeploys requires the Upstash backend
> (`UPSTASH_REDIS_REST_URL` + `UPSTASH_REDIS_REST_TOKEN`). With the local JSONL fallback the report
> reflects only the current container's history.

---

### `arbitrage_set_budget`

Sets a monthly USD spend budget for your session. Once set, every
`arbitrage_route_completion` call made with the same `session` token returns a
budget status, with an alert when you cross 80% or go over. A budget is an alert,
not a limit: requests over budget still run.

**Parameters:**

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `session` | string | ✅ | — | Your session token — the budget is scoped to it |
| `monthly_usd` | number | ✅ | — | Monthly budget in USD |

**Example:**
```json
{ "session": "my-app-prod", "monthly_usd": 50.0 }
```

**Returns:** JSON confirming the stored budget and current month-to-date status.

---

### `arbitrage_provider_health`

Reports recent health per provider, derived from routing history. For each
provider seen recently, returns its success rate, how many records that's based
on, and whether it's currently healthy.

A provider is marked unhealthy only once it has enough recent samples (default 3)
and its success rate has dropped to or below the threshold (default 0.5). At that
point routing automatically **deprioritizes** it — moves it behind *all* healthy
providers, whatever their price — but never excludes it, so a brief outage can't
leave you with no provider.

Health is scored on the server's global routing history, shared across every user
of the server, so it is built to resist one caller steering it:

- Only provider-side failures count: 429, 5xx, timeouts and connection errors.
  Caller errors (401/403 bad key, 400/404 bad request) are ignored entirely.
- Each session contributes at most 5 records per provider to the score
  (`HEALTH_MAX_PER_SESSION`); callers without a token share the `anon` session.
- A provider is marked unhealthy only when its failures come from at least 2
  distinct sessions over HTTP (`HEALTH_MIN_SESSIONS`). A local stdio server has
  one user, so there the default is 1; an explicit `HEALTH_MIN_SESSIONS` always
  wins. `arbitrage_provider_health` shows the effective value as
  `thresholds.min_failing_sessions`.
- A provider reporting its model retired or unavailable is not counted: that is a
  configuration problem the router already fails over and warns about, and a
  caller can trigger it with a key that lacks model access.
- Failure records written before this change carry no transient flag and are
  not counted; successes from before it still are.

Session tokens are chosen by callers, so someone rotating tokens can still look
like several callers: the cap limits one caller, it is not Sybil-proof.

**Parameters:**

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `window` | integer | — | 50 | How many recent records to score over |

**Example:**
```json
{ "window": 100 }
```

**Returns:** JSON mapping `provider_id` to `{score, samples, healthy, sessions,
failing_sessions}`, the list of currently unhealthy providers, and the thresholds
in effect (`window`, `min_samples`, the success-rate threshold,
`max_per_session`, `min_failing_sessions`, `scan_factor`). `window` counts scored
records; up to `scan_factor` times as many raw records are read so ignored ones
can't crowd real evidence out.

---

### `arbitrage_count_tokens`

Count the input tokens for a set of messages (plus optional system prompt), using
the same tokenizer cheaprouter uses for pre-flight cost routing: one tiktoken
`o200k_base` encoder for every provider, so counts are close to, not identical
with, each provider's own tokenizer. Handy for
previewing request size, or feeding an exact count into `arbitrage_estimate_cost`.

**Parameters:**

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `messages` | array | ✅ | — | Conversation messages |
| `system_prompt` | string | — | `null` | System prompt to include in the count |

**Example:**
```json
{ "messages": [{ "role": "user", "content": "Summarise this in one line." }] }
```

**Returns:** JSON with `input_tokens` and the `method` used (`tiktoken:o200k_base`
or `heuristic`).

---

### `arbitrage_check_price_drift`

Compare fetchable provider prices against the current price table and report
drift. This is the refresh path for clearing the staleness guard: it fetches
prices for the 5 providers wired to the OpenRouter feed (Anthropic, OpenAI, Gemini,
Mistral, Grok), flags any that differ, and lists the providers still needing
manual verification (Groq, Qwen, DeepSeek). Groq and DeepSeek serve open-weights models
that OpenRouter lists at other hosts' prices, so the feed can't check them.

It **never writes `prices.json` and never advances `verified_at`** — it proposes
changes for review. To actually clear the guard, a human verifies the proposed
prices against each provider's pricing page, edits `prices.json`, and sets
`verified_at` to today. No price is ever invented or silently accepted.

**Parameters:**

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `propose` | boolean | — | `false` | Also return a candidate updated table applying detected drifts (review only) |

**Returns:** JSON drift report — per-provider status (`match` / `drift` /
`fetch_failed` / `manual`), summary counts, and optionally a candidate table.

---

## Sessions & spend tracking

cheaprouter never holds your identity. To track your own spend, pass a `session`
token — any opaque string you choose — on `arbitrage_route_completion`,
`arbitrage_get_history`, `arbitrage_spend_report`, and `arbitrage_set_budget`.
Reuse the same token across requests to accumulate spend under it. The server
stores only a one-way hash of the token, never the raw value.

A session token groups records; it is not access control. `arbitrage_get_history`
and `arbitrage_spend_report` return only the caller's own records: a token reads
that token's records, and a call **without** `session` reads only the shared
`anon` session — every call made without a token, so those callers can see each
other's anon records. An all-sessions view exists only when the operator sets
`ARBITRAGE_ALLOW_GLOBAL_READS=1`. Records never contain content or keys. Anyone
who knows your token string can read its records, so pick one that is hard to
guess.

---

## Routing Logic

Providers are selected using the following priority order:

1. **Price** — always the primary signal; providers sorted cheapest-first for the given tier and token volume. Exact cost ties break on latency (lower first), then `provider_id`, then `model_id`, so the order of `prices.json` never decides. A provider listing several models in a tier is ranked once per model
2. **Key availability** — providers without a supplied API key are excluded
3. **Latency** — when `latency_sensitive: true`, providers with latency above 300ms are excluded (primarily affects DeepSeek and Qwen from outside Asia)
4. **Region** — `allowed_regions` restricts the eligible pool to specific regions; useful for data residency requirements
5. **Health** — when `health_aware: true` (default), providers whose recent success rate is at or below half are deprioritized: moved behind *all* healthy providers, whatever their price. They are never excluded, so a blip can't strand you and an all-unhealthy pool still returns the cheapest option. Health is scored on global history shared across users, counting only provider-side failures (never a caller's bad key or bad request), capping each session's contribution and needing failures from at least two sessions (one on a local stdio server). `route_completion` reports any `deprioritized_providers` in its response.
6. **Failover** — if the chosen provider returns a transient error, routing moves to the next provider in ranked order (skipping that provider's other models); if it reports the model retired or unavailable, routing moves to the next (provider, model) entry, which may be the same provider's next model (up to `max_failover` further attempts). This uses the same ordering health produces, so failover prefers healthy providers first.

**Prompt caching:** pass `cached_input_tokens` to price cache-hit input at each model's cache-read rate. `prices.json` models cache-read rates for Anthropic, OpenAI, Gemini, Groq, Mistral, DeepSeek, Grok and qwen-max, so on cache-heavy requests the cheapest provider can differ from the headline input-price ranking. Only the cache-read rate is modelled, not cache-write surcharges. qwen-flash, qwen3.7-flash and qwen-plus bill cached tokens at the full input rate, so they're never wrongly favoured.

**Price bands (SC4a schema, SC4b data).** A model may add
`time_bands` *or* `prompt_tiers` (not both) beside its base prices, which apply
outside every band. Band prices are absolute USD per 1M tokens, not multipliers.
The shipped table (owner-verified 2026-12-25) has DeepSeek's peak bands (2x,
01:00–04:00 and 06:00–10:00 UTC, Mon–Fri, Chinese public holidays included) and
long-prompt tiers on claude-haiku-5-5 (above 100K), the OpenAI rows (above 272K),
gemini-3.1-pro-preview (above 200K), grok-4.3 and grok-4.7 (from 200K, encoded as
above 199,999), qwen-flash and qwen-plus (above 256K) and qwen3.7-flash (above 32K
and 256K); `MCPIZE_LISTING.md` lists each.

```json
"time_bands": [{"name": "peak", "days": ["mon", "tue", "wed", "thu", "fri"],
                "start_utc": "01:00", "end_utc": "04:00",
                "input_price_per_1m": 0.30, "output_price_per_1m": 1.20,
                "cached_input_price_per_1m": 0.006}],
"prompt_tiers": [{"above_input_tokens": 200000, "input_price_per_1m": 4.0,
                  "output_price_per_1m": 18.0, "cached_input_price_per_1m": 0.40}]
```

`days` are UTC weekdays (`"mon"`..`"sun"` or 0-6, Monday = 0); a window is
`[start_utc, end_utc)` in UTC, never crosses midnight (write two bands; `"24:00"` is
a valid end) and may not overlap another. The highest prompt tier whose threshold
the prompt's input tokens (cached included) *exceed* (strictly greater) prices the
whole request. A time band or prompt tier without its own `cached_input_price_per_1m`
bills cached tokens at that band's input rate, not the base cache rate. Responses report the band used as `price_band` (`{"time",
"prompt_tier_above"}`, null = base prices); routing, actual cost and savings use the
same instant, captured when the request starts. Bands are not drift-checked (the
OpenRouter feed has none). A model whose `context_window` can't hold the prompt plus
the output it must leave room for (`max_tokens` when routing a completion) is
excluded from routing; `arbitrage_get_pricing` lists it last as "⛔ too small" and never
calls it cheapest, and when that leaves no model you have keys for, the "no eligible
providers" error names the context window.

---

## Pricing Notes

Token prices live in `prices.json` with provenance: a `verified_at` date and a
`max_age_days` limit. cheaprouter guards against routing on stale prices:

- **Fresh table:** routing and cost estimation work normally. Every response
  carries a `price_table` block (`verified_at`, `age_days`, `stale`).
- **Stale table** (older than `max_age_days`): `arbitrage_route_completion` and
  `arbitrage_estimate_cost` **refuse** with a `price_table_stale` error, because a
  savings figure computed from stale prices can't be trusted.
  `arbitrage_get_pricing` and `arbitrage_provider_status` still return data behind
  a prominent warning — inspecting a stale table is fine; routing on one blindly
  is not.
- **Override:** set `ARBITRAGE_ALLOW_STALE_PRICES=1` to downgrade the refusal to a
  warning field and proceed anyway.

To refresh prices: verify current rates against the provider pages below, update
the numbers in `prices.json`, and set `verified_at` to today's date.

- Anthropic: platform.claude.com/docs/en/about-claude/pricing
- OpenAI: developers.openai.com/api/docs/pricing
- Google Gemini: aistudio.google.com/docs/pricing
- Groq: console.groq.com/docs/models
- Mistral: docs.mistral.ai/inference/pricing
- DeepSeek: api-docs.deepseek.com/quick_start/pricing
- Alibaba Qwen: alibabacloud.com/help/en/model-studio/model-pricing
- xAI Grok: docs.grok.com/developers/pricing

These are the `pricing_urls` in `prices.json`. All eight providers were
owner-verified on 2026-12-25 (SC1g), the table's `verified_at`; no base price
changed. The table expires on 2027-02-08.

---

## Privacy & Security

- API keys are passed per-request and used only for that request
- Keys are never stored, logged, or included in routing history
- Request content is never stored or logged
- History records contain only: timestamp, hashed session, provider, tier, token counts, cost, savings, latency, success/error class, and whether a failure was transient
- The hosted server never uses keys of its own: provider key environment variables are ignored over HTTP
- History and spend reports show only the caller's own records (a call without `session` sees only the shared `anon` session); an all-sessions view needs the operator opt-in `ARBITRAGE_ALLOW_GLOBAL_READS=1`
- Health is computed internally from all sessions' history, counting only provider-side failures, with each session's contribution capped

---

## FAQ

**Do I need keys for all eight providers?**
No. cheaprouter works with any subset. Providers without a key are automatically
excluded from routing. Start with one or two and add more as you get accounts.

**Which providers give the best savings?**
It depends on the tier and your keys. With every key supplied, no constraints and
no cache, at 1,000 input / 500 output tokens and off-peak the shipped table routes
`tier_fast` to Qwen qwen3.7-flash, `tier_balanced` to DeepSeek deepseek-flash, and
`tier_powerful` to Groq openai/gpt-oss-120b. During DeepSeek's peak hours (01:00–04:00
and 06:00–10:00 UTC, Mon–Fri) DeepSeek costs 2x and `tier_balanced` goes to Groq
openai/gpt-oss-120b. A 300,000-token prompt goes to DeepSeek off-peak (deepseek-flash,
or deepseek-v4-pro for `tier_powerful`); at peak, to OpenAI gpt-6-luna (fast), Google
Gemini gemini-3.1-flash-lite (balanced) and Mistral mistral-large-latest (powerful). Exact cost ties break on latency (lower first), then
`provider_id`, never on the order of `prices.json`. With `latency_sensitive: true`
DeepSeek and Qwen drop out: `tier_fast` goes to Anthropic claude-haiku-5-5 and
`tier_balanced` and `tier_powerful` to Groq openai/gpt-oss-120b. Cache-heavy requests can
favour DeepSeek or Anthropic. OpenAI gpt-6-luna ties Anthropic claude-haiku-5-5
exactly on every `tier_fast` request of up to 100,000 input tokens (both 0.10/0.50, cache 0.01; above that Haiku's long-prompt tier applies), which matters on
cache-heavy requests where the pair can come first; the tie-break picks Anthropic. The newer models added in SC3b (Claude Fable 5.2, GPT-6.2 Sol and Astra, Gemini 3.5 Flash-Lite, Gemini 4 Hydrogen and Neon) never take a tier with every key. gpt-6.2-sol ties gpt-6.1-sol exactly and ranks second on `model_id`. For a caller holding only a Gemini key, gemini-4-neon beats gemini-3.1-pro-preview on very cache-heavy `tier_powerful` requests (more than about 95% of the input cached, more still as output grows), because its cache-read rate is lower; the same holds wherever Gemini already wins that tier. The new models do not change the savings baseline at ordinary cache splits: it is the most expensive other provider at its cheapest model, so Fable 5.2 and GPT-6.2 Astra never set it, and a caller with one provider's key still gets `savings: null`. Run `arbitrage_estimate_cost` for your own volumes.

**What does `latency_sensitive` actually do?**
It excludes providers whose estimated round-trip latency exceeds 300ms. From
most of Europe and the Americas, this primarily excludes DeepSeek and Qwen
(hosted in China, ~390ms RTT). If response speed matters more than cost, set
this to `true`.

**Can I force a specific region?**
Yes — pass `allowed_regions: ["eu"]` to restrict routing to Mistral only, or
`["us"]` for Anthropic, OpenAI, Gemini, and Groq.

**Can I exclude a specific provider?**
Yes — pass `excluded_providers: ["openai"]` or any combination of provider IDs.

**Are there rate limits on cheaprouter itself?**
No. cheaprouter makes direct API calls to your chosen providers using your keys.
Any rate limits are those imposed by the providers on your account.

---

# CheapRouter Pricing — the second server

cheaprouter ships a **second, separate MCP server** — *CheapRouter Pricing*
(`pricing_server.py`, deployed via `mcpize.pricing.yaml`). Where the router
*consumes* prices to route, this server *serves the price truth itself* as a
product: the current verified price table, how it disagrees with a live feed, and
how prices have moved over time. It adds no routing and needs no API keys — it is
a read-only reference in this release.

**Provenance-first:** every response leads with a provenance block — the trust
`tier` (`verified` = human-checked and citable; `proxy` = third-party feed;
`observed` = empirical from real routing), plus `verified_at`, source, and
staleness. Only the `verified` tier is authoritative.

## Pricing tools

### `pricing_get`
Verified price for one provider + capability tier, provenance-first.
```json
{ "provider": "deepseek", "tier": "tier_balanced" }
```
Returns the provenance block + input/output/cache prices for that model. If the
provider lists several models in the tier, they come back as a `models` list; pass
an optional `model_id` to get one.

### `pricing_list`
The whole current verified table, one row per provider, tier and model (optional `tier` filter).
```json
{ "tier": "tier_fast" }
```

### `pricing_drift`
Where the OpenRouter feed currently disagrees with the verified table — a
**re-verify signal**, never an auto-update (the verified tier only advances by a
human action). Optional `provider` filter.
```json
{ "provider": "anthropic" }
```

### `pricing_history`
How prices have changed over time — the citable, provenanced series. Parameters:
`provider`, `model_id`, `field` (default `input_price_per_1m`), `limit` (default
200), `trajectory_only` (default false). Pass `trajectory_only` with a `provider` +
`model_id` for a clean oldest→newest price series.
```json
{ "provider": "deepseek", "model_id": "deepseek-flash", "trajectory_only": true }
```

### `pricing_observed`
Compares the verified table with **observed** signals the router publishes (when
`ARBITRAGE_EMIT_OBSERVED` is on): which model real completions used, at the unit
price the router billed them at. Each observed point carries the table's model ID
(so it matches `prices.json`), plus `served_model_id` when the provider reported a
different one, such as a dated snapshot. Today the router emits the `prices.json` rate for
that model, not a rate read from the provider's invoice, so this mainly catches a
router running on a different table than the one served here. Reports
`confirms` / `diverges` per point. Never changes a price.
```json
{ "limit": 500 }
```

## Deployment

Deployed from the same repo as the router via `mcpize.pricing.yaml`, on a distinct
port (`PRICING_PORT`, default 8082), so both servers run side by side. Price
history persists to the versioned `price_history.jsonl` by default (git is its
audit log); override `PRICE_HISTORY_FILE` for an external store.

## Provenance & limits

- The three tiers are a **hierarchy of trust, never blended.** `proxy` and
  `observed` data inform and challenge the `verified` tier but never
  auto-promote into it — verification is a human act.
- Read-only in this release. A human verification/attestation write path is
  planned but not yet shipped.
- Prices are the same versioned, staleness-guarded table the router uses;
  "verified" means human-checked against provider pages as of `verified_at`, not
  a real-time quote.
