# cheaprouter — Sprints

In-place sprint log. Active sprint at top; closed sprints and backlog below.
One task per unit, PARTIAL-honest over DONE-false, closures noted inline.

---

## Active

### SC1g + SC4b — Price re-check and price bands (owner-verified 2026-12-25)

**Goal:** renew the table before it expired on 2026-12-29 and add SC4's part (b),
owner-verified band data. Three research reports read each provider's own pages on
2026-12-19 (no OpenRouter or aggregator numbers); the owner checked every number on
the checklist against the official pages on 2026-12-25 and all of them matched.

**Re-check (all 8 providers): no base price changed.** `verified_at` 2026-11-14 →
2026-12-25; `verified_by` gains a leading SC1g sentence, prior history kept. **Expiry:
2027-02-08.**

**Bands added** (absolute USD per 1M input / output / cache; a prompt tier applies
when input tokens are strictly greater than its threshold and prices the whole
request; each on every row of the model):
- Prompt tiers: `claude-haiku-5-5` > 100000 → 0.50/2.50/0.05; `gpt-6-luna` > 272000 →
  0.20/0.75/0.02; `gpt-6.1-terra` → 2.00/7.50/0.10; `gpt-6.1-sol` and `gpt-6.2-sol` →
  4.00/15.00/0.20; `gpt-6.2-astra` → 16.00/60.00/0.80; `gemini-3.1-pro-preview` >
  200000 → 4.00/18.00/0.40; `grok-4.3` > 199999 → 2.50/5.00/0.40 and `grok-4.7` →
  4.00/12.00/1.00 (xAI bills from 200k inclusive, "≥ 200k"); `qwen-flash` > 256000 →
  0.25/2.00 and `qwen-plus` → 1.20/3.60 (non-thinking), no cache rate, so cached tokens
  in those tiers bill at the tier's input rate (SC4a rule).
- DeepSeek time bands on both `deepseek-flash` rows and `deepseek-v4-pro`: `peak`,
  Mon–Fri, 01:00–04:00 and 06:00–10:00 UTC; flash 0.30/1.20/0.006, v4-pro
  1.32/3.96/0.044 (exactly 2x; the listing says "2x").

**Owner decisions (2026-12-25):** (A) Chinese public-holiday weekdays are priced as
DeepSeek peak, no holiday list (DeepSeek bills them off-peak, so this can only
over-estimate); (B) Gemini 3.1 Pro's > 200k rate applies to the whole request
(Google doesn't say; can only over-estimate); (C) **add `qwen3.7-flash`** to Qwen's
`tier_fast` after `qwen-flash`: 0.03/0.13 up to 32000, > 32000 → 0.10/0.40, > 256000 →
0.20/0.80, ctx 1000000, no cache rate (none printed), GA 2026-07-21 (`notes.qwen_sc1g`;
Qwen's manual `refresh.sources` now give the model-pricing page per tier and model).
Notes: `price_bands_sc4b` (decisions A and B, every boundary), `qwen_sc1g`,
`sc1g_flags`; `deepseek`, `long_context`, `anthropic_lifecycle`, `caching`, `qwen` and
`grok` updated.

**Fixes:** `qwen-plus` context 131072 → 1000000 (official page: 1M);
notes.deepseek: `deepseek-flash` runs DeepSeek-V4.1-Flash-1214 since 2026-12-14
(same price); `pricing_urls.grok` → https://docs.grok.com/developers/pricing (Grok's
refresh is OpenRouter, so it has no source URL to change).

**Routing** (`route()`, every key, health ignored):
- 1000/500 off-peak: fast **Qwen qwen3.7-flash** (was qwen-flash; 0.000095, saving
  0.002405 = 96.2% vs grok-4.3), balanced DeepSeek deepseek-flash, powerful Groq
  openai/gpt-oss-120b; `latency_sensitive`: Anthropic claude-haiku-5-5, Groq, Groq
  (unchanged).
- 1000/500 at peak (weekday 02:30 UTC): DeepSeek doubles, balanced goes to Groq
  openai/gpt-oss-120b; fast and powerful unchanged.
- 300000/500: off-peak DeepSeek deepseek-flash (fast, balanced) and deepseek-v4-pro
  (powerful); at peak OpenAI gpt-6-luna at its long tier (fast, 0.060375, just under
  qwen3.7-flash's 0.0604), Gemini gemini-3.1-flash-lite (balanced), Mistral
  mistral-large-latest (powerful). Groq and qwen-max can't fit 300K.

**Snapshot.** The three historical fixtures are unchanged and pinned against
`pre_sc1g(table)` (the shipped table with every SC4b band, qwen3.7-flash, qwen-plus's
1M window and Qwen's sources undone; each removed band must equal the one added),
with `pre_sc1f` on top for the older two; SC4a's any-clock check runs there. A new
`shipped_routing_snapshot_sc1g.json` (`python tests/test_shipped_routing_snapshot.py
sc1g`, windows lifted, priced at the fixed off-peak `SNAPSHOT_CLOCK`, Monday
2026-12-28 15:00 UTC) pins the shipped table. Against the SC1f fixture, only
claude-haiku-5-5, grok-4.3 and grok-4.7 rows move (200000/500 only; no other
threshold is exceeded by the grid), qwen3.7-flash is the only new row, and 40 winners
change, all in `tier_fast` (to qwen3.7-flash, gpt-6-luna or claude-haiku-5-5). At peak
clocks the shipped table routes exactly as the table with DeepSeek's base prices
replaced by its peak prices. The context check now changes 58 of 432 cases (was 68:
qwen-plus fits).

**Tests:** `tests/conftest.py` pins `pricing.now` to an off-peak instant for every
test (the shipped table has time bands; four tests fail at a weekday peak hour
otherwise); `@pytest.mark.real_clock` opts out (the clock-injection test). Shipped-data
pins updated: fast winner, Qwen's two-model fast tier (row counts, exclusion rows,
`pricing_get`), the luna/Haiku cache tie (qwen3.7-flash now first), expiry 2027-02-08,
drift-CLI expiry dates; `test_shipped_table_has_no_price_bands` became
`test_shipped_table_has_exactly_the_sc4b_bands`. New: qwen3.7-flash and qwen-plus pins,
every prompt-tier boundary (N base, N+1 tier; grok 199999/200000), DeepSeek peak edges
incl. a holiday Friday (2027-01-01) at peak. 876 tests pass (was 865), three random-order
runs; CI command coverage 97.52%. `gen_listing.py --check`, `check_prices.py` (OK, age 0)
and `pip-audit` pass.

**Flagged, not adopted:** qwen-flash, qwen-plus and qwen-max go offline on
**2027-03-01** (Alibaba's model-depreciation page): all three Qwen rows need successors
before then (qwen3.7-flash covers fast); from 2027-01-12 Gemini 4 models charge 1.25x
input for cache writes, not modelled (cache-heavy Hydrogen/Neon requests look cheaper
than they are); new models gpt-6.3-astra, Gemini Helium, Mistral 5 Nano and 5 Flash
(preview).

### SC4a — Time-of-day and prompt-size pricing bands

**Goal:** part (a) of SC4: let a model's price vary by time of day (DeepSeek bills 2x at
01:00–04:00 and 06:00–10:00 UTC Mon–Fri) and by prompt size (Gemini, Anthropic, Grok
and OpenAI flagships above ~200K tokens; Qwen 3.7 Flash at 32K / 256K / 1M), chosen at
request time. Schema and engine only: **prices.json is unchanged and has no bands**,
so the shipped table prices exactly as before at every hour. Part (b), SC4b, adds
owner-verified band data. **Region/jurisdiction pricing is out of scope, deferred to
SC6.** The coordinator added context-window eligibility to the scope (below).

**Schema** (optional per model; `bands.py`, run by `pricing_table.validate_providers`):

```json
"time_bands": [{"name": "peak", "days": ["mon", "tue", "wed", "thu", "fri"],
                "start_utc": "01:00", "end_utc": "04:00",
                "input_price_per_1m": 0.30, "output_price_per_1m": 1.20,
                "cached_input_price_per_1m": 0.006}],
"prompt_tiers": [{"above_input_tokens": 200000, "input_price_per_1m": 4.0,
                  "output_price_per_1m": 18.0, "cached_input_price_per_1m": 0.40}]
```

- **Absolute prices, never multipliers.** A band states the rates the provider
  publishes and a human verifies; a multiplier would be a derived number nobody
  checks. The listing only *describes* a band as "2x" when its prices are an exact
  multiple of base.
- **Time bands:** `days` are UTC weekdays (`"mon"`..`"sun"` or 0–6, Monday = 0);
  `[start_utc, end_utc)`, start inclusive, end exclusive, `HH:MM` UTC with `"24:00"`
  allowed as an end. **A band never crosses midnight**: write two (22:00–24:00 Sun,
  00:00–02:00 Mon). This keeps "which weekday?" unambiguous (always the UTC weekday
  of the instant). `name` is optional (default `peak`) and is what responses report.
- **Prompt tiers:** strictly ascending `above_input_tokens`. **Boundary: strictly
  greater.** The highest tier whose threshold the prompt's input tokens *exceed*
  applies; a prompt of exactly N tokens pays the lower rate. Google's and
  Anthropic's long-context rates are stated for prompts *over* 200K tokens, which is
  what `above` encodes; a provider documenting "≥ N" is written as N − 1 (to be
  confirmed per provider with the research reports in SC4b). Input tokens are the
  whole prompt, cached included, and the tier prices the **whole request** (input,
  cached and output), as those providers bill it, not just the tokens above N.
- **Combination rule: one kind per model.** A model may carry `time_bands` **or**
  `prompt_tiers`; both is a validation error. No provider found so far publishes a
  price per (time band, prompt tier) cell, and combining two absolute price sets
  (time band wins? max? product of multipliers?) would be guessing. A combined form
  can be added when a provider needs one.
- **Cache rule:** a band's `cached_input_price_per_1m` applies when given. When a
  band omits it, cached tokens in that band are billed at **the band's input rate**,
  even if the base prices have a cache rate. Scaling the base cache rate would
  invent an unverified number; falling back to the band's input rate never makes a
  model look cheaper than it is (same principle as S3's no-cache fallback).
  `cache_supported` reflects the rates actually applied.
- **Validation (loud, `PriceTableError` at load):** overlapping time bands (same day,
  intersecting windows; adjacent windows are fine); unsorted or duplicate
  thresholds; negative, non-finite or boolean prices (now also checked for base and
  base cache prices, previously unchecked for NaN/inf/cache); bad `HH:MM`; an end at
  or before its start; bad or repeated days; empty lists; unknown keys; missing
  prices; both kinds on one model.

**Engine and clock.** `pricing.now()` is the only clock read for pricing (UTC);
`pricing.resolve_now(at)` converts an explicit instant (naive = UTC). `ModelConfig`
gains `time_bands`/`prompt_tiers` and `rates_for(input_tokens, now)`;
`CostEstimate.compute(..., now=None)` prices with the selected rates and records
`price_band` (`bands.PriceBand`, `{"time", "prompt_tier_above"}`, null = base on that
axis). `estimate_all_providers` and `route(..., now=None)` resolve the clock **once**
so a band can't change mid-ranking; `RoutingDecision.priced_at` keeps the instant.
Tests replace `pricing.now` or pass `now=`; no other `datetime.now()` decides a price.

**Where it applies:**
- *Routing estimates*: band at request time, estimated input tokens.
- *Actual cost (ST4)*: `route_completion` captures `now` once at request start and
  passes the same instant to `route`, `_price_at` and `_actual_savings`, so the
  estimate and the actual bill use the **same time band** even if a band starts
  while the provider answers. The prompt tier follows the **actual** input tokens
  (what the provider bills), so it can differ from the estimate when the count does.
- *Savings*: estimated (router) and actual baselines are priced at the same instant
  and token counts as the winner, so a band applies to both sides alike.
- *Responses* (existing keys kept): every estimate's `price_band`;
  `arbitrage_estimate_cost` adds `priced_at`; `route_completion` adds
  `cost.price_band` and `cost.priced_at`; `arbitrage_provider_status` adds a banded
  model's `time_bands`/`prompt_tiers` and `price_band: {time, at}` (status has no
  token count, so no prompt tier); `arbitrage_get_pricing` adds a "Price bands" note
  for a tier where any model has bands (nothing otherwise). `RoutingDecision.to_dict`
  does not carry `priced_at`, so two routings of one request still compare equal.
- *Pricing server*: `pricing_get` (`price_per_1m_usd`) and `pricing_list` rows add
  the normalised bands (day names, `HH:MM`) when present.
- *Listing*: a "Price bands" block under the table, e.g. "Cheap cheap-fast (fast): 2x
  01:00–04:00, 06:00–10:00 UTC Mon–Fri" or "above 200K tokens: 4.00/18.00/0.40"; the
  winners sentence is computed at base prices (time bands stripped) so the listing
  does not depend on the hour it was generated, and says so when bands exist. A
  table without bands renders byte-identically.
- *Drift engine (SC7)*: compares **base prices only**; bands are not drift-checked
  because the OpenRouter feed carries one price per model. Proposals
  (`propose_updated_table`, `apply_significant`) deep-copy and change only the named
  base field, so bands are preserved byte-for-byte; the fingerprint covers base
  changes only, so it is unchanged for every table (with or without bands) and
  closed drift PRs don't reopen. When a significant change hits a banded model, the
  SLA report gains `banded_models` and the PR checklist a "re-check its bands" line;
  both are absent for band-free tables, so today's reports are unchanged.
- *Price history*: **band changes are explicitly ignored**. An entry is one scalar
  old → new per field; a band list has no single number. Base-price changes on a
  banded model are recorded as before; git history of prices.json records bands.
  The observed signal (SP1d) still emits base table prices, so `observed_validation`
  compares like with like.

**Context-window eligibility (scope addition).** The router never compared a request
with `context_window`: a 250K-token prompt routed to Groq openai/gpt-oss-20b (131072),
which rejects it with a non-transient 400, so the request failed without failover.
Now `route()` excludes a (provider, model) when input tokens + reserved output >
`context_window` (exactly at the window fits; no or zero window = eligible).
Reserved output is `max_tokens` in `route_completion` (the cap providers check, via
`route(reserve_output_tokens=...)`), `output_tokens` in `estimate_cost`;
`get_pricing` lists too-small models in a note and skips them for "Cheapest (your
keys)". The check is per model (other models of the provider stay eligible) and runs
after the provider-level reasons, which win. Rows follow SC3a's one row per
(provider, reason): the reason names the window ("prompt exceeds context window
(N tokens incl. R reserved for output > W)"), so models sharing a window share a row
with `model_ids`.

**Shipped table — snapshot.** Both fixtures are byte-identical. Price bands change
nothing: `test_shipped_table_prices_and_routes_identically_at_any_clock` re-runs the
432-case grid at six fixed instants (weekday 02:30, 04:00, 06:00, 09:59, 15:00 and
Saturday 02:30) against the SC3b fixture and checks every estimate reports base
prices; `test_shipped_table_has_no_price_bands` pins that prices.json has none. **The
context check does change routing for prompts that don't fit, by design**, so the
fixtures are compared on the shipped table with every window lifted
(`unlimited_windows`), which pins pricing, ranking and savings as untouched, and
`test_context_window_changes_only_what_cannot_fit` checks every case of the real
table against that: identical estimates, eligible entries = old entries minus the
models too small, winner = the first of them, every new exclusion a context row
naming only models that can't fit. **68 of 432 cases change**, all at 200000/500 or
20/50000 (Groq 131072, qwen-plus 131072, qwen-max 32000 can't fit; the snapshot's
volumes are *not* all under every window, contrary to the brief's expectation): 31
winner changes (Groq gpt-oss no longer wins a 200K prompt; e.g. tier_fast goes to
claude-haiku-5-5, balanced to gemini-3.1-flash-lite or deepseek-flash, powerful to
mistral-large-latest or deepseek-v4-pro; 18 Groq-only or cn-only callers now get no
eligible provider) and 24 savings changes. Every 1000/500 case is identical, so the
listing's headline winners and the SC3b headline savings are unchanged. Not
regenerated.

**Tests:** `tests/test_price_bands.py` (synthetic tables only; 85 tests): peak vs
off-peak at fixed clocks incl. both window edges, the gap, Friday close, Saturday and
Sunday; time-zone conversion and naive = UTC; clock injection; named bands across
midnight as two bands; peak flipping the winner and the savings baseline priced at
peak; prompt-tier boundary (exactly N = base, N+1 = tier, highest tier wins, cached
tokens count, whole request priced); a long prompt flipping the winner; cache with a
band rate, without one (band input rate, never the base discount), and the top
tier's; one instant per ranking; 37 validation cases plus a load-time failure;
context window (skip to the same provider's next model, all too small, shared rows,
provider-level reason first, exact boundary, `max_tokens` reserve); end to end over
`httpx.MockTransport`: a clock that moves after request start still yields the peak
band for actual cost and savings, actual prompt tier from actual tokens, route
reserving `max_tokens`, no eligible provider with the reason; estimate_cost,
get_pricing, provider_status, pricing_get/list; listing lines and band-free render;
drift check base-only, proposal preserving bands byte-for-byte, fingerprint equal to
the band-free table's, checklist line; price history ignoring band changes. Existing
tests adjusted only where a synthetic request exceeded its own synthetic window
(`test_route_completion._set_prices` 1M-token cases, one SC3a cache test). CI
coverage now includes `bands`.

**Review fixes (three low-severity findings).** (1) `arbitrage_get_pricing` with keys
whose every model was too small for the request (e.g. a Groq key at 140000 input
tokens, `tier_balanced`) still said "No api_keys supplied" and showed the too-small
Groq row as ✅, ranked first and "Overall cheapest". Now a too-small row is listed
after every row that fits, its Configured cell reads "⛔ too small (✅ key)" or "⛔ too
small (no key)", and the cheapest, most expensive and spread lines use only rows that
fit ("Overall cheapest: none — …" when nothing fits; the cheapest and most expensive
lines now also name the model). With keys but no keyed model that fits, the note is
"**No keyed model fits this request:** the request (N input + M output tokens)
exceeds the context window of every model you have keys for (largest: W)."; "No
api_keys supplied" stays for callers with no key. (2) The "no eligible providers"
`error` of `arbitrage_estimate_cost` and `arbitrage_route_completion` told the caller
to check `api_keys` when the only reason was the context window. `server._no_eligible_error`
now classifies `excluded`: no context-window row → the old message, unchanged; only
context-window rows among keyed providers → "No eligible providers: the request (N
input + M output tokens) exceeds the context window of every model you have keys for
(largest: W)." (M = `output_tokens`, or `max_tokens` when routing a completion); a mix
with caller filters (excluded_providers, regions, latency) → a combined message naming
both and pointing at `excluded`. The JSON keys (`error`, `excluded`, `known_providers`)
are unchanged. `router.NO_KEY_REASON` and `router.CONTEXT_WINDOW_REASON` name the two
reasons it matches. (3) Docs only: the listing's "Price bands" note, the README and
MCPIZE_DOCS now say a time band or prompt tier without its own cache rate bills cached
tokens at that band's input rate, not the base cache rate (behaviour unchanged; the
shipped listing has no bands, so it is byte-identical). 8 new tests in
`tests/test_price_bands.py` (93 there), written failing first.

**Deferred:** region/jurisdiction pricing (SC6); band data (SC4b, owner-verified,
with each provider's documented boundary); a combined time × prompt-size form (no
provider needs it yet); drift-checking bands (no feed carries them); recording band
changes in price history; cache-write surcharges (unchanged).

**Follow-ups (from review):**
- *Separate output caps.* The context check is input + reserved output >
  `context_window`. Some providers (Gemini is the suspected case) publish a separate
  output-token cap beside an input limit, so the sum may over-exclude a request near
  1M input tokens that the provider would accept. Check each provider's documented
  limits and, where they are separate, model `max_output_tokens` and check input and
  output against their own limits. Not changed in SC4a.
- *Local token estimate.* `route_completion` checks the window against
  `tokens.count_message_tokens`, a local estimate, not the provider's tokenizer. A
  prompt near a window's edge can be excluded although it fits, or routed although
  the provider counts it over the limit (a non-transient 400, no failover). Consider a
  safety margin, provider token counting where offered, or failover on a
  context-length 400.

### SC1f — Groq repricing (2026-12-08)

**Trigger:** the SC4 research agent noticed Groq's model pages no longer matched the
table. Groq is a manual-checked provider (no usable OpenRouter feed), so the SC7 daily
drift job never compares it and could not catch this. **Owner-checked 2026-12-08** on
console.groq.com/docs/model/openai/*: `openai/gpt-oss-20b` 0.075/0.30/0.037 →
0.17/0.36/0.09 and `openai/gpt-oss-120b` 0.15/0.60/0.075 → 0.33/0.71/0.17
(input/output/cached per 1M). Same check: Mistral Small 4's cached-input price is now
"-" on docs.mistral.ai, so its 0.015 cache rate is dropped.

**Delivered:** prices.json (verified_by gains a leading sentence; verified_at stays
2026-11-14), MCPIZE_LISTING regenerated, README/MCPIZE_DOCS winner paragraphs,
CHANGELOG. **Winners moved** (every key, 1,000/500): fast Groq → Qwen qwen-flash,
balanced Groq → DeepSeek deepseek-flash, powerful stays Groq gpt-oss-120b;
latency_sensitive: fast → Anthropic claude-haiku-5-5, balanced/powerful Groq. Tests:
health and failover tests pick the cheapest provider from `route()` instead of assuming
Groq; the tie-break test uses a constructed Groq/DeepSeek tie (the shipped one is gone);
the pre-SC3a and SC3b routing fixtures are unchanged and pinned against the table with
the pre-SC1f prices put back; a new `shipped_routing_snapshot_sc1f.json` pins the
repriced table; a test pins the new Groq prices and the dropped Mistral cache rate.

**Follow-up:** Groq's manual check needs a calendar reminder (e.g. monthly, and at every
price re-check), or a Groq-specific price source the drift job can read.

### SC7 follow-up — DeepSeek drift check manual (2026-12-08)

**Trigger:** the daily drift job flagged 9 significant DeepSeek changes (e.g.
`deepseek-flash` 0.15/0.60/0.003 → 0.02/0.20/0.001). DeepSeek's own pricing page,
checked the same day, still matches the table exactly (off-peak `deepseek-flash`
0.15/0.60/0.003, `deepseek-v4-pro` 0.66/1.98/0.022; peak is 2x). **Cause:** OpenRouter
serves DeepSeek's open-weights models through third-party hosts and lists their prices,
which move around: `deepseek/deepseek-v4.1-flash-1017` shows a host's price, it also has
`:batch` and `:tee` variants at other prices, and `deepseek/deepseek-v4-pro` names the
older V4 Pro 0423. The match on 2026-11-28 was a coincidence. This is the same reason Groq
was already manual.

**Delivered:** `providers.deepseek.refresh` → `strategy: manual` with per-tier `sources`
(the official pricing page); notes.deepseek and refresh_note say why. Tests: DeepSeek is
manual, and the exact false-drift feed values are never proposed; provider counts updated
(5 providers on the feed, 3 manual). README and MCPIZE_DOCS list DeepSeek as manual.
Live drift check: 0 significant, manual = deepseek, groq, qwen. No price changed.

**Owner action:** close any DeepSeek drift PR or `price-drift` issue the job opened before
this merges. Check DeepSeek by hand at each price re-check, like Groq and Qwen.

### SEC1 — MCP SDK DoS fix (2026-12-08)

**Trigger:** a scanner (Aikido) flagged a high-risk DoS in the `mcp` dependency.
Confirmed against OSV: GHSA-84m7-p3x7-pcfv / CVE-2026-59951, unbounded StreamableHTTP
session accumulation, fixed in `mcp` 1.30.0. Both servers serve over StreamableHTTP,
and `requirements.txt` still allowed `mcp>=1.27.1`, which has 11 advisories in total.

**Delivered:** the `mcp[cli]` floor raised to `>=1.30.0,<2` in requirements.txt and
pyproject.toml (`pip-audit` reports none); a `dependency-audit` CI job running
`pip-audit -r requirements.txt` (checked: it reports all 11 advisories for 1.27.1);
SECURITY.md "Dependency Advisories" section; CHANGELOG. Full suite passes on 1.30.0.

**Owner action:** redeploy on MCPize. An image built before this change may hold an
older `mcp`. **Open:** no lockfile, so builds take the newest `mcp` <2 at build time;
consider pinning exact versions (e.g. `pip-compile`) so builds are reproducible.

### SC3b — Newer models (owner-verified 2026-11-23)

**Goal:** part (b) of SC3, for this round: use SC3a's list tiers to add newer
models beside the existing rows. Research reports read each provider's own pages on
2026-11-23 (no OpenRouter or aggregator numbers); the owner checked every price below
against the provider pricing pages on 2026-11-23 and they matched.

**Added** (USD per 1M tokens, input / output / cache read; each existing row stays
first in its list and unchanged):
- Anthropic `tier_powerful`: `claude-fable-5-2` 8 / 40 / 0.20, ctx 1000000
  ("Anthropic's most capable model open to all customers").
- OpenAI `tier_powerful`: `gpt-6.2-sol` 2 / 10 / 0.10 and `gpt-6.2-astra`
  8 / 40 / 0.40, ctx 1050000 (Sol "our go-to model for everyday work", Astra "our
  most capable model").
- Gemini `tier_fast`: `gemini-3.5-flash-lite` 0.30 / 2.50 / 0.03 (named replacement
  for 3.1-flash-lite, shutdown 2027-05-07); `tier_balanced`: `gemini-4-hydrogen`
  1.50 / 7.50 / 0.075, **balanced, not powerful** (Google's migration table maps
  3.8-flash to it, confirming the Flash-class read behind SC1e decision B);
  `tier_powerful`: `gemini-4-neon` 3 / 15 / 0.15 (named successor of
  3.1-pro-preview, no promo). ctx 1048576.

Tiers now listing several models: Anthropic powerful (2), OpenAI powerful (3),
Gemini fast, balanced and powerful (2 each); 30 model rows in all (was 24). Notes:
`anthropic_sc3b`, `openai_sc3b`, `gemini_sc3b` (source URL, capability quote,
"owner-verified 2026-11-23") and `sc3b_not_added`; `notes.gemini` no longer says
Hydrogen is not adopted. `verified_by` gained an SC3b sentence at the front;
**`verified_at` stays 2026-11-14** because the existing rows were not re-read.

**Not added (owner decisions):** `zai-glm-5-3-flash` (third-party model on the
Mistral key); `qwen4-max` (thinking mode on by default; hold until the client can
turn thinking off per model); `qwen3.7-flash` (priced by prompt size; wait for SC4);
any model on a promo price (gemini-4-carbon, gemini-4-argon, gpt-5.6-sol and the
others in the reports). Also not added, per the reports: claude-mythos-5-2
(verified organisations only), qwen3.7-plus, grok-4.20 / 4.6 (price duplicates),
Groq qwen3.8-27b (preview), ministral-14b and zai-glm-5-3.

**Housekeeping:** `notes.grok` records that grok-build-0.1 reached end of life on
2026-11-19 (docs.x.ai release notes; never adopted). The checklist asked to fix a
"grok-4.7 256k" context in the note, but the 256k there was grok-build-0.1's (its
page says 500k); grok-4.7 already read 500k. The note now gives grok-build-0.1 as
500k and states grok-4.7 500k.

**OpenRouter ids:** all six follow the existing `refresh.ids` pattern
(`anthropic/claude-fable-5.2`, `openai/gpt-6.2-sol`, `openai/gpt-6.2-astra`,
`google/gemini-3.5-flash-lite`, `google/gemini-4-hydrogen`, `google/gemini-4-neon`)
and were confirmed present in the openrouter.ai/api/v1/models feed on 2026-11-28 (id
lookup only; no number taken from it). They are mapped per model
(`{model_id: openrouter_id}`), so the daily drift check covers them now; the feed's
prices for them matched the owner's at that time. **Stale ids, remapped at
integration (2026-11-28):** `mistralai/mistral-small` and `deepseek/deepseek-flash`
were absent from the feed (the drift job reported Mistral and DeepSeek as
`fetch_failed`), and `mistralai/mistral-large` now names the old Mistral Large (2/6,
a false +186% drift). `refresh.ids` now map the models the API aliases resolve to
(notes.mistral, notes.deepseek), each equal to the table in the 2026-11-28 feed:
`mistralai/mistral-small-2603` (Small 4, 0.15/0.60/0.015),
`mistralai/mistral-large-4-0` (Large 4, 0.70/2.10/0.07) and
`deepseek/deepseek-v4.1-flash-1017` (0.15/0.60/0.003; the table encodes DeepSeek's
off-peak rate, and the feed matches it, not the 2x peak rate). No price changed.
Live drift check after the remap: significant 3, minor 0, fetch_failed 0, manual 2
(groq, qwen).

**Open item:** the three significant rows are all `deepseek-v4-pro`
(`deepseek/deepseek-v4-pro`, which the feed now labels "V4 Pro 0423": 0.89 / 1.5069
/ 0.20 vs the table's 0.66 / 1.98 / 0.022). No feed entry matches the table
(off-peak or 2x peak; `deepseek-v4-pro-0813` is 0.0999 / 5 / 0.0999), so the id was
not remapped and no price changed. Needs a check on DeepSeek's pricing page, then
either a remap or a price update by the owner.

**Routing:** `route()`, every key, 1000/500, health ignored: **no winner changes**
(fast Groq openai/gpt-oss-20b, balanced Groq openai/gpt-oss-120b, powerful Groq
openai/gpt-oss-120b; same with `latency_sensitive`). A grid of 3240 cases (3 tiers ×
9 volumes from 20/50000 to 500000/2000 × cache 0/0.25/0.5/0.75/0.9/0.99 × latency
on/off × every key, each single key, all-but-Groq) gave 6 winner changes, all for a
**Gemini-only** caller in `tier_powerful` at 99% cache (100000/1000, 200000/500,
500000/2000): gemini-4-neon beats gemini-3.1-pro-preview because its cache rate is
lower (0.15 vs 0.20). It needs more than about 95% of input cached, more as output
grows. No other new model wins anywhere: gpt-6.2-sol ties gpt-6.1-sol exactly and the
`model_id` tie-break ranks it second; the rest cost more on every meter than the row
before them. Re-run at integration on the reviewed SC3a code (same
grid plus cache 0.95-0.98): same result; the threshold is 0.952 with no output
(Gemini Pro 2 − 1.8c vs Neon 3 − 2.85c per input token). Beyond that grid, over
every key subset, the same flip happens wherever Gemini already wins
`tier_powerful` (e.g. Anthropic + Gemini at 99% cached), and only there.

**Savings (corrected at integration):** SC3b was built before SC3a's review fixes and
recorded savings roughly doubling against Fable/Astra. Under the reviewed rule the
baseline is the most expensive **other** eligible provider, each represented by its
**cheapest** model in the tier, so Fable and Astra (never their provider's cheapest)
cannot be the baseline, and a single-provider caller gets `null`. At 1000/500 every
tier's winner and savings are unchanged by SC3b: with every key, fast 0.002275
(91.0%) vs grok-4.3, balanced 0.00655 (93.57%) vs claude-sonnet-5-5, powerful
0.01355 (96.79%) vs claude-opus-5-5; all but Groq the same baselines (powerful
0.01235, 88.21%); each single key, `null` as before, including Anthropic-, OpenAI-
and Gemini-only. The only savings that move are `tier_powerful` requests with more
than about 95% of input cached where Gemini is involved and gemini-4-neon is now
Gemini's cheapest: when Gemini wins, the saving vs the same baseline grows (Anthropic +
Gemini, 100000/1000, 99% cached: 0.01 (22.83%) → 0.01095 (25.0%) vs Opus); when
Gemini is the baseline, it is now priced as Neon and the saving shrinks (OpenAI +
Gemini, same request: 0.0119 (35.21%) vs gemini-3.1-pro-preview → 0.01095 (33.33%)
vs gemini-4-neon). Neither case occurs with every key, all but Groq, or one key.

**Snapshot:** `tests/fixtures/shipped_routing_snapshot.json` (pre-SC3a, 213ec79) is
unchanged. `test_shipped_routing_snapshot.py` (1) strips the six SC3b models from
the shipped table and checks that it still matches the fixture exactly; (2) checks
the shipped table case by case against it: every winner, ranked pool,
deprioritized list, exclusion row and savings figure is identical, the old
estimates keep their order and the extra estimates are exactly the SC3b models'
(no savings baseline is an SC3b model anywhere in the grid); (3) pins the full SC3b
routing in `shipped_routing_snapshot_sc3b.json`, regenerated at integration on the
reviewed code with the same generator (`python tests/test_shipped_routing_snapshot.py
sc3b`); against SC3b's own version, estimates are unchanged, exclusions collapse to
one row per provider and the 72 Fable/Astra savings return to the pre-SC3a figures.
Same never-regenerate rule. New pins: headline savings unchanged at 1000/500, and the
two Neon cases above.

**Downstream:** MCPIZE_LISTING.md regenerated (6 new rows). README provider table and
MCPIZE_DOCS tier table list the new models; both keep SC3a's reviewed description of
the savings baseline (most expensive other provider, at its cheapest model). Tests
that counted one row per provider now count per model (pricing, pricing server,
server tools); exclusion counts stay one per provider (key safety, router); the
drift-feed helpers in `test_drift_check.py` and `test_server_tools.py` map ids per
model; new pins for the six rows, their ids and the Sol tie. No SC3a code changed.
After merging onto the reviewed SC3a: 739 tests pass (random order, four runs);
coverage 97.22%.
`gen_listing.py --check` and `check_prices.py` pass.

### SC3a — Multiple models per tier

**Goal:** let a provider list several models in one tier, so routing picks the
cheapest **model** across all providers and models, not the cheapest provider
with one hand-picked model each. Part (a) of SC3: schema and code only. **No price
changed and no model was added**; the shipped prices.json is byte-identical and
routes exactly as before. Part (b), adding models, is SC3b.

**Schema** (`pricing_table.validate_providers`, also run by
`providers._build_providers` on any table it is given):
- `providers.<pid>.models.<tier>` is one model object (the existing form) **or a
  non-empty list** of model objects. Each model keeps its own prices, cache rate,
  context window and `model_id`. The registry normalises both to a list
  (`ProviderConfig.models: dict[tier, list[ModelConfig]]`, with `models_for(tier)`
  and `model_for(tier, model_id=None)`, the latter returning the first listed).
- Loud errors (`PriceTableError` at import): empty list, a non-object entry, a
  missing or invalid field, an empty `model_id`, and a `model_id` listed twice in
  one tier. The same `model_id` in two tiers stays legal (Groq's 120b already is).
- `refresh.ids.<tier>` is a string (one-model tier, unchanged) or a
  `{model_id: openrouter_id}` object. A string on a tier of several models is
  ambiguous and rejected; an object naming a model the tier doesn't list is
  rejected. An unmapped model is simply not feed-checked, as an unmapped tier
  wasn't. The json_api strategy (unused) stays per tier; a `map` naming a tier of
  several models is rejected at load (review fix 2).
- prices.json keeps the single-object form: nothing needs a list yet.

```json
"tier_fast": [
  {"model_id": "a-mini", "input_price_per_1m": 0.08, "output_price_per_1m": 0.30, "context_window": 128000},
  {"model_id": "a-nano", "input_price_per_1m": 0.05, "output_price_per_1m": 0.20, "context_window": 128000,
   "cached_input_price_per_1m": 0.01}
]
"refresh": {"strategy": "openrouter", "ids": {"tier_fast": {"a-mini": "a/mini", "a-nano": "a/nano"}}}
```

**Ranking:** one `CostEstimate` per (provider, model). `pricing.ranking_key` is
cost, latency, `provider_id`, then **`model_id`**. Latency is per provider, so it
can't separate two models of one provider; `model_id` is the only stable key
left. Before SC3a no two estimates shared a provider_id, so the new key never
decides on a one-model table: its order is unchanged.

**Failover: per entry.** `RoutingDecision.ranked_entries` (`[{provider_id,
model_id}]`, after the health partition) is the failover sequence; the loop walks
it in cost order. A retired model therefore falls through to the next-cheapest
entry, which is the same provider's next model whenever that is next in cost
order, and always is for a caller holding one key. I chose plain cost order over
"same provider first": jumping to a pricier model of the same provider ahead of a
cheaper one elsewhere would break cheapest-first, and the other provider's key is
just as valid (a transient error skips the provider's other models: review fix
1). ST6 rules kept: transient and model-unavailable move on, 401/403,
422 and other 400s stop, mid-stream errors are terminal, `max_failover` counts
entries (its description says so). Health stays per provider (ST5): every model
of an unhealthy provider sinks, `deprioritized` lists each provider once, and
model-unavailable is still `transient: false`.

**Backward-compatible responses:** `decision.to_dict()` keeps every key.
`ranked_pool` keeps its type and meaning (provider IDs, each once, in the order
their best model ranks); `ranked_entries` is new. Added `model_id` where it was
missing: `excluded[]`, `savings.vs_model_id`, `routing.model_id` (the prices.json
model that answered; `routing.model` stays the served ID). Tools that showed one
model per tier keep that shape for a one-model tier and show a list for a tier of
several, mirroring prices.json (`arbitrage_provider_status.models.<tier>`,
`pricing_get`, which also takes an optional `model_id`). History records are
unchanged (no `model_id`; ST2/ST3 schema and the privacy whitelist untouched).

**Consumers updated:** `providers.py` (registry), `pricing.py` (estimates, key,
`vs_model_id`), `router.py` (entries, dedup of `ranked_pool`/`deprioritized`,
`excluded[].model_id`), `server.py` (route_completion and streaming failover over
entries, actual cost and `_actual_savings` per entry, observed signal for the
model that answered, provider_status, get_pricing/estimate_cost via the router),
`pricing_server.py` (`pricing_get`, `pricing_list`; drift and observed via
refresh), `refresh.py` (SC2 check over every model with per-model ids; changes
carry `model_id`; `propose_updated_table`, SC7 classification sort, proposal and
`apply_significant` target the model by id; observed validation over every
model), `price_history.record_diff` (old model matched by `model_id` in the tier,
falling back to the single old model for a one-model migration, as before),
`scripts/gen_listing.py` (one row per model, merged across tiers as before).
`health.py` needed nothing. **Fingerprint:** a change on a tier of several models
appends `|model_id` to its line; a one-model tier keeps the old line, so a closed
pre-SC3a drift PR is not reopened with a new fingerprint. A pre-SC3a report change
without `model_id` still works on a one-model tier and raises on a list tier.

**Shipped table unchanged:** `tests/test_shipped_routing_snapshot.py` was
committed first (5534776) with a fixture generated on 213ec79: 432 cases (3 tiers
× 3 volumes × 2 cache splits × 6 key sets × 4 constraint sets) pinning winner,
ranked pool, estimate order and costs, exclusions and savings. It passes unchanged
after SC3a. `gen_listing.py --check` and `check_prices.py` pass; prices.json and
MCPIZE_LISTING.md have no diff.

**Tests:** `tests/test_multi_model.py` (synthetic tables only): cheapest across
providers and models; cache split flipping the model within a provider; tie-break
over 25 shuffles of provider and model order, and the cost/latency/provider/model
order; health sinks all of a provider's models; validation errors (13 cases, at
load too); single object vs list of one identical (routing, listing, fingerprint);
end to end over `httpx.MockTransport`: winning model sent, 404/400 to the same
provider's next model, both retired then next provider, `max_failover` counts
models, 401/403 stop, 503 walks on, streaming before first token, history not
counting against health; estimate, get_pricing, provider_status, pricing_get/list,
observed signal; drift check, proposal byte-for-byte, fingerprint separating two
models, legacy reports; price history; listing rows and winners. 703 tests pass
(random order, several runs); coverage 97.1%.

**Review fixes** (four findings, each with a failing synthetic-table test first,
in `tests/test_multi_model.py`'s "review fixes" section):
1. *Transient errors spent the failover budget on one provider* (medium): with
   alpha listing three models and returning 503, `max_failover=2` tried all three
   and never beta. A transient error (429/5xx/timeout/connection) is now
   provider-level: the loop skips that provider's remaining entries; a
   model-unavailable error still tries the same provider's next model; other
   errors still stop. `max_failover` counts attempts made (skipped entries are
   free); streaming before the first token follows the same loop. Health now sees
   one transient failure per provider per request, not one per model.
2. *json_api drift skipped list tiers silently, reporting `match`* (low): a json_api
   `map` naming a tier of several models is a `PriceTableError` at load (a list of
   one stays legal, like a string refresh id); the drift check, defensively,
   reports such a tier "not checked" (status `manual`, or noted in a `drift`
   detail), never `match`.
3. *Savings measured against the same provider's pricier model* (low): with only
   alpha keyed, savings showed 60% "vs Alpha a3". Both estimated (`router`) and
   actual (`server._actual_savings`) savings now take the baseline among the
   **other** eligible providers, each represented by its cheapest eligible model
   in the tier, and pick the most expensive of those; `null` with no other
   provider. On a one-model-per-provider pool this is the old computation exactly
   (same candidates, same order, same tie-break): the snapshot and exact-savings
   tests pass unchanged.
4. *`excluded` had one row per model* (low): every reason the router gives (no key,
   caller exclusion, blocked or filtered region, latency) is provider-level, so
   rows are now one per (provider, reason), `model_id` the cheapest model, plus
   `model_ids` (ranked order) when the tier lists several. One-model tiers give
   byte-identical rows. There are no model-specific reasons today; grouping by
   (provider, reason) would keep one apart if one is added.

28 new tests; 731 pass (random order, several runs); coverage 97.2%.

**Next — SC3b:** add models across the eight providers with **owner-verified
prices** (research reports read the provider pages; the owner checks every number
before merge), using list tiers and per-model `refresh.ids`. Candidates come from
the research reports gathered alongside SC3a; SC1e owner decisions B and C
(gemini-4-hydrogen, Ministral 3) stand until revisited with S7.

**Limitation noted, not changed:** `providers.resolve_api_key` only knows provider IDs in the
module-level `PROVIDERS`, so `route()` on a registry built from another table
(e.g. `gen_listing.tier_winners` on a synthetic table) treats unknown IDs as
unkeyed. Harmless for the shipped table; the SC3a tests register the synthetic
registry.

### SC7 — Daily drift check and expiry warning

**Goal:** close the one loose loop in the freshness contract. Drift-checking was
on-demand (`scripts/refresh_prices.py`) and the 45-day expiry was a manual chore, so
a real repricing was caught only when someone remembered. SC7 runs the SC2 drift
check **out-of-band** once a day in GitHub Actions and surfaces only **significant**
drift (threshold-gated) as one PR. There is **no hot-path polling**: LLM prices move
over weeks, so per-call polling would add latency to every request and replace
verified prices with unprovenanced scrapes. **A human still verifies** every number
on the provider's page and stamps `verified_at`/`verified_by` before merging, so
provenance holds. Nothing on the request path changed.

**Delivered:**
- **Engine** (end of `refresh.py`, pure functions over a `check_drift()` report):
  significant vs minor classification (`|feed − table| / table × 100 ≥ 5%` by
  default; a table 0 with a non-zero feed is significant), expiry status
  (`expires_on` = `verified_at` + `max_age_days`, warning at ≤ 10 days), a
  fingerprint of the significant set (`provider|tier|field|table|feed`), the PR body
  (changes table, per-change verification checklist with `pricing_urls`, bold
  proxy-provenance warning, minor / fetch-failed / manual lists, expiry, hidden
  fingerprint marker), and a proposal that applies only significant changes,
  formatted byte-for-byte like prices.json. Only `openrouter`-strategy providers
  can be proposed; manual ones (Groq, Qwen) are listed for a manual check;
  `fetch_failed` is never drift.
- **CLI** `scripts/drift_check.py` (`--threshold-pct`, `--expiry-warn-days`,
  `--json-out`, `--md-out`, `--write-proposal`). Exit 0 no significant drift, 10
  significant drift, 2 invalid table or the feed failed for every OpenRouter
  provider (the JSON still carries the expiry fields when the table is valid), 1
  unexpected.
- **Workflow** `.github/workflows/price-drift.yml`: daily at 05:37 UTC and on
  `workflow_dispatch`; `contents`/`pull-requests`/`issues` write only; checkout
  without persisted credentials (git authenticates via `gh auth setup-git`).
- **GitHub side** `scripts/drift_pr.py`, all `gh`/`git` calls through an injectable
  runner (argv lists, bodies by file, no shell): one PR from `automation/price-drift`
  labelled `price-drift` + `needs-human-verification`; a fingerprint already on any
  drift PR (open, closed or merged) means do nothing; human commits on the branch
  are never reset (one comment about the newer drift instead); a run whose base
  moved after checkout is skipped; one "drift cleared" comment per PR; one
  `price-expiry` issue per expiry date, older ones closed. It never merges,
  auto-merges or approves, and refuses a proposal that touches `verified_at`,
  `verified_by` or adds `_candidate`.
- Docs: README "Daily drift check (SC7)", `refresh_prices.py` points to the new CLI.

**How it was built:** two builders worked in parallel against a shared interface
contract (CLI flags, exit codes, JSON shape, PR-body requirements): one built the
engine and CLI, the other the workflow and `drift_pr.py`. The coordinator merged
both and ran the whole flow end to end against a throwaway local git origin (real
git, faked `gh`). An independent review then found seven issues, all fixed here
with a failing test first:
1. Odd feed values became prices (`"-1"` → −1,000,000, `"inf"` → invalid JSON,
   `true` → 1,000,000, `"0"` → free). Now only finite numbers > 0 count, booleans
   rejected; an unusable field is a failed lookup like a missing model id (other
   fields still compared; no usable change → `fetch_failed`); the proposal writer
   refuses non-finite or non-positive values.
2. A rejected (closed) drift PR was re-opened daily: PRs are now looked up in any
   state.
3. The README told humans to push their `verified_at` commit, but a newer drift
   force-pushed over it: human commits now stop the reset (one deduped comment
   instead; the reset push is leased on the inspected tip).
4. A base that moved during the run could be reverted: the run is skipped.
5. The fingerprint ignored the table value: now included.
6. `default_branch` can be empty on `schedule` events: falls back to
   `github.ref_name` (gh lookup kept as the last fallback).
7. Exit 2 now still handles the expiry issue (job still fails); the expiry body has
   no daily countdown; "drift cleared" once per PR; `persist-credentials: false`
   with `gh auth setup-git`.

**One-time GitHub setting (owner):** Settings → Actions → General → Workflow
permissions → enable **"Allow GitHub Actions to create and approve pull
requests"**. Without it `gh pr create` fails. (The workflow never approves; the
setting is needed only to create the PR.)

**Known limitation:** PRs opened with `GITHUB_TOKEN` don't trigger other workflows,
so CI does not run on the drift PR until a human pushes to the branch (the
`verified_at`/`verified_by` commit is the natural one) or closes and reopens it.

**Tests:** `tests/test_drift_check.py` (classification, threshold boundary, table 0,
fingerprint incl. table value, expiry maths, byte-identical proposal, Markdown, CLI
exit codes with a stubbed feed, odd feed values, proposal guard) and
`tests/test_drift_pr.py` (fake runner: create/update/no-op by fingerprint across
open/closed/merged PRs, human-commit protection, base moved, credential helper,
clear comment, exit-code handling incl. expiry on exit 2, expiry issue dedupe and
stable body, workflow file checks). 635 tests pass (random order, several runs);
coverage 96.8%. No network in tests; no price changed.

**Production fix (2026-12-08):** every scheduled run from 2026-12-03 to 12-07
failed. `drift_check.py` found significant drift (exit 10), but `gh pr create`
failed with "GitHub Actions is not permitted to create or approve pull requests"
(the repo setting was off; the owner will turn it on). The helper raised there, so
nobody was told about the drift and the expiry handling was never reached; the
table expires on 2026-12-29 and the warning is due from 2026-12-19. Fixed with
failing tests first: the expiry step now runs after the drift/clear step on exits
0, 2 and 10 whether that step succeeded, failed or was skipped (the job still exits
1 if either failed). When `gh pr create`/`gh pr edit` fails, `drift_pr.py` opens ONE
`price-drift` fallback issue with the drift report and a note (the setting to
enable, or "cause unknown" with the error's first line, tokens redacted; body by
`--body-file`), deduped by fingerprint (same: untouched; new: body edited), and a
later run that opens or updates the PR closes it with a link. It needs only the
existing `issues: write`. Fingerprint, rejected-PR and human-commit logic are
unchanged; nothing merges or approves.

**Deferred:**
- **Fast-track** for providers whose feed provenance is accepted: needs an owner
  decision; not built.
- **Second-proxy cross-check** (e.g. a Price-Per-Token MCP) to flag where
  OpenRouter diverges from provider-direct: not built.
- **Retire the weekly `price-check.yml`** after a few green weeks of the daily
  check. Kept for now: it needs no network, so it still reports staleness during a
  feed outage.

### SC1e — Full price re-check (2026-11-14)

**Goal:** re-read every provider before the table expired on 2026-12-16 and move
`verified_at` forward. Research reports read each provider's official page (no
OpenRouter or aggregator numbers); the owner then checked every price against the
provider pages on 2026-11-14 and all of them matched.

**Re-read (all 8):** Anthropic, OpenAI, Gemini, Mistral, DeepSeek and Grok in SC1e;
Groq and Qwen were already checked by the owner the same day in SC1d.

**What changed in `prices.json`:**
- **Prices:** no input or output price changed on any row.
- **OpenAI cache-read now modelled** (developers.openai.com/api/docs/pricing):
  gpt-6-luna 0.01, gpt-6.1-terra 0.05, gpt-6.1-sol 0.10. Cache-write (30m/12h
  surcharges) is not modelled, same as Anthropic.
- **Context windows:** Claude 5.5 Haiku/Sonnet/Opus 200000 → 1000000; gpt-6-luna and
  gpt-6.1-terra 128000 → 1050000, gpt-6.1-sol 200000 → 1050000;
  `mistral-small-latest` 32000 → 256000 (page says "256k"; 256000 is the conservative
  reading); `mistral-large-latest` 128000 → 1000000; grok-4.3 131072 → 1000000.
  grok-4.7 (500000) and Gemini (1048576) already matched. `context_window` is only
  displayed (`server.py`, `pricing_server.py`), never used for eligibility, so the
  larger windows change no routing.
- **Links:** `pricing_urls` for Anthropic (platform.claude.com/docs/en/about-claude/pricing),
  OpenAI (developers.openai.com/api/docs/pricing), Gemini (aistudio.google.com/docs/pricing)
  and Mistral (docs.mistral.ai/inference/pricing) now point at priced pages. DeepSeek
  and Grok kept.
- **Notes:** `openai_lifecycle` (cache published, context re-read, gpt-5.6-sol promo
  ends 2026-11-30, not ~11-21); `long_context` (only Haiku 5.5 has a price step, at
  100K; Sonnet/Opus 5.5 bill the full 1M at standard rates); `caching` (OpenAI and
  Groq modelled; only qwen-flash/qwen-plus left); new `mistral` (aliases:
  `mistral-small-latest` = mistral-small-2603 / Small 4, `mistral-large-latest` =
  Large 4) and `gemini` (promos and Hydrogen) notes; `deepseek` (deepseek-flash now
  V4.1-Flash-1017 at the same price; peak window excludes Chinese public holidays).
- **Provenance:** `verified_at` 2026-11-01 → 2026-11-14; `verified_by` gained an SC1e
  sentence at the start, prior history kept. `price_history.jsonl` not written:
  SC1c and SC1d did not call `record_diff` either (capture is wired at SC8), and no
  price moved.

**Owner decisions (2026-11-14):**
- **A — model OpenAI's cache-read rates: yes.** Done above.
- **B — Gemini powerful → gemini-4-hydrogen (1.50/7.50/0.075): no.** It looks
  Flash-class and its name is unconfirmed outside Google's docs. Revisit with S7.
- **C — Mistral fast → Ministral 3 3B/8B: no.** Much smaller models than Small 4;
  needs S7 capability scoring first.

**Promos not adopted:** gemini-4-argon and gemini-4-carbon (2/10 through 2026-11-30,
then 4/20); gemini-3.8-flash and gemini-3.6-flash (0.75/3.75 through 2026-12-31);
gpt-5.6-sol (through 2026-11-30).

**Downstream:** MCPIZE_LISTING.md regenerated (OpenAI cache column). Tier winners
(`route()`, every key, 1000/500, ST6 tie-break) unchanged: fast Groq gpt-oss-20b,
balanced Groq gpt-oss-120b, powerful Groq gpt-oss-120b. A grid of volumes and cache
ratios, with and without `latency_sensitive`, gave no winner change from OpenAI
caching: gpt-6-luna now ties claude-haiku-5-5 exactly on every fast request
(0.10/0.50/0.01) and the tie-break (equal latency, then `provider_id`) keeps Anthropic
first. README, MCPIZE_DOCS and the `cached_input_tokens` tool description no longer
say OpenAI cache is unmodelled. Tests: no-cache examples moved from OpenAI to
qwen-flash; new pins for OpenAI cache rates, context windows, the luna/haiku tie and
the 2026-12-29 expiry.

**Expiry: 2026-12-29.** Re-check before then. The way out of this manual 45-day
chore is SC7 (scheduled drift check / auto-refresh), with SC8 as the agent on top.

### ST6 — Retired-model failover and deterministic routing

**Goal:** degrade gracefully the next time a provider retires a model (SC1d had
to fix Groq's by hand because a 404 never failed over), make routing order
independent of prices.json file order, and make health deprioritization work on
a single-user stdio server without hand-tuning.

**Delivered on this branch:**
- **Model-unavailable failover** (`client.is_model_unavailable_error`). Only an
  `httpx.HTTPStatusError` whose request path is a completion endpoint
  (`/chat/completions`, `/messages`, `:generateContent`, `:streamGenerateContent`)
  qualifies:
  - 404 or 410 → true (the URL is fixed by prices.json, so "not found" means the
    model or endpoint is gone);
  - 400 → true only with a signal in the body: a code/type/status in
    `model_not_found`, `model_decommissioned`, `model_deprecated`,
    `model_not_available`, `model_unavailable`, `invalid_model`,
    `not_found_error`, `not_found` (case-insensitive; covers OpenAI-compatible
    APIs, Anthropic and Gemini `NOT_FOUND`), or a message containing "model"
    plus "does not exist" / "not exist" / "not found" / "decommissioned" /
    "deprecated" / "retired" / "no longer supported|available" / "invalid model"
    / "unknown model" (DeepSeek "Model Not Exist", Mistral "Invalid model");
  - 401/403, 422, 429, 5xx, anything else → false (429/5xx stay transient).
  The body is read defensively (first 8 KiB; JSON, text, binary or unread all
  handled) and only a bool comes out. Streamed error responses are now read
  (`aread`) before raising so a streamed 400 can be classified. The failover loop
  moves on for it in both modes (streaming only before the first token, as
  before) within `max_failover`. Attempts gain `model_id` (all outcomes) and the
  outcome `model_unavailable`; `routing.warnings` ("groq model X reported
  unavailable; update prices.json") appears on success and on the all-failed
  response. IDs come from prices.json, never the error body. `error_class` is
  unchanged. History: cost 0, saved 0, `transient: false`.
- **Health decision: model-unavailable does not count.** It is recorded
  `transient: false`, which ST5 scoring ignores. Reasons: it is a
  server-configuration problem the router already fails over and warns about;
  and it is caller-triggerable (OpenAI-style APIs return `model_not_found` for a
  key without model access), so counting it would give one caller a lever on
  everyone's routing, breaking ST5's guarantee. Cost: until prices.json is fixed
  every call pays one extra round trip to the retired provider. Documented in
  `health.py`, SECURITY, MCPIZE_DOCS, README.
- **Deterministic tie-break** (`pricing.ranking_key`): total cost, then
  `latency_ms` (region latency class, lower first), then `provider_id`. Latency
  chosen because on an exact cost tie it is the remaining property the caller
  experiences; the cache rate is already priced into the total at the request's
  cache split (preferring it would reward a discount this request doesn't use),
  and context window / region label say nothing about which tied provider serves
  this request better. Winners recomputed (`route()`, every key, 1000/500): fast
  Groq gpt-oss-20b, balanced **Groq gpt-oss-120b** (now by latency 180 vs 390ms
  over DeepSeek deepseek-flash, not file order), powerful Groq gpt-oss-120b — no
  change, listing `--check` passes; README/MCPIZE_DOCS tie sentence updated.
- **Single-user health default** (`health.min_sessions()`, read per call): an
  explicit `HEALTH_MIN_SESSIONS` (int ≥ 1) wins; otherwise 1 when
  `providers.is_local_transport()` (the ST4 marker set by `server.main()` before
  `mcp.run(transport="stdio")`), else 2. The module constant is gone, so import
  order can't freeze it. `arbitrage_provider_health` reports the effective value
  in `thresholds.min_failing_sessions`. Over HTTP nothing changes; a stdio server
  has one user, so there is no one else for a caller to poison.
- **Owner decision recorded:** Qwen's `region` stays `cn` (Alibaba is
  China-based; `BLOCKED_REGIONS=cn` keeps blocking it though the host is now
  Singapore). No price changed.
- Docs: README, MCPIZE_DOCS, ARCHITECTURE, SECURITY, SKILL.md, .env.example,
  mcpize.yaml, CHANGELOG.

**Tests:** `tests/test_model_unavailable.py` (classifier over Groq/OpenAI/
Anthropic/Gemini/DeepSeek/Mistral shapes as 404 and 400, text/absent/binary/
unread bodies; 401/403/422/plain 400/non-completion 404 negative; end to end over
`httpx.MockTransport`: 404 then success, Groq 400 decommissioned, Anthropic and
Gemini not-found, 401/403/400/422 not failing over, streaming before first token,
`max_failover=0`, warning, history cost 0 / transient false, key and prompt absent
from response and history, never counts against health),
`tests/test_tiebreak.py` (25 shuffled file orders keep Groq first in balanced;
full ranking identical across shuffles and cache splits; provider_id final key),
`tests/test_health.py` (stdio 1, HTTP 2, env overrides both, malformed env,
stdio single-session outage deprioritizes), `tests/test_server_tools.py`
(effective value after `main(--stdio)` and with env). `tests/conftest.py` gains an
autouse fixture starting every test as HTTP with no override. 515 tests pass
(random order, four runs); coverage 96.4%.

**Deferred:**
- A retired model is not remembered: until prices.json is fixed, every call
  first tries the retired provider (one extra round trip) and fails over. A
  short-lived, server-side "skip this model" memory would need its own
  abuse analysis (same caller-triggerable problem as health), so not done.
- Qwen region-bound keys (SC1d follow-up): documented. CONNECT.md now asks for a
  Singapore-region key (commit bcd2d2e). Per-key region support (SC4) is still open.

### SC1d — Groq migration + Qwen endpoint

**Goal:** stop routing Groq callers to models Groq has shut down, and send Qwen
calls to the region whose prices the table encodes. Triggered by a 2026-11-14
re-read of the two providers SC1c carried.

**Re-read 2026-11-14 (Groq and Qwen only):**
- **Groq — migrated.** console.groq.com/docs/deprecations: `llama-3.1-8b-instant`
  and `llama-3.3-70b-versatile` shut down 2026-08-16 for free and developer
  accounts (enterprise only now, unpublished price). A BYOK developer key routed
  there got a 404, which `client.py` treats as non-transient, so no failover.
  Now `tier_fast` → `openai/gpt-oss-20b` 0.075/0.30, cache 0.037;
  `tier_balanced`/`tier_powerful` → `openai/gpt-oss-120b` 0.15/0.60, cache 0.075;
  ctx 131072. Prices from the console.groq.com/docs/model/openai/* pages, checked by
  the owner on 2026-11-14. Cache is modelled because
  console.groq.com/docs/prompt-caching lists both models; 0.037 (not 0.0375) is
  what the 20b page shows. `pricing_urls.groq` → console.groq.com/docs/models; the
  refresh block carries the per-tier model pages under `sources`. Refresh stays
  `manual`: OpenRouter's gpt-oss price is the open model across hosts, not Groq's,
  so an `openrouter` mapping would not be a sound comparison.
- **Qwen — re-read, no price change.** alibabacloud.com/help/en/model-studio/model-pricing
  (Singapore): qwen-flash 0.05/0.40, qwen-plus 0.40/1.20 non-thinking, qwen-max
  1.60/6.40 (cache 0.32), all unchanged. `pricing_urls.qwen` fixed to that page
  (`/models` has no prices). **Endpoint switched:**
  https://www.alibabacloud.com/help/en/model-studio/base-url lists
  `dashscope.aliyuncs.com` as China (Beijing) and `dashscope-intl.aliyuncs.com` as
  Singapore, so `base_url` is now `https://dashscope-intl.aliyuncs.com/compatible-mode`
  (`client.py` appends `/v1/chat/completions`, matching the documented
  `.../compatible-mode/v1`). The OpenAI-compatibility page
  (.../compatibility-of-openai-with-dashscope) agrees in its migration note.
- **Provenance.** Table-wide `verified_at` stays 2026-11-01 (the other six were
  not re-read). `verified_by` gained an SC1d sentence; the "CARRIED, NOT RE-READ"
  flags for Groq and Qwen are gone from `verified_by` and `notes` (`groq_2026_11`
  replaced by `groq_lifecycle`), so the listing marks both re-read.

**Downstream:** MCPIZE_LISTING.md regenerated. README and MCPIZE_DOCS provider /
tier tables, tier winners, pricing-page list and the carried sentence updated.
Winners (`route()`, every key, 1000/500, health ignored): fast Groq gpt-oss-20b
(0.000225 vs Qwen qwen-flash 0.00025), balanced Groq gpt-oss-120b, powerful Groq
gpt-oss-120b (0.00045 vs DeepSeek v4-pro 0.00165). **Balanced is an exact tie**
with DeepSeek deepseek-flash (both 0.15/0.60 → 0.00045); `estimate_all_providers`
sorts on cost only and the sort is stable, so prices.json order (groq before
deepseek) decides. Tests updated: cache-support and non-cache tests (Groq now has
cache; OpenAI/Qwen used as the no-cache cases), cache-flip test (Qwen now wins
200K-input fast without cache), listing winners/carried tests, new pins for the
Groq rows and the Qwen host. 413 tests pass (random order, repeated); coverage 96.3%.

**Carried:** Qwen context windows (not shown on the pricing page); the six
providers re-read on 2026-11-01.

**Deferred / follow-ups:**
- ~~**A model-not-found 404 should fail over** instead of ending the request (a
  retired model at one provider should not strand a caller who holds other keys),
  while bad keys (401/403) still do not fail over. Design change in `client.py` /
  the failover loop, not done here.~~ Done in ST6 (`is_model_unavailable_error`,
  404s and model-unavailable 400s).
- **Qwen keys are region-bound.** Callers with a China (Beijing) key now hit the
  Singapore host and will fail. **Documented:** CONNECT.md now asks for a
  Singapore-region key (commit bcd2d2e). Supporting a region per key is still SC4.
- ~~**Tie-break is implicit.** The balanced tie is decided by dict order in
  prices.json. If a deliberate rule is wanted (cache rate, latency), make it
  explicit in `estimate_all_providers`.~~ Done in ST6 (cost, latency,
  provider_id; Groq still wins balanced).
- `notes.caching` and the cache-provider lists in README / MCPIZE_DOCS still say
  Groq bills cache at the full input rate; left for the ST5 merge, which owns that
  text.
- Newer Qwen models (qwen3.7-flash ≤32K tiering, qwen3.7-plus promo ambiguity,
  qwen3.8-max) seen and not adopted; owner decision.
- `region` for Qwen stays `cn` (vendor jurisdiction / `BLOCKED_REGIONS` semantics);
  the Singapore host does not change that without a policy decision. **Decided:
  keep cn (owner, 2026-11-14)** — Alibaba is China-based, so operators with
  `BLOCKED_REGIONS=cn` keep blocking it. Recorded in ST6.

### ST5 — Abuse-resistant health and scoped reads

**Goal:** no single caller can steer provider health for everyone else, while
health still catches real outages; history and spend reads show a caller only
their own records unless the operator opts in to a global view. Plus small
correctness fixes found in the ST4 review.

**Delivered on this branch:**
- **Abuse-resistant health** (`health.py`). History records gain a privacy-clean
  `transient` boolean (in `storage.ALLOWED_FIELDS`, set by `build_record` from
  `log_decision(transient=...)`; the server classifies with
  `client.is_transient_error` at write time). Scoring rules:
  - only successes and transient, provider-side failures (429, 5xx, timeouts,
    connection errors) are scored; 401/403/400/404 are ignored entirely;
  - **legacy records** (no `transient` field): successes count, failures do not.
    Pre-ST5 `error_class` can't reliably separate a timeout from a bad key, so the
    conservative call is to forget pre-ST5 failures at deploy (one window to
    rebuild). An unclassified new failure (`transient: null`) is treated the same;
  - each session contributes at most `HEALTH_MAX_PER_SESSION` (default 5) records
    per provider, newest first (successes too, so one caller can't mask an outage);
  - a provider is unhealthy only when its scored failures come from at least
    `HEALTH_MIN_SESSIONS` (default 2) distinct sessions. Without this a caller
    flooding the shared recent list with its own 429s could push every other
    record out of the scan and leave only its capped failures. Single-user servers
    set it to 1 (since ST6 the default over local stdio);
  - `HEALTH_WINDOW` now counts *scored* records; up to `HEALTH_SCAN_FACTOR`
    (default 4) times as many raw records are read in the same one request, so
    ignored caller errors can't crowd real evidence out.
  `HEALTH_WINDOW`, `HEALTH_MIN_SAMPLES`, `HEALTH_THRESHOLD` work as before.
  `arbitrage_provider_health` keeps `{score, samples, healthy}` and adds
  `sessions`, `failing_sessions` and the new thresholds. Health still reads
  unscoped history internally (`history.read_history(session=None)`), never via
  the tool. No new writes; the Upstash write is still the one background pipeline.
- **Scoped reads by default.** `arbitrage_get_history` / `arbitrage_spend_report`
  without `session` read the shared `anon` session only, never everyone's; with a
  token, that token's records (unchanged). All-sessions view only with the
  operator opt-in `ARBITRAGE_ALLOW_GLOBAL_READS=1`. Responses gain `scope`
  (`session` / `anon` / `all_sessions`). `history.caller_scope()` resolves the
  key; the module docstring now says exactly this. Tool docstrings, parameter
  descriptions, README, MCPIZE_DOCS, SECURITY, SKILL.md, ARCHITECTURE and
  mcpize.yaml updated.
- **Observed model ID.** Confirmed real: the router recorded `completion.model_id`
  (what the provider returned, e.g. a dated snapshot), while
  `refresh.observed_validation` keys on the prices.json model ID, so such entries
  never matched. Observed entries now carry the table's `model_id`, with the
  provider's ID in a separate `served_model_id` (only when it differs).
- **prices.json `notes.caching`** text corrected (Mistral is modelled, OpenAI is
  not). No price changed; `gen_listing.py` reads only the provider-prefixed
  `CARRIED` notes, so the listing is unaffected (`--check` passes).
- **`.coverage` untracked** and coverage outputs added to `.gitignore`.

**Tests:** `tests/test_health.py` (50 bad-key failures from one session never
count; 400/403/404 ignored; bad-key spam can't flood out real evidence;
transient failures across sessions deprioritize; one session's 429 storm is
capped; a window-flooding session can't condemn; success spam is capped too;
legacy and unclassified records; knobs), `tests/test_st5_abuse_and_scope.py`
(end to end through `arbitrage_route_completion`: 401/400/403/404 never
deprioritize, 503/429/timeout/connect outages across sessions do, a one-session
429 storm doesn't; scoped reads: no session sees only anon, never other hashes;
opt-in returns all; scoped reads unchanged; health still reads all sessions),
`tests/test_observed.py` (dated served ID still validates). 452 tests pass
(random order, several runs); coverage 96.6%.

**PARTIAL / deferred:**
- **Not Sybil-proof.** Session tokens are caller-chosen, so a caller rotating
  tokens still looks like several sessions; the cap and the two-session rule stop
  a single caller, not a determined one. Per-key-hash attribution would need a key
  fingerprint in records, which Invariant A rules out today.
- **`anon` is shared.** Every caller without a token reads and writes the same
  `anon` records (and shares one health cap). Documented; a private view needs a
  token.
- **429 is counted as provider-side** as specified, though a 429 can reflect the
  caller's own key quota; the per-session cap and two-session rule bound it.
- ~~**Groq and Qwen re-read** is a separate, human-verified step; not done in ST5.~~
  Done in SC1d (owner-verified Groq prices, Qwen re-read).
- ~~**Single-user servers must set `HEALTH_MIN_SESSIONS=1` by hand** (over stdio
  every call is `anon`, so the two-session rule never fires).~~ Done in ST6: 1 by
  default over local stdio, 2 over HTTP, explicit env wins.

### ST4 — Hosted key safety, savings maths and docs accuracy

**Goal:** a hosted server must never spend its operator's provider keys; the cost
and savings numbers must describe what actually happened; and the docs must say
what the code does. A docs review, checked against the code, found all three.

**Delivered on this branch:**
- **Hosted key safety.** `providers.resolve_api_key` fell back to provider env vars
  (`ANTHROPIC_API_KEY`, ...) whenever a caller omitted a key, so any anonymous
  caller of a hosted server could route completions billed to the operator, and
  `.env.example` told operators to store those keys as MCPize secrets. Rule now:
  caller keys always win; the env fallback applies only over stdio
  (`server.main` marks the process local before `mcp.run(transport="stdio")`) or
  with the explicit opt-in `ARBITRAGE_ALLOW_ENV_KEYS=1`. Never by default over
  HTTP. Every key path (route, stream, estimate, provider status, pricing table)
  goes through this one function. `.env.example` (also renamed from the old
  project name), `mcpize.yaml` and `SECURITY.md` document it.
- **Savings and actual-cost maths.** Response `savings` was the pre-flight estimate
  for the routed winner even after failover, actual cost ignored the cache-read
  discount routing had used, and failed attempts were logged with the estimated
  cost and the decision's savings (inflating spend and saved totals). Now actual
  cost uses `pricing.CostEstimate.compute` (the routing formula, cache split
  capped at the actual input); `savings` compares the provider that answered with
  the most expensive eligible provider, all priced at the actual token counts
  (`savings.vs_provider_id` names the baseline; `estimated_savings` keeps the
  pre-flight figure); failed attempts log cost 0 and saved 0. Same response keys,
  corrected values, two added fields. `history.py` untouched.
- **MCPize listing regenerated.** `scripts/gen_listing.py` writes the pricing block
  of `MCPIZE_LISTING.md` from `prices.json` (2026-11-01), marks Groq and Qwen as
  carried, not re-read, and computes the per-tier winners with `route()`.
  `tests/test_listing.py` fails if the listing drifts. "Semantically equivalent" /
  "clears the tier" claims removed.
- **Docs sweep** (README, ARCHITECTURE, MCPIZE_DOCS, CONNECT, CONTRIBUTING, SECURITY,
  SKILL.md, mcpize.yaml, PIPELINE.md): all 10 router tools with parameters and
  defaults plus the 5 `pricing_*` tools; port 8081; endpoint `/mcp`; Claude.ai
  "Connectors"; prices.json + staleness guard; history durable with Upstash, JSONL
  fallback; cache providers per prices.json; computed tier winners (fast: Groq
  llama-3.1-8b-instant, balanced: DeepSeek deepseek-flash, powerful: Groq
  llama-3.3-70b-versatile, at 1,000/500 tokens with every key); unhealthy behind
  *all* healthy providers; health is global; unscoped history/spend reads return
  every session's records; budgets alert, never enforce; one o200k encoder;
  `pricing_observed` described as the table-price signal it is. PIPELINE.md
  marked superseded.

**Tests:** `tests/test_key_safety.py` (HTTP mode with env keys and no caller keys:
no eligible providers and no request, streaming included; estimate, status and
pricing ignore env keys; opt-in and stdio `main()` enable the fallback; caller
keys win), new hand-computed cases in `tests/test_route_completion.py` (savings at
actual tokens, failover to the baseline and to a middle provider, cache-aware
actual cost and baseline, cache clamp, zero-cost failure logging in summary and
spend report), `tests/test_listing.py`. 371 tests pass (random order, 10 runs);
coverage 96.6%.

**PARTIAL / deferred:**
- ~~**Unscoped reads are not scoped by default.**~~ **Done in ST5:** without
  `session` the history and spend tools read only the `anon` session; global
  reads need `ARBITRAGE_ALLOW_GLOBAL_READS=1`.
- ~~**Health is global, not per user.**~~ **Done in ST5 (abuse-resistant, still
  global):** caller errors no longer count, each session's say is capped, and one
  session alone can't condemn a provider. Not per key hash (see ST5 deferred).
- ~~**Groq and Qwen prices are still carried, not re-read.**~~ **Done in SC1d**
  (2026-11-14): Groq migrated with owner-verified prices, Qwen re-read.
- **Business decisions CR-06 (Pro price / free-Pro boundary) and CR-03
  (liability for "certified")** are the owner's; PRICING_STRATEGY.md,
  TICKER_VISION.md and PRICING_SERVER_BLUEPRINT.md were not touched.
- **Client one-pager** not written.

### ST3 — Budget storage and monthly spend

**Goal:** a budget must never be lost and the month's spend must be right, however
many calls a session makes. Fixes the bug found in ST1.

**The bugs:** (1) a budget was a `__budget__` record inside the capped spend history,
so after ~500 calls it fell out of the read window (and on Upstash LTRIM 0 4999
eventually deleted it) — `route_completion` silently stopped sending budget alerts.
(2) `budget_status` summed only the newest 500 records, so a session with more than
500 calls this month had its spend undercounted. (3) Marker pollution: the marker
reuses `cost_usd` for the budget amount, and `history_summary`, `spend_report` and
`arbitrage_get_history` counted it — a $50 budget showed up as $50 of spend from
provider `__budget__` (provider health already skipped it).

**Delivered on this branch:**
- **Budgets stored apart from history**, behind `get_budget` / `set_budget` /
  `budget_snapshot` on the backend interface. Upstash: `budget:{session}` (one `SET`).
  JSONL: a small JSON file next to the history file (`<history>.budgets.json`,
  default under `/tmp`; override with `ARBITRAGE_BUDGET_FILE`), written atomically.
- **Exact monthly spend.** Upstash: `INCRBYFLOAT spend:{session}:{YYYY-MM}` plus
  `EXPIRE` (70 days) added to the existing single write pipeline; the month comes
  from the record's timestamp. JSONL: a full scan filtered by session and month.
  Semantics unchanged: every record counts by its `cost_usd`, including failed
  attempts (`route_completion` logs those with their estimated cost).
- **One read per `budget_status` on Upstash:** a single pipeline `GET budget`,
  `GET spend counter`, `LRANGE` of the session's newest 500 records (no extra
  request vs ST2). Writes stay in the ST2 background pipeline; everything stays
  best-effort.
- **Backward compatible.** With no dedicated budget, the newest legacy marker is
  used (JSONL: anywhere in the file; Upstash: within the newest 500 records, then
  migrated to `budget:{session}` with `SET NX`). For spend written before deploy
  (no counter yet), Upstash takes the larger of the counter and the history-window
  sum for the month.
- **No more markers:** `set_budget` no longer writes into history, and
  `read_history` filters legacy markers, so summaries, spend reports, get_history
  and health never count them.
- Tests first: `tests/test_budget.py` (40 tests, both backends) — the ST1 500-call
  reproduction failed before the fix (21 of the new tests failed) and passes after;
  >500 calls, list cap, month rollover, legacy fallback/override/migration,
  pre-ST3 spend, request shape and counts, failures swallowed, marker pollution,
  80% / over-budget alerts after 850–1200 calls. 380 tests pass (random order,
  repeated); coverage 96.1%.

**PARTIAL / not done:**
- On Upstash, a legacy budget marker already beyond a session's newest 500 records
  at deploy time is not recovered (it was already lost before ST3); the user has
  to set the budget again.
- In the deploy month, Upstash spend older than the newest 500 records and written
  before the counter existed is not counted (the counter starts at deploy).
- ~~Failed attempts still count their estimated cost toward the budget.~~ Fixed by
  ST4: failed attempts are now logged at cost 0, so they no longer count.

### ST2 — Upstash history off the routing path

**Goal:** a slow or unreachable Upstash must never slow routing down. Before
this, every routed call made its Upstash requests one after another, inline on
the async event loop, each with a 10s timeout: an unscoped health read (one
`SMEMBERS` plus one `LRANGE` per session ever seen, so it grew without bound),
three requests per history write (per failover attempt), and two budget reads.
A healthy Upstash added a few hundred ms per call; an unreachable one could stall
a call, and every other request on the server, for minutes.

**Delivered on this branch (after ST1, so its tests guard the change):**
- **One request per write.** `UpstashBackend.write` sends a single `/pipeline`
  request (per-session LPUSH + LTRIM, global LPUSH + LTRIM, SADD).
- **Short timeout.** `UPSTASH_TIMEOUT_S`, default 2s (was a hard-coded 10s).
- **Background writes.** Upstash writes go through one daemon writer thread
  (bounded queue, in order, drops on overflow rather than blocking). The backend
  is resolved on the caller's thread, so a write always goes where it was
  configured at call time. Reads first wait briefly for this process's pending
  writes, so read-after-write still holds. JSONL stays inline (a fast local
  append). `storage.flush_writes()` drains the queue; it runs at exit and after
  every test.
- **Bounded unscoped reads.** New capped `history:recent` list (5000): health
  scoring and unscoped history are one `LRANGE`, however many sessions exist. Data
  written before the list existed is still read through a pipelined fan-out
  (2 requests) until `history:recent` has records.
- **`budget_status` reads once** instead of twice.
- **Event loop never blocked.** `route()` (health read), budget and history calls
  in `server.py` run via `asyncio.to_thread`.

**Tests:** `tests/test_upstash_nonblocking.py` (request count with 20 sessions,
timeouts and the env override, a write returning before a slow Upstash,
read-after-write, write ordering, queue overflow dropping instead of blocking,
JSONL staying inline, single-read budgets, and an end-to-end check that the event
loop is never stalled for more than 200ms while every Upstash request takes
300ms). ST1's Upstash tests updated to the pipelined contract; its fake REST server
now speaks `/pipeline`. An autouse fixture drains background writes before the
network guard is removed. 340 tests pass (5 random-order seeds); coverage 96.4%.

**PARTIAL / not done:**
- The ST1 budget bug (the budget marker falls out of the 500-record read window)
  was unchanged here. **Fixed in ST3.**
- During the transition after deploy, an unscoped read (health scoring, global
  spend report) sees only `history:recent` once it has any records. Older
  per-session data stays readable per session, but drops out of global views
  until the recent list fills.
- Health snapshots are not cached. With one request per check, caching wasn't
  needed.

### ST1 — Regression test coverage

**Goal:** make the test suite catch regressions in the paths users actually depend
on — real provider adapters, streaming, money maths, key-leak guards, every MCP
tool, the Upstash layer — before refactoring the history/storage layer. Tests and
CI only; no product-code change, no test seams added.

**Why now:** an audit (2026-11-14) found 184 passing tests, but only 29% coverage of
`client.py`, six of nine `server.py` tools never called, the streaming tests mocking
the very code they claimed to test, one test that would turn CI red on 2026-12-16
with no code change (`test_shipped_prices_json_is_fresh`), one test calling the live
OpenRouter feed, and no coverage enforcement in CI.

**Delivered on this branch:**
- **P0 — determinism.** The date-dependent shipped-table test is replaced by
  deterministic ones (the shipped table loads and validates; staleness at fixed
  dates and against a monkeypatched UTC clock). The drift-report test is stubbed
  and asserts real content. New autouse network guard in `tests/conftest.py` fails
  any test that opens a real httpx connection.
- **P1 — adapters, streaming, key leaks.** `tests/test_client.py`: Anthropic,
  OpenAI-compatible (all six) and Gemini over `httpx.MockTransport` — URL, auth
  headers, body (system prompt placement, max_tokens, role mapping), text/token
  parsing, HTTP and transport errors propagating with the right transient class.
  `tests/test_streaming.py`: the real Anthropic/OpenAI SSE parsers and the real
  `server._run_streaming` (text, usage, TTFT, started flag on a mid-body disconnect),
  plus `route_completion` end to end with only HTTP mocked. `tests/test_key_leak.py`:
  Gemini 429 and ConnectError/failover via `route_completion` — the key is in
  neither the response nor the history store.
- **P2 — money, history, budgets, tools.** `tests/test_route_completion.py`:
  hand-computed costs and savings incl. the cached-input split, actual cost billed
  at the succeeding provider's rates, per-attempt history attribution during
  failover, budget alerts at 80% / over budget, previous-month exclusion, latest
  budget wins. `tests/test_server_tools.py`: every tool (incl. `get_pricing` stale
  banner, `check_price_drift` with a proposal), `estimate_cost` with no winner,
  `provider_status` by id / unknown id, input-model validation (bad tier, bounds,
  required fields, extra fields), and the registered tool set.
- **P3 — Upstash and fallbacks.** The real `UpstashBackend._cmd` over a mock
  transport: the exact LPUSH / LTRIM 0 4999 / SADD sequence with the Bearer header,
  list cap, scoped/unscoped reads (newest-first merge, limit, bad JSON skipped),
  500 / timeout / ConnectError swallowed, routing still answering during an Upstash
  outage; `get_backend` with one env var; JSONL ordering/corruption; token-counting
  fallbacks. Weak tests tightened (savings `>= 0`, the tautological observed-emit
  test, the loose stale-override assertion, error-key-only asserts).
- **P4 — CI.** `py_compile` covers every module and script; pytest runs with
  pytest-cov over all product modules and `--cov-fail-under=92`.

**Result:** 184 → 329 tests, all passing (repeated runs, random order). Source
coverage 79% → 96.6% (`client.py` 29% → 98%, `server.py` 66% → 98%, `storage.py`
86% → 100%, `tokens.py` 89% → 100%).

**Bug found — not fixed in ST1 (product change, out of scope); fixed in ST3:** budgets silently vanish.
`get_budget`/`budget_status` only scan the newest 500 history records, so once a
session routes ~500 calls after `set_budget`, the budget marker falls out of the
window: `get_budget` returns None and `route_completion` stops sending
over-budget alerts. On Upstash the 5000-record list cap (LTRIM) eventually deletes
the marker outright. Repro: `set_budget('u', 1.0)`, then 500 ×
`log_decision(..., session='u', actual_cost_usd=0.01)` → `budget_status('u')` is
`None` although $5 was spent against a $1 budget. No test committed for it (it
would fail); fix with the budget-storage change below.

**PARTIAL / deferred:**
- **Upstash non-blocking refactor:** done in ST2 (above), on the same branch.
- Budget storage should move out of the capped spend list (fixes the bug above).
  **Fixed in ST3.**
- The key-leak guard holds because `build_record` and the attempt log keep only
  the text before the first `:` of an error, and httpx messages put `https:`
  before the key. It works, but by accident; a dedicated redaction step would be
  sturdier.
- Not covered: `pricing_server`/`server` `__main__` entrypoints, a few
  `price_history` backend branches, the `GLOBALLY_BLOCKED_REGIONS` env path.
- CI still installs tiktoken, which may download its encoding on first use; tests
  pass with either the encoder or the heuristic.

### SD1 — Skill packaging + MCP-registry distribution (free discovery)

**Goal:** make the server *discoverable*, not just hosted. MCPize hosts the server;
the official MCP registry (`registry.modelcontextprotocol.io`) is the discovery layer
that Smithery and other aggregators ingest. Hosted ≠ discoverable (review CR-07) — the
server is at 0 stars and in no registry. This lists it (pointing at the MCPize
endpoint) and ships a skill so agents know when to use it. Free; the router stays the
funnel. Monetization stays with the pricing/certification layer, out of scope here.

**Delivered on this branch:**
- `skills/cheaprouter/SKILL.md` — free wrapper skill: when/how to use the router tools
  (route/estimate/pricing/health/spend) and the pricing head, BYOK stated. The adoption
  aid; never gated or priced.
- `server.json` — official MCP registry manifest, **remote** server (`remotes`,
  `type: streamable-http`), namespace `io.github.carlosalbertorussell/cheaprouter`
  (GitHub namespace, NOT domain — the endpoint is on mcpize.run, so a domain namespace
  would fail verification; github-oidc only authorizes `io.github.*`). Registers a
  signpost to the MCPize endpoint; hosts nothing.
- `.github/workflows/publish-registry.yml` — publishes via the official `mcp-publisher`
  CLI with GitHub OIDC (no stored secret). Triggers on a `v*` tag or manual dispatch.

**Carlos must do before publishing:** set the real MCPize endpoint in `server.json`
(`remotes[0].url`, ships as `https://YOUR-ENDPOINT.mcpize.run/mcp`). Likely
`cheaprouter.mcpize.run` per the repo's docs pattern, but confirm against the actual
deployment — do not publish a signpost to the wrong address.

**CR-08 (first-call friction) — eval, deferred:** before reading registry conversion,
evaluate removing the MCPize account/key barrier to the first call. The server is
already BYOK, so the MCPize key is the only friction between discovery and a working
first call; if it needs a signup, installs won't convert and the channel gets misread
as "registry doesn't work" rather than "the barrier does." Decision + config, not code.

**Unconfirmed (recorded, not a blocker):** whether Smithery surfaces an ingested
*remote* entry, and with what prominence vs infra-hosted ones. Registry-side ingestion
is documented; Smithery's display behaviour is not.

<details>
<summary>S1 — Spend Analytics (Pro tier foundation) — SHIPPED</summary>

### S1 — Spend Analytics (Pro tier foundation)

**Goal:** Turn the ephemeral JSONL history into durable, queryable spend analytics —
the foundation of the Pro tier. Persist routing records beyond redeploy and expose
aggregate spend/savings analysis per user.

**Why now:** History currently lives at `/tmp/routing_history.jsonl` and resets on
every MCPize redeploy. Without persistence there is no spend tracking to sell, and
no data to build budget alerts on. This is the load-bearing task for monetization.

**Scope:**
- [x] S1.1 — Pluggable history backend: abstract `history.py` behind a storage interface (JSONL local / external store cloud) so the `/tmp` reset stops losing data
- [x] S1.2 — Persistent store integration (Upstash Redis over REST); schema: timestamp, provider, tier, region, token counts, cost, latency, savings — **never keys, never content**
- [x] S1.3 — Per-session attribution: a lightweight opaque session token so a user can query *their* spend without the server holding identity (BYOK-consistent)
- [x] S1.4 — New tool `arbitrage_spend_report`: spend by provider, by tier, by day; total saved vs. baseline; date-range filter
- [x] S1.5 — Budget alerts: `arbitrage_set_budget` + threshold check surfaced in route_completion responses ("you've used 80% of your $X monthly budget")
- [x] S1.6 — Tests: persistence round-trip, session isolation, budget threshold math, key/content-leak guard on the new store
- [x] S1.7 — Docs: MCPIZE_DOCS + CHANGELOG; note Pro-tier framing

**Invariants (check before close):**
- **A** — No API keys or message content in the persistent store, verified by test
- **B** — Session tokens are opaque and hold no PII; a user cannot query another's spend
- **C** — Local stdio mode still works with JSONL (no cloud dependency forced on self-hosters)
- **D** — CHANGELOG updated under [Unreleased]; MCPIZE_DOCS reflects new tools

**Closed 2026-09-04** — storage backend abstraction (Upstash/JSONL), opaque session attribution, `arbitrage_spend_report` + `arbitrage_set_budget` tools, 17 new tests. All four invariants verified; response-content preview removed from the store (invariant A fix).

</details>

---

## Backlog

Prioritized. Top of list = next candidate after S1. Each is a sprint-sized unit.

### Catalog & currency — do in this order (each enables the next)

These three are a dependency chain, not independent picks. Building them out of
order is a trap: a bigger catalog (SC3) is a millstone unless currency is
automated (SC2) first, and automation is pointless until the catalog is not
broken (SC1). The one-model-per-tier limit and the manual staleness burden are
the two forces that fight each other; this sequence resolves them.

- **SC3 — Multi-model catalog expansion.** Only safe *after* SC2 makes currency
  cheap. Today each tier is one model per provider — you can't express "this
  provider has three good options at different prices" (e.g. Mistral Large now
  undercuts Mistral Medium; DeepSeek V4 Flash beats mid-tier models). Two parts:
  (a) let a provider expose **multiple models per tier** (or fold into S7 capability
  scoring and drop rigid tiers), and (b) add newer models across the current eight
  providers. Comprehensiveness is the payoff, but it only stays honest because SC2
  keeps it current automatically. Depends on SC2. **Part (a) done 2026-11-23** — see
  "SC3a — Multiple models per tier" under Active (list tiers, per-model ranking and
  failover; no price or model changed). **Part (b) done for this round 2026-11-23
  as SC3b** — see "SC3b — Newer models (owner-verified 2026-11-23)" under Active (six
  models for Anthropic, OpenAI and Gemini; no tier winner changed). Later rounds
  repeat it as providers release models; held for now: qwen4-max (thinking default),
  zai-glm-5-3-flash (owner said no). qwen3.7-flash was added in SC1g (2026-12-25). Deliberately NOT about adding
  new providers — that's separate and mostly stays deferred (see below). **KPI-coverage driver (2026-09, see PRICING_STRATEGY.md):** if the pricing data is positioned as financial-KPI intelligence, SC3's target list explicitly adds the financially-material players — major labs' full lineups and the cloud gateways (Azure OpenAI / AWS Bedrock / Google Vertex, in scope here as KPI-coverage targets even though deferred as routing targets) — because a KPI series that omits them is incomplete as market intelligence. Rationale shifts from 'more arbitrage' to 'citable coverage'; timing unchanged (still behind SC2).

- ~~**SC1c — Catalog-wide "cheapest current" pass (deferred from SC1b, 2026-10-12).**~~
  **Done 2026-11-01** — see "SC1c — Catalog-wide sweep + OpenAI migration" under
  Closed (Anthropic 5.5, OpenAI GPT-6, Mistral Large 4, grok-4.7 adopted).
- ~~**OpenAI migration (urgent-ish, deferred from SC1b).**~~ **Done 2026-11-01 in
  SC1c:** migrated to gpt-6-luna / gpt-6.1-terra / gpt-6.1-sol (see its Closed entry);
  cache-read rates modelled in SC1e.
- **Catalog hygiene found in SC1b (small, no decision of substance) — PARTIAL.**
  - ~~Model cache pricing for Mistral (Small 4 $0.015, Large 3 $0.05).~~ Done
    (modelled since SC1c, Small 4 0.015 / Large 4 0.07; re-checked in SC1e).
  - ~~Refresh `context_window` values that drifted (grok-4.3 1M vs 131072; Mistral
    Small 4 and Large 3 256k vs 32000/128000).~~ Done in SC1e.
  - **Still open:** qwen-flash/qwen-plus implicit cache (20% of input), today billed
    at the full input rate.
  - **Still open:** pin Mistral to dated ids (`mistral-small-2603`,
    `mistral-large-2512`). SC1e's `mistral` note records what the `-latest` aliases
    resolve to (Small 4, Large 4); the ids themselves are still the aliases.

- **SC4 — Variable / jurisdictional pricing schema.** The one-price-per-model
  schema flattens away real, structured price variation that the arbitrage engine
  should be *using*, not ignoring. Three axes found during the SC1 verification
  (2026-09-05), each large enough to flip a routing decision:
    - **Time-of-day** — DeepSeek bills peak (01:00–04:00, 06:00–10:00 UTC) at ~2x
      off-peak. SC1 encodes off-peak (the conservative, typical case) and notes it;
      SC4 would let routing send cost-tolerant work to DeepSeek off-peak.
    - **Region / jurisdiction** — same model, different price by endpoint. Qwen
      prices differ across Singapore / Beijing / Tokyo / Frankfurt / Virginia;
      OpenAI adds a **10% data-residency uplift** on regional endpoints for models
      released on/after 2026-03-05. This is the jurisdictional axis: a request's
      required data residency changes which provider is actually cheapest.
    - **Long-context tier** — Gemini, Anthropic, Grok, and OpenAI's flagships all
      apply a higher meter once a prompt crosses ~200K tokens (often ~2x). SC1
      encodes the standard-context rate; SC4 would apply the cliff by request size.
  **Threshold-gated:** model a variation only when it's large enough to change a
  routing decision (DeepSeek's 2x qualifies; a 5% regional wobble does not) — else
  we rebuild the sprawl-vs-currency problem the whole chain is disciplined against.
  Touches the prices.json schema and CostEstimate.compute, so it composes with S3
  caching and S1 savings. **Best sequenced after SC2** — a programmatic feed that
  already reports these variations tells us which are worth modelling, rather than
  hand-encoding time-of-day/region tables that then go stale. Depends on SC2;
  natural sibling of SC3.
  **Part (a) done (SC4a, see Active):** schema and engine for time-of-day
  (`time_bands`) and prompt-size (`prompt_tiers`) bands, absolute prices, one kind
  per model, applied to routing, actual cost and savings at one captured instant;
  plus context-window eligibility. No band data. **Part (b) done for this round
  (SC4b, 2026-12-25, with SC1g; see Active):** owner-verified DeepSeek peak bands,
  long-context prompt tiers on Haiku 5.5, the OpenAI rows, Gemini 3.1 Pro, Grok and
  qwen-flash/qwen-plus, and qwen3.7-flash added with its tiers. Later rounds repeat
  it as providers change their bands.
  **Region / jurisdiction moves to SC6** (deferred); OpenRouter has no band data, so
  bands stay human-verified.

- **SC5 — Caller price overrides (BYO cheaper price).** BYOK already lets a caller
  bring their own *key*; SC5 lets them bring their own *price*. An optional
  per-request `price_overrides` map (`{provider: {input_price_per_1m, output_price_per_1m,
  cached_input_price_per_1m}}`) replaces the table's list price **for that request's
  cost ranking only**, when the caller has a better rate (negotiated/enterprise,
  promo, spot/aggregator discount, credits). Serves the arbitrage thesis directly:
  if you've negotiated DeepSeek to half list, cheaprouter should route to it more
  aggressively because for *you* it's even cheaper. Caller-supplied, per-request,
  never stored (same as keys). Response flags which providers used a caller price
  vs the table.
  **Staleness-guard interaction (the subtle part):** an overridden provider's price
  is self-certified-current, so it doesn't need the table. Rule: override providers
  bypass the S4a guard *for themselves*; if **all** eligible providers are overridden
  the request routes even on a stale table (the table isn't used); but a **mixed**
  request (some overridden, some relying on the table) still refuses when stale —
  comparing fresh caller-prices against stale table-prices is exactly the
  indefensible mix the guard exists to prevent.

- **SC6 — Data-residency constraints (declared, not detected).** A first-class
  `data_residency` constraint (e.g. `"eu"`) that hard-filters the eligible pool to
  providers whose jurisdiction satisfies it, and **refuses** (like the stale-price
  guard) if none qualify — never silently falling back to a non-compliant provider.
  Stronger and clearer than the incidental `allowed_regions`/`region` tag: it reads
  as "these tokens must only go to <jurisdiction> providers." Response shows each
  candidate's jurisdiction so the decision is auditable.
  **Honest boundary — load-bearing, must be documented plainly:** cheaprouter
  **enforces the constraint the caller declares; it does NOT detect personal data
  and does NOT constitute legal compliance.** It cannot inspect content to know a
  request contains PII — by design, the privacy model never touches message
  content. The caller (who knows their data) declares the constraint; cheaprouter
  honours it or refuses. Anything claiming auto-PII-detection would either break the
  privacy invariant or be compliance theater. Bridges toward the Enterprise-tier
  gateways (Azure/Bedrock/Vertex regional endpoints give the legally-adequate
  residency guarantees a raw provider API doesn't). Relates to SC4 (jurisdictional
  pricing).

- ~~**SC7 — Freshness SLA / auto-refresh loop.**~~ **Done 2026-11-20** — see
  "SC7 — Daily drift check and expiry warning" under Active (daily threshold-gated
  drift PR + expiry issue; fast-track and the second-proxy cross-check deferred).
  Original entry kept below for the rationale.
  The "best execution" question:
  guarantee routing is always against near-current prices *without* per-call
  polling. Per-call polling is the wrong mechanism and is explicitly rejected: it
  adds hundreds of ms–seconds of blocking I/O to the hot path (undoing S5's TTFT
  work) to catch a change that, for LLM pricing, happens on the order of **weeks,
  not seconds** — LLM API prices are near-static between infrequent discrete
  repricing events, so real-time polling fetches identical numbers thousands of
  times for almost no benefit, at high latency/rate-limit/provenance cost. It also
  replaces verified, auditable prices (the whole S4a/SC1 basis of a defensible
  savings figure) with unprovenanced live scrapes — *worse* execution, not better.
  The correct design is a **freshness contract**, most of which already exists:
  route only on known-current verified prices (SC1), refuse rather than route on
  stale ones (S4a guard), check drift out-of-band (SC2), let callers inject a live
  price per request (SC5). SC7 tightens the one loose loop: today drift-checking is
  on-demand/weekly and doesn't close the loop (SC2 proposes, never auto-writes, to
  keep provenance). SC7 adds a **scheduled daily drift check that auto-surfaces
  significant drift** — opens a PR with the proposed update (human still merges, so
  provenance holds), or, if feed-provenance is explicitly accepted for a provider,
  fast-tracks it — so a real price change is caught within a day, not whenever
  someone remembers. Bounded, threshold-gated (only significant drift), zero hot-path
  latency. **Optional cross-check:** a second automated proxy (e.g. a Price-Per-Token
  MCP) to flag where OpenRouter's routed price diverges from provider-direct — two
  disagreeing proxies are more informative than one (cf. the o3 $2/$8-vs-$10/$40
  conflict that correctly triggered manual verification). Depends on SC2.

- **SC8 — Autonomous verification agent.** The piece that makes tending the price
  data *autonomous* — turning "will I keep this current for years?" from a grind
  into a background process with the human as light-touch overseer. It is the
  automatable version of the manual verification pass run on 2026-09-05 (search
  provider pages, cross-check, flag conflicts, propose updates), turned into a
  scheduled agent.

  **Where it sits (settled): GitHub Actions, NOT inside the MCP servers.** The
  router/pricing servers are stateless request-response processes that hold
  nothing and do one thing; an always-on agent embedded in them would break that
  model and need write-back credentials. The agent is a *separate* scheduled
  process — the servers *serve* the data, the agent *tends* it. GitHub Actions is
  the right home because: (a) it's already where SC7's schedule lives; (b) its
  output is "open a PR," landing changes exactly where human approval already sits
  (the merge) — no new trust surface; (c) **git is the audit log** — every
  proposed change is a commit + diff + timestamp + cited source in the PR body,
  the immutable provenance trail the certified thesis needs, for free; (d) it
  reads *public* pricing pages, so it needs **no provider keys** — zero
  secret-handling risk; (e) zero infrastructure/uptime/bill. Scheduled (daily),
  not real-time — correct, because prices move weekly (SC7).

  **What it does (autonomous half):** on a daily cron — run the SC2 drift check
  (OpenRouter feed), fetch the relevant provider pricing pages, verify each
  flagged change against the page, append confirmed movements to `price_history`,
  and **open a PR** proposing the update with the source cited. `scripts/
  verify_agent.py` reuses `refresh.py`'s drift machinery + page reads;
  `.github/workflows/verify-prices.yml` schedules it.

  **The auto-verify-vs-escalate rule (the crux):** the agent classifies each
  finding.
    - **auto-verify** — the OpenRouter feed and the provider page *agree* on a
      changed number → PR labelled `price-update:auto-verified`, cited, a quick
      human merge.
    - **escalate** — sources *conflict* (o3 case), a model ID is *retired* (needs
      a replacement judgment), or a provider does something *structurally new*
      (DeepSeek-style peak/off-peak → methodology work) → PR labelled
      `price-update:needs-judgment`, describing the ambiguity, NOT a number to
      rubber-stamp. Optionally a human invokes an on-demand agent session
      (Cowork/Claude Code) to reason through it — the smart part, human-triggered.

  **Hard safeguards (keep "no invented prices" intact even with an agent in the
  loop):**
    1. The agent **proposes via PR, never writes verified prices directly.** The
       `verified` tier only advances on a **human merge** — the agent can propose
       all day but can never *certify*.
    2. A stale-but-safe number beats an auto-scraped wrong one — on any doubt
       (page format changed, extraction uncertain, sources disagree) it
       **escalates, never guesses**.
    3. No provider keys, no paid calls — reads public pages only.
    4. It runs on the `verified`/`proxy` provenance tiers only; it never touches
       the `observed` tier or any content/keys (nothing to touch — it's a
       separate process from routing).

  **Why this matters strategically:** the automation boundary (autonomous
  mechanical tending vs. irreducible human judgment) is the *same line* as
  free-tier-vs-certified and automatable-vs-attestation. The agent does the ~95%
  grind (gather/verify/propose); the human does the ~5% that *is* the value
  (**95/5 is ESTIMATED, not measured — CR-05; measure it once SC8 runs**)
  (vouch, resolve ambiguity, own the methodology) — which is exactly the
  high-leverage senior work, not the drudgery. This is what makes the
  first-mover-via-trust thesis viable for a high-opportunity-cost operator: the
  reference tends itself and calls a human only for judgment. Depends on SC2
  (drift machinery) and pairs with SC7 (the schedule it runs on); SP1b's
  `price_history` is where confirmed movements accrue. Needs `workflow` scope to
  land the Action.

  **Honest limit:** autonomous ≠ unattended. The agent will sometimes misread a
  page; escalations still need a human; and "who owns the methodology" is a real
  (if light) ongoing responsibility. It converts a daily data-ops job into a
  light-touch oversight role — not into zero work.

**Note — no single source of pricing truth exists, by design of the market.**
Pricing ground-truth is federated: it lives on 8 provider pages, in 8 formats,
changing on 8 schedules. There is no consolidated tape for LLM tokens. OpenRouter
(SC2) is the best unified *proxy* but is not ground truth (it prices its own
routed rate, and can't see DeepSeek peak/off-peak, Qwen regions, or context
cliffs — SC4's remit). Aggregator/tracker sites are secondary and occasionally
conflict. The chosen architecture is therefore correct for a federated market:
a fast automated proxy (SC2) for breadth + per-provider manual verification for
authority and the proxy's blind spots + caller overrides (SC5) for live prices.

### High value — extends the arbitrage thesis




- **S10 — Semantic response cache.** A cache *in front of* routing: if the same or a
  near-identical prompt was answered recently, return the cached response and skip the API
  call entirely — the cheapest token is the one never spent. Largest potential saving of
  anything in the backlog, and the most novel; also the most complex, with correctness and
  staleness trade-offs to design carefully. A sprint on its own. Distinct from S3, which is
  provider-side prompt caching.

### Moderate value

- **S6 — Batch API routing.** OpenAI and Anthropic batch endpoints run ~50% cheaper for
  async work. Add a batch tier to routing for latency-tolerant jobs.

- **S7 — Quality/capability scoring.** Tiers are hand-mapped today. Layer a benchmark
  signal per model so routing can weigh capability, not just price — a `min_quality`
  constraint alongside cost.

- **S11 — Per-request cost ceiling.** A `max_cost_usd` parameter that refuses to route if
  even the cheapest eligible provider would exceed it — a hard guardrail, not just the
  soft budget alert from S1. Pairs naturally with the S1 budget work.

- **S12 — Structured-output / tool-calling passthrough.** Many callers need JSON mode or
  function calling. Routing must account for which providers support it at which tier, or
  it will route to a provider that can't honor the request. Adds a capability constraint
  to the eligibility filter.

- **S13 — Weighted cost-quality routing.** Instead of pure cheapest, a tunable knob:
  "cheapest within X% quality of the best." Depends on S7 quality scoring landing first.

- **S14 — Multi-key rotation per provider.** For heavy users hitting rate limits:
  round-robin across several keys for the same provider. Niche but real; must preserve the
  BYOK no-storage invariant (keys still arrive per request).

### Deferred / out of scope

**Considered providers (evaluated for the token-priced core, declined — reasons on record so they don't resurface):**

- **Manus** — autonomous agent platform, **credit-based** pricing (bundles LLM tokens + VM + browser + third-party calls into one opaque unit). No per-token cost to compare; breaks the cost model, the price table, and the S4a staleness guard. If ever pursued, it's a separate "agent tier" with its own complexity-based cost basis, **not** a token-priced provider. (Declined at project start and again 2026-09-05.)
- **MS Copilot / Azure** — two different things. The **Copilot product** (M365 Copilot, Copilot Studio) is seat-licensed SaaS with no per-token price — can't fit the engine, same class as Manus. **Azure OpenAI / AI Foundry** *is* a real per-token API, but it re-serves models cheaprouter already reaches directly (GPT, Claude) at a compliance premium, with non-BYOK auth (resource endpoints + deployment names + Azure AD). Its value is data residency / BAA / EU tenancy, not price — an **Enterprise-tier gateway feature**, not a cheapest-token catalog entry. Lives with the enterprise gateways below.
- **Hermes Agent** (Nous Research agent framework) — MIT agent framework, BYOM: "you pay whatever the underlying LLM provider charges." It's a **consumer** of routers like cheaprouter, not a provider to add. Manus-class no.
- **Nous Hermes *models*** (Hermes 4 70B/405B etc.) — these DO fit the cost model (per-MTok, OpenAI-compatible, e.g. Hermes 4 70B $0.13/$0.40). But they're cheap open-weight models in the same lane Groq occupies, and their best prices come *through* aggregators (Nebius, OpenRouter). So they're a good **SC3 candidate — the first solid one — reached via the SC2 OpenRouter source**, not a standalone ninth provider to hand-verify. Yes, but later and through the catalog-expansion path, not now.

The through-line: a provider joins the core only if it's **token-priced and adds model or price coverage we don't already have**. Agent/credit platforms fail the first test; gateways and same-lane hosts fail the second.

- **New providers** (distinct from SC3, which expands models *within* the current
  eight). These stay deferred unless a specific need pulls one in:
  - Chinese labs beyond DeepSeek/Qwen — Moonshot (Kimi K2), Zhipu (GLM),
    ByteDance (Doubao). Same deferral as the project's first scoping decision.
  - Enterprise gateways — AWS Bedrock, Azure OpenAI, Google Vertex. Only if the
    Enterprise tier becomes real; then they're a data-residency *feature*, not a
    catalog entry.
  - Other open-model hosts — Together AI, Fireworks. Groq already covers this lane.
  - OpenRouter is the one exception, but as a *pricing source* (SC2), not for
    model coverage — see the Catalog & currency block.
  The value is a curated apples-to-apples set, not maximum coverage: every added
  provider is another price to keep current every 45 days.
- Multi-modal routing (images, audio) — different cost model, revisit if demand appears
- Fine-tuning / model management — separate product
- Agentic orchestration — that's what clients build *on top of* cheaprouter, not this layer

---

## Closed

- **SC1c — Catalog-wide sweep + OpenAI migration** (2026-11-01) — full re-read of all 8 providers' current pricing pages, triggered by verifying model-update status. Prompted by the OpenAI EOL the staleness guard was blind to (gpt-4o snapshot shut down 2026-10-23). **Re-read & changed:** OpenAI — gpt-4o-mini/gpt-4o/o3 all deprecated and off the pricing page → migrated to `gpt-6-luna` (0.10/0.50), `gpt-6.1-terra` (1/5), `gpt-6.1-sol` (2/10); cache not published, omitted; context_window carried. Did NOT adopt gpt-5.6-sol (promo price to ~2026-11-21). Mistral — Large 3→Large 4 (0.5/1.5 → 0.7/2.1), Small 4 / Large 4 cache now modelled (0.015 / 0.07). DeepSeek — `deepseek-v4-flash` renamed `deepseek-flash` (off-peak price identical). Grok — powerful `grok-4.6`→`grok-4.7` (same 2/6/0.5, newer flagship); 4.3 still listed, unchanged. **Re-read, no change:** Gemini (3.1-flash-lite 0.25/1.5 and 3.1-pro-preview 2/12 still current; gemini-4-argon on promo, not adopted). **Carried, NOT re-read (flagged):** Groq (marketing pages have no prices; needs console.groq.com); Qwen (names moved to qwen3.8-flash/qwen3.7-plus/qwen3.8-max but no prices published; carried). verified_at=2026-11-01, guard good to 2026-12-16. Tests updated (deepseek id, OpenAI cache now unmodelled); 183 pass. **STRONG follow-up:** Anthropic 4.x is now LEGACY — 5.5 is much cheaper (Haiku 5.5 0.10/0.50 vs 1/5 — ~10x; Sonnet 5.5 2/10; Opus 5.5 4/20) but claude.com/pricing doesn't expose the 5.5 API model IDs; migration needs verified IDs. 4.x kept (still listed/working). Remaining deferred: Groq/Qwen priced re-read; Anthropic 5.5 migration; the SC9 lifecycle tracker (this EOL was caught only by a manual check).
- **SC1b — Price refresh before expiry** (2026-10-12) — table was due to expire 2026-10-20 with five rows on models no longer on their provider's pricing page. Applied Carlos's decisions: gemini tier_fast `gemini-3.5-flash` (never existed; its prices were 3.5 Flash-Lite's) → `gemini-3.1-flash-lite`; grok tier_fast `grok-4.1-fast` → `grok-4.3`; OpenAI gpt-4o-mini / gpt-4o / o3 kept and priced from their model pages. Ambiguities resolved: gemini powerful id → `gemini-3.1-pro-preview`; qwen-plus output at non-thinking rate (2.4 → 1.2); Mistral Small direction read from the labelled pricing table. Re-read all 21 rows against provider pages; real finds: o3 cache-read 0.20 → 0.50, qwen-max cache 0.25 → 0.32 (provider's 20%-of-input rule). verified_at=2026-10-12, guard good to 2026-11-26. Docs (README, MCPIZE_DOCS tiers, MCPIZE_LISTING table — the latter also stale since PR #47) brought in line. No test asserted these ids/prices; 183 pass. Deferred to backlog: catalog-wide pass (SC1c), OpenAI migration, catalog hygiene.
- **SC2 — Programmatic price source (OpenRouter feed)** (2026-09-05) — refresh.py drift-checks 6 providers (Anthropic/OpenAI/Gemini/Mistral/DeepSeek/Grok) against OpenRouter's public /api/v1/models feed; one shared fetch, per-token->per-1M conversion, cache-read compared. Groq+Qwen stay manual (documented). Missing IDs / feed outage -> fetch_failed, never bad data. Currency now automated for most of the catalog instead of a 45-day manual chore. 8 tests (mocked feed; sandbox blocks openrouter.ai, runs live on MCPize).
- **SC1 — Catalog refresh** (2026-09-05) — verified all 8 providers against current pricing; the table is current again so the deployed server routes instead of refusing. Replaced 4 providers' retired model IDs (Gemini, DeepSeek, Grok, Qwen) that would fail at call time; corrected all stale prices (Anthropic Opus $15/$75→$5/$25, all Mistral, o3 $10/$40→$2/$8). Cheapest-current-per-tier rule; Mistral Medium dropped (Large now cheaper). DeepSeek off-peak, Qwen Singapore, standard context — variance noted for SC4. verified_at=2026-09-05, guard now fresh. 6 stale-premise tests updated (shipped table is now fresh, not stale); Gemini gained verified cache pricing. 130 tests pass.
- **S5 — Streaming completions** (2026-09-05) — route_completion 'stream' option consumes the provider SSE stream (anthropic + openai formats; gemini falls back). Streaming client layer (stream_provider/stream_supported). Reports time_to_first_token_ms. Failover is pre-first-token only — a mid-stream error is terminal (tagged _cheaprouter_stream_started), never retried, since partial output may be committed. MCP returns one final result; this is server-side streaming from the provider, not an MCP-level token stream. 7 tests.
- **S3 — Prompt-caching awareness** (2026-09-05) — cost model prices cache-hit input tokens at each model's cache-read rate; cached_input_tokens hint on get_pricing/estimate_cost/route_completion. cached_input_price_per_1m in the table for anthropic/openai/deepseek; others bill cache tokens at full input rate (never advantaged). Can flip the winner on cache-heavy loads (proven: DeepSeek beats Groq at tier_fast under heavy caching). Estimates report cache_supported. Inherits S4a staleness. 10 tests.
- **S4b — Price refresh path** (2026-09-05) — refresh.py + arbitrage_check_price_drift compare fetchable prices to the table and report drift (match/drift/fetch_failed/manual); propose_updated_table() builds a review candidate but never writes prices.json or advances verified_at. Per-provider 'refresh' strategy in prices.json (json_api|manual); all manual today (no verified programmatic source — no invented prices). scripts/refresh_prices.py for CI/cron. 9 tests. Clears the S4a guard via reviewed diff, not blind editing.
- **S4a — Price-table staleness guard** (2026-09-05) — prices moved from hardcoded literals to a versioned prices.json with provenance; pricing_table.py loads/validates (fails loudly, no silent default) and exposes verified_at / age_days / is_stale. Routing + estimation REFUSE when stale (older than max_age_days=45); get_pricing + provider_status warn but still return. ARBITRAGE_ALLOW_STALE_PRICES=1 override. scripts/check_prices.py wired into CI (non-blocking price-freshness job + weekly cron). Every response carries a price_table block. Protects S1's savings figure. 20 tests. NOTE: shipped table is ~432 days old, so the deployed server refuses routing until prices are re-verified — intended, flagged in the PR.
- **S2 — Automatic failover** (2026-09-05) — on a transient error (429/5xx/timeout) route_completion retries the next provider in ranked order, up to max_failover (default 2). Non-transient errors (bad key/request) never fail over. Each failed attempt feeds S8 health. Response reports failed_over + attempts. router exposes ranked_pool; client has is_transient_error. 18 tests. Completes the health/failover pair with S8.
- **S8 — Provider health tracking** (2026-09-05) — recent failures deprioritize a provider in routing (behind healthy providers of similar price, never excluded; an all-unhealthy pool still returns the cheapest). New `arbitrage_provider_health` tool; `route_completion` gains a `health_aware` toggle and reports `deprioritized_providers`. health.py reads history metadata only. 10 tests. Precursor to S2 failover.
- **S1 — Spend Analytics** (2026-09-04) — durable session-scoped spend tracking, spend report + budget tools, pluggable Upstash/JSONL backend. Foundation of the Pro tier. Full detail in the collapsed block under Active.
