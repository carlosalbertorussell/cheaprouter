"""SC3a regression: the shipped prices.json routes exactly as it did before
multiple models per tier existed.

tests/fixtures/shipped_routing_snapshot.json was generated from the pre-SC3a
code (commit 213ec79) over a grid of tiers, volumes, cache splits, key sets,
latency sensitivity and region filters. Each case records the winner, the
ranked failover pool, the full estimate order, the exclusions and the savings.
The projection keeps only fields that existed before SC3a, so keys SC3a adds
(ranked_entries, excluded[].model_id, savings.vs_model_id) do not affect it.

Never regenerate the fixture to make this test pass: a difference means the
shipped table now routes differently, which SC3a must not do.

SC3b added six models to the shipped table (SC3B_MODELS). The pre-SC3a fixture
is kept as it was, and pinned three ways:
- the shipped table with the six SC3b models stripped out still matches it
  exactly (SC3a's guarantee, on the table it was made for);
- the shipped table itself keeps every winner, ranked pool and deprioritized
  list, and its estimate order with the SC3b models removed is the old order.
  What it does change is checked exactly: the extra estimates are the SC3b
  models'. Exclusions and savings are identical across the grid, because the
  savings baseline is the most expensive *other* provider, each represented by
  its cheapest model (SC3a review fix 3), and no SC3b model is its provider's
  cheapest at these cache splits (gpt-6.2-sol ties gpt-6.1-sol and loses the
  model_id tie-break). Savings move only where gemini-4-neon undercuts
  gemini-3.1-pro-preview (tier_powerful, more than ~95% cached), pinned in
  test_sc3b_savings_move_only_through_gemini_4_neon;
- tests/fixtures/shipped_routing_snapshot_sc3b.json, generated once from the
  SC3b table (`python tests/test_shipped_routing_snapshot.py sc3b`), pins its
  full routing so any later change shows up. Same rule: never regenerate it to
  make a test pass.

SC1f (2026-12-08, owner-checked) repriced Groq and dropped Mistral Small 4's
cache rate (PRE_SC1F holds the old values). That is a genuine price change, so
routing moved; both historical fixtures stay as they were and are pinned
against pre_sc1f(table), the shipped table with exactly those old values put
back. Everything above about SC3b is therefore checked on the table SC3b was
made on. tests/fixtures/shipped_routing_snapshot_sc1f.json, generated once from
the SC1f table (`python tests/test_shipped_routing_snapshot.py sc1f`), pins the
shipped table's full routing from here on, and
test_sc1f_changes_only_groq_and_mistral_small_rows checks that the only
estimate rows SC1f touched are those three models'.

SC4a added two things, and both fixtures stay byte-identical:
- price bands (time of day, prompt size). The shipped table has none, so it must
  price and route exactly as before at ANY clock: the grid is re-run at several
  fixed instants (weekday peak hours, band boundaries, a weekend) against the
  same fixtures;
- context-window eligibility: a model whose context_window is smaller than the
  request's input + output tokens is excluded. The grid's 200000/500 and
  20/50000 volumes exceed Groq's and Qwen's windows (131072; qwen-max 32000),
  so those cases DO change, by design (the provider would reject the request).
  The fixtures are compared on the shipped table with every window lifted
  (`unlimited_windows`), which pins that pricing, ranking and savings are
  untouched; test_context_window_changes_only_what_cannot_fit pins, case by
  case, that the real table differs from that only by dropping the models that
  can't fit, and counts the cases that change. Every 1000/500 case is identical.
Combined (SC4a merged after SC1f): the historical fixtures are compared on
pre_sc1f(table) with every window lifted; the SC1f fixture, and SC4a's
any-clock check, on the current table with every window lifted.

SC1g + SC4b (2026-12-25, owner-verified) added the first band data (prompt tiers
on eleven models, DeepSeek peak time bands), qwen3.7-flash in Qwen's tier_fast
and qwen-plus's 1M context window. Routing moves, by design. The three historical
fixtures stay as they were and are pinned against pre_sc1g(table), the shipped
table with exactly those changes undone (and pre_sc1f on top for the older two);
SC4a's any-clock check still holds there. tests/fixtures/
shipped_routing_snapshot_sc1g.json, generated once from the SC1g table
(`python tests/test_shipped_routing_snapshot.py sc1g`, windows lifted, priced at
the fixed off-peak SNAPSHOT_CLOCK), pins the shipped routing from here on. At
peak the shipped table must route exactly as the same table with DeepSeek's base
prices replaced by its peak prices; test_sc1g_changes_only_banded_rows_and_adds_
qwen37_flash checks, against the SC1f fixture, which estimate rows moved.
"""

import copy
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

import providers
from pricing_table import tier_models
from router import route

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "shipped_routing_snapshot.json"
FIXTURE_SC3B = Path(__file__).resolve().parent / "fixtures" / "shipped_routing_snapshot_sc3b.json"
FIXTURE_SC1F = Path(__file__).resolve().parent / "fixtures" / "shipped_routing_snapshot_sc1f.json"
FIXTURE_SC1G = Path(__file__).resolve().parent / "fixtures" / "shipped_routing_snapshot_sc1g.json"

# The models SC3b (2026-11-23) added, by provider and tier.
SC3B_MODELS = {
    ("anthropic", "tier_powerful"): ["claude-fable-5-2"],
    ("openai", "tier_powerful"): ["gpt-6.2-sol", "gpt-6.2-astra"],
    ("gemini", "tier_fast"): ["gemini-3.5-flash-lite"],
    ("gemini", "tier_balanced"): ["gemini-4-hydrogen"],
    ("gemini", "tier_powerful"): ["gemini-4-neon"],
}
SC3B_IDS = {m for ms in SC3B_MODELS.values() for m in ms}

# SC1f (2026-12-08): the rows it repriced, as (provider, tier) -> (model_id,
# {field: (value before SC1f, value after SC1f)}). None means the field is absent.
PRE_SC1F = {
    ("groq", "tier_fast"): ("openai/gpt-oss-20b", {
        "input_price_per_1m": (0.075, 0.17), "output_price_per_1m": (0.3, 0.36),
        "cached_input_price_per_1m": (0.037, 0.09)}),
    ("groq", "tier_balanced"): ("openai/gpt-oss-120b", {
        "input_price_per_1m": (0.15, 0.33), "output_price_per_1m": (0.6, 0.71),
        "cached_input_price_per_1m": (0.075, 0.17)}),
    ("groq", "tier_powerful"): ("openai/gpt-oss-120b", {
        "input_price_per_1m": (0.15, 0.33), "output_price_per_1m": (0.6, 0.71),
        "cached_input_price_per_1m": (0.075, 0.17)}),
    ("mistral", "tier_fast"): ("mistral-small-latest", {
        "cached_input_price_per_1m": (0.015, None)}),
}
SC1F_IDS = {mid for mid, _ in PRE_SC1F.values()}

# SC1g + SC4b (2026-12-25): the price bands added, by model_id (on every row of
# that model), exactly as prices.json holds them.
def _tier(above, i, o, c=None):
    t = {"above_input_tokens": above, "input_price_per_1m": i, "output_price_per_1m": o}
    if c is not None:
        t["cached_input_price_per_1m"] = c
    return t


def _peak(i, o, c):
    return [{"name": "peak", "days": ["mon", "tue", "wed", "thu", "fri"],
             "start_utc": start, "end_utc": end, "input_price_per_1m": i,
             "output_price_per_1m": o, "cached_input_price_per_1m": c}
            for start, end in (("01:00", "04:00"), ("06:00", "10:00"))]


SC4B_PROMPT_TIERS = {
    "claude-haiku-5-5": [_tier(100000, 0.5, 2.5, 0.05)],
    "gpt-6-luna": [_tier(272000, 0.2, 0.75, 0.02)],
    "gpt-6.1-terra": [_tier(272000, 2.0, 7.5, 0.1)],
    "gpt-6.1-sol": [_tier(272000, 4.0, 15.0, 0.2)],
    "gpt-6.2-sol": [_tier(272000, 4.0, 15.0, 0.2)],
    "gpt-6.2-astra": [_tier(272000, 16.0, 60.0, 0.8)],
    "gemini-3.1-pro-preview": [_tier(200000, 4.0, 18.0, 0.4)],
    "grok-4.3": [_tier(199999, 2.5, 5.0, 0.4)],
    "grok-4.7": [_tier(199999, 4.0, 12.0, 1.0)],
    "qwen-flash": [_tier(256000, 0.25, 2.0)],
    "qwen-plus": [_tier(256000, 1.2, 3.6)],
    "qwen3.7-flash": [_tier(32000, 0.1, 0.4), _tier(256000, 0.2, 0.8)],
}
SC4B_TIME_BANDS = {
    "deepseek-flash": _peak(0.3, 1.2, 0.006),
    "deepseek-v4-pro": _peak(1.32, 3.96, 0.044),
}
QWEN37_FLASH = {"model_id": "qwen3.7-flash", "input_price_per_1m": 0.03,
                "output_price_per_1m": 0.13, "context_window": 1000000,
                "prompt_tiers": SC4B_PROMPT_TIERS["qwen3.7-flash"]}

TIERS = ["tier_fast", "tier_balanced", "tier_powerful"]
VOLUMES = [(1000, 500), (200_000, 500), (20, 50_000)]
CACHE_FRACTIONS = [0.0, 0.5]
ALL = ["anthropic", "openai", "gemini", "groq", "mistral", "deepseek", "qwen", "grok"]
KEYSETS = {
    "all": ALL,
    "none": [],
    "groq": ["groq"],
    "anthropic+openai": ["anthropic", "openai"],
    "no_groq": [p for p in ALL if p != "groq"],
    "cn_only": ["deepseek", "qwen"],
}
OPTIONS = {
    "plain": {},
    "latency_sensitive": {"latency_sensitive": True},
    "us_eu_only": {"allowed_regions": ["us", "eu"]},
    "exclude_groq_openai": {"excluded_providers": ["groq", "openai"]},
}

# Cases of the 432 whose projection changes under the SC4a context check (all at
# 200000/500 or 20/50000, where Groq 131072 and qwen-max 32000 cannot fit; qwen-plus
# fits since SC1g raised its window to 1M). Was 68 with qwen-plus at 131072.
CONTEXT_CHANGED_CASES = 58

# The instant every SC1g fixture case is priced at: a Monday, 15:00 UTC, outside
# DeepSeek's peak bands. Fixtures made before SC4b hold no bands, so for them the
# clock makes no difference.
SNAPSHOT_CLOCK = datetime(2026, 12, 28, 15, 0, tzinfo=timezone.utc)

OLD_SAVINGS_KEYS = ("saved_usd", "saved_pct", "vs_provider", "vs_cost_usd")


def shipped_table() -> dict:
    return json.loads((ROOT / "prices.json").read_text())


def shipped_registry():
    return providers._build_providers(shipped_table())


def unlimited_windows(table: dict) -> dict:
    """The table with every context_window lifted out of reach (SC4a): routing
    as it was before the context-window check existed."""
    t = copy.deepcopy(table)
    for p in t["providers"].values():
        for entry in p["models"].values():
            for m in tier_models(entry):
                m["context_window"] = 10 ** 12
    return t


def unlimited_registry():
    return providers._build_providers(unlimited_windows(shipped_table()))


# Fixed instants for the SC4a clock checks: weekday peak-hour candidates (DeepSeek
# bills 01:00-04:00 and 06:00-10:00 UTC Mon-Fri at peak), band boundaries, off-peak
# and a weekend. 2026-12-07 is a Monday.
PEAK_CLOCKS = [datetime(2026, 12, 7, 2, 30, tzinfo=timezone.utc),
               datetime(2026, 12, 9, 6, 0, tzinfo=timezone.utc),
               datetime(2026, 12, 11, 9, 59, tzinfo=timezone.utc)]
OFF_PEAK_CLOCKS = [datetime(2026, 12, 7, 4, 0, tzinfo=timezone.utc),
                   datetime(2026, 12, 8, 15, 0, tzinfo=timezone.utc),
                   datetime(2026, 12, 12, 2, 30, tzinfo=timezone.utc)]
CLOCKS = PEAK_CLOCKS + OFF_PEAK_CLOCKS


def strip_sc3b(table: dict) -> dict:
    """The table without the SC3b models, back in the pre-SC3b shape: a tier
    left with one model is a single object again, its refresh id a string."""
    t = copy.deepcopy(table)
    for (pid, tier), added in SC3B_MODELS.items():
        prov = t["providers"][pid]
        kept = [m for m in tier_models(prov["models"][tier]) if m["model_id"] not in added]
        assert len(kept) == 1, (pid, tier, kept)
        prov["models"][tier] = kept[0]
        ids = prov["refresh"]["ids"]
        ids[tier] = ids[tier][kept[0]["model_id"]]
    return t


def pre_sc1f(table: dict) -> dict:
    """The table with SC1f's price changes undone: each PRE_SC1F row must hold
    exactly its post-SC1f values, and gets its pre-SC1f values back. Nothing
    else is touched."""
    t = copy.deepcopy(table)
    for (pid, tier), (model_id, fields) in PRE_SC1F.items():
        m = t["providers"][pid]["models"][tier]
        assert isinstance(m, dict) and m["model_id"] == model_id, (pid, tier)
        for field, (before, after) in fields.items():
            assert m.get(field) == after, (pid, tier, field, m.get(field))
            if before is None:
                m.pop(field, None)
            else:
                m[field] = before
    return t


def pre_sc1g(table: dict) -> dict:
    """The table with SC1g + SC4b undone: every band removed (each must be
    exactly the one SC4b added), qwen3.7-flash dropped so Qwen's tier_fast is the
    single qwen-flash object again, qwen-plus's window back to 131072 and Qwen's
    refresh back to a bare manual strategy. Prices are untouched (SC1g changed
    none)."""
    t = copy.deepcopy(table)
    for p in t["providers"].values():
        for entry in p["models"].values():
            for m in tier_models(entry):
                if "prompt_tiers" in m:
                    assert m.pop("prompt_tiers") == SC4B_PROMPT_TIERS[m["model_id"]], m["model_id"]
                if "time_bands" in m:
                    assert m.pop("time_bands") == SC4B_TIME_BANDS[m["model_id"]], m["model_id"]
    q = t["providers"]["qwen"]
    fast = q["models"]["tier_fast"]
    assert [m["model_id"] for m in fast] == ["qwen-flash", "qwen3.7-flash"]
    q["models"]["tier_fast"] = fast[0]
    assert q["models"]["tier_balanced"]["context_window"] == 1000000
    q["models"]["tier_balanced"]["context_window"] = 131072
    q["refresh"] = {"strategy": "manual"}
    return t


def at_peak_prices(table: dict) -> dict:
    """The table with each DeepSeek row's base prices replaced by its (single)
    peak price set and its time bands removed: what routing must see at peak."""
    t = copy.deepcopy(table)
    for entry in t["providers"]["deepseek"]["models"].values():
        for m in tier_models(entry):
            bands = m.pop("time_bands")
            prices = {k: v for k, v in bands[0].items()
                      if k.endswith("_price_per_1m")}
            assert all({k: v for k, v in b.items() if k.endswith("_price_per_1m")} == prices
                       for b in bands)
            m.update(prices)
    return t


def project(d) -> dict:
    return {
        "winner": None if d.winner is None else
        [d.winner.provider_id, d.winner.model_id, d.winner.total_cost_usd],
        "ranked_pool": list(d.ranked_pool or []),
        "configured": [e.provider_id for e in d.all_estimates if e.is_configured],
        # The first four words name the rule ("no API key provided", "region 'cn'
        # is globally", "latency 390ms exceeds threshold", ...); enough to pin it.
        "excluded": [[x["provider_id"], " ".join(x["reason"].split()[:4])]
                     for x in d.excluded],
        "savings": None if d.savings is None else
        {k: d.savings[k] for k in OLD_SAVINGS_KEYS},
        "deprioritized": list(d.deprioritized or []),
    }


def cases():
    for tier in TIERS:
        for inp, out in VOLUMES:
            for frac in CACHE_FRACTIONS:
                for kname, keys in KEYSETS.items():
                    for oname, opts in OPTIONS.items():
                        yield (f"{tier}|{inp}/{out}|cache{frac}|{kname}|{oname}",
                               dict(tier=tier, input_tokens=inp, output_tokens=out,
                                    cached_input_tokens=int(inp * frac),
                                    user_keys={k: "sk-test-FAKE" for k in keys},
                                    health_aware=False, **opts))


def estimate_order(d) -> list:
    """Every estimate, in ranked order. It depends only on tier, volume and
    cache split, so it is stored once per such group, not per case."""
    return [[e.provider_id, e.model_id, e.total_cost_usd] for e in d.all_estimates]


def compute(reg=None, now=None) -> dict:
    reg = reg or shipped_registry()
    now = now or SNAPSHOT_CLOCK
    out = {"cases": {}, "estimates": {}}
    for name, kw in cases():
        d = route(reg, now=now, **kw)
        out["cases"][name] = project(d)
        group = "|".join(name.split("|")[:3])
        order = estimate_order(d)
        assert out["estimates"].setdefault(group, order) == order
    return out


def _assert_same(expected: dict, actual: dict):
    for section in ("estimates", "cases"):
        exp, act = expected[section], actual[section]
        assert sorted(act) == sorted(exp)
        diffs = [name for name in exp if act[name] != exp[name]]
        assert not diffs, f"{len(diffs)} {section} changed, first: {diffs[0]}: " \
                          f"{act[diffs[0]]} != {exp[diffs[0]]}"


def test_pre_sc3b_table_routes_identically_to_pre_sc3a_snapshot():
    # SC3a's guarantee, on the table it was written for: the shipped table minus
    # the six SC3b models is the table of 213ec79 and must route exactly as it did.
    # SC1f's repricing is undone first: the fixture records routing at the old prices.
    stripped = strip_sc3b(pre_sc1f(pre_sc1g(shipped_table())))
    assert all(isinstance(m, dict) for p in stripped["providers"].values()
               for m in p["models"].values())
    _assert_same(json.loads(FIXTURE.read_text()),
                 compute(providers._build_providers(unlimited_windows(stripped))))


def test_pre_sc1f_table_routes_identically_to_sc3b_snapshot():
    # The SC3b fixture records the SC3b table; with SC1g's and SC1f's changes
    # undone, the shipped table is that table again and must route exactly as it did.
    _assert_same(json.loads(FIXTURE_SC3B.read_text()),
                 compute(providers._build_providers(unlimited_windows(pre_sc1f(pre_sc1g(shipped_table()))))))


def test_pre_sc1g_table_routes_identically_to_sc1f_snapshot():
    _assert_same(json.loads(FIXTURE_SC1F.read_text()),
                 compute(providers._build_providers(unlimited_windows(pre_sc1g(shipped_table())))))


def test_shipped_table_routes_identically_to_sc1g_snapshot():
    _assert_same(json.loads(FIXTURE_SC1G.read_text()), compute(unlimited_registry()))


def test_sc1f_changes_only_groq_and_mistral_small_rows():
    """SC1f against the SC3b fixture: every estimate row of another model keeps
    its cost, and the rows of the other models keep their relative order. Only
    gpt-oss-20b, gpt-oss-120b and mistral-small-latest moved."""
    before = json.loads(FIXTURE_SC3B.read_text())["estimates"]
    after = json.loads(FIXTURE_SC1F.read_text())["estimates"]
    assert sorted(before) == sorted(after)
    changed = set()
    for group in before:
        others_b = [x for x in before[group] if x[1] not in SC1F_IDS]
        others_a = [x for x in after[group] if x[1] not in SC1F_IDS]
        assert others_a == others_b, group
        assert sorted(x[:2] for x in after[group]) == sorted(x[:2] for x in before[group])
        changed |= {x[1] for x in after[group] if x not in before[group]}
    assert changed == SC1F_IDS     # every repriced row moved somewhere in the grid
    # The headline winners (every key, 1000/500, no cache), before and after.
    def winners(fixture):
        cases = json.loads(fixture.read_text())["cases"]
        return {(t, o): cases[f"{t}|1000/500|cache0.0|all|{o}"]["winner"][:2]
                for t in TIERS for o in ("plain", "latency_sensitive")}
    groq_120b = ["groq", "openai/gpt-oss-120b"]
    assert winners(FIXTURE_SC3B) == {
        ("tier_fast", "plain"): ["groq", "openai/gpt-oss-20b"],
        ("tier_fast", "latency_sensitive"): ["groq", "openai/gpt-oss-20b"],
        ("tier_balanced", "plain"): groq_120b,
        ("tier_balanced", "latency_sensitive"): groq_120b,
        ("tier_powerful", "plain"): groq_120b,
        ("tier_powerful", "latency_sensitive"): groq_120b}
    assert winners(FIXTURE_SC1F) == {
        ("tier_fast", "plain"): ["qwen", "qwen-flash"],
        ("tier_fast", "latency_sensitive"): ["anthropic", "claude-haiku-5-5"],
        ("tier_balanced", "plain"): ["deepseek", "deepseek-flash"],
        ("tier_balanced", "latency_sensitive"): groq_120b,
        ("tier_powerful", "plain"): groq_120b,
        ("tier_powerful", "latency_sensitive"): groq_120b}


def test_sc1g_changes_only_banded_rows_and_adds_qwen37_flash():
    """SC1g against the SC1f fixture, both off-peak with windows lifted: every
    estimate row keeps its cost except claude-haiku-5-5, grok-4.3 and grok-4.7 at
    200000 input tokens (the only volume of the grid past a prompt-tier threshold:
    above 100000 and above 199999; Gemini's 200000 and OpenAI's 272000 are not
    exceeded); the only new row is qwen3.7-flash, in every tier_fast group. No
    change outside tier_fast reaches a winner."""
    before = json.loads(FIXTURE_SC1F.read_text())
    after = json.loads(FIXTURE_SC1G.read_text())
    assert sorted(before["estimates"]) == sorted(after["estimates"])
    changed, added = {}, set()
    for group in before["estimates"]:
        b = {tuple(x[:2]): x[2] for x in before["estimates"][group]}
        a = {tuple(x[:2]): x[2] for x in after["estimates"][group]}
        assert set(b) <= set(a), group
        for key in set(a) - set(b):
            added.add((key, group))
        for key in b:
            if a[key] != b[key]:
                changed.setdefault(key, set()).add(group.split("|")[1])
    assert changed == {("anthropic", "claude-haiku-5-5"): {"200000/500"},
                       ("grok", "grok-4.3"): {"200000/500"},
                       ("grok", "grok-4.7"): {"200000/500"}}
    assert added == {(("qwen", "qwen3.7-flash"), g) for g in before["estimates"]
                     if g.startswith("tier_fast|")}
    moved = [n for n in before["cases"]
             if before["cases"][n]["winner"] != after["cases"][n]["winner"]]
    assert len(moved) == 40 and all(n.startswith("tier_fast|") for n in moved)
    assert sorted({tuple(after["cases"][n]["winner"][:2]) for n in moved}) == [
        ("anthropic", "claude-haiku-5-5"), ("openai", "gpt-6-luna"), ("qwen", "qwen3.7-flash")]
    # The headline (every key, 1000/500, no cache): only plain tier_fast moves.
    head = {(t, o): after["cases"][f"{t}|1000/500|cache0.0|all|{o}"]
            for t in TIERS for o in ("plain", "latency_sensitive")}
    assert {k: v["winner"] for k, v in head.items()} == {
        ("tier_fast", "plain"): ["qwen", "qwen3.7-flash", 9.5e-05],
        ("tier_fast", "latency_sensitive"): ["anthropic", "claude-haiku-5-5", 0.00035],
        ("tier_balanced", "plain"): ["deepseek", "deepseek-flash", 0.00045],
        ("tier_balanced", "latency_sensitive"): ["groq", "openai/gpt-oss-120b", 0.000685],
        ("tier_powerful", "plain"): ["groq", "openai/gpt-oss-120b", 0.000685],
        ("tier_powerful", "latency_sensitive"): ["groq", "openai/gpt-oss-120b", 0.000685]}
    assert head[("tier_fast", "plain")]["savings"] == {
        "saved_usd": 0.002405, "saved_pct": 96.2, "vs_provider": "xAI Grok", "vs_cost_usd": 0.0025}


def test_shipped_table_has_exactly_the_sc4b_bands():
    # SC4a shipped no band data; SC4b (2026-12-25) adds exactly these, on every
    # row of each model (deepseek-flash in fast and balanced, grok-4.3 in fast and
    # balanced), and nothing else carries a band.
    rows = {}
    for pid, p in shipped_table()["providers"].items():
        for tier, entry in p["models"].items():
            for m in tier_models(entry):
                if "prompt_tiers" in m or "time_bands" in m:
                    assert not ("prompt_tiers" in m and "time_bands" in m), m["model_id"]
                    rows[(pid, tier, m["model_id"])] = m.get("prompt_tiers") or m["time_bands"]
    assert rows == {
        ("anthropic", "tier_fast", "claude-haiku-5-5"): SC4B_PROMPT_TIERS["claude-haiku-5-5"],
        ("openai", "tier_fast", "gpt-6-luna"): SC4B_PROMPT_TIERS["gpt-6-luna"],
        ("openai", "tier_balanced", "gpt-6.1-terra"): SC4B_PROMPT_TIERS["gpt-6.1-terra"],
        ("openai", "tier_powerful", "gpt-6.1-sol"): SC4B_PROMPT_TIERS["gpt-6.1-sol"],
        ("openai", "tier_powerful", "gpt-6.2-sol"): SC4B_PROMPT_TIERS["gpt-6.2-sol"],
        ("openai", "tier_powerful", "gpt-6.2-astra"): SC4B_PROMPT_TIERS["gpt-6.2-astra"],
        ("gemini", "tier_powerful", "gemini-3.1-pro-preview"): SC4B_PROMPT_TIERS["gemini-3.1-pro-preview"],
        ("deepseek", "tier_fast", "deepseek-flash"): SC4B_TIME_BANDS["deepseek-flash"],
        ("deepseek", "tier_balanced", "deepseek-flash"): SC4B_TIME_BANDS["deepseek-flash"],
        ("deepseek", "tier_powerful", "deepseek-v4-pro"): SC4B_TIME_BANDS["deepseek-v4-pro"],
        ("qwen", "tier_fast", "qwen-flash"): SC4B_PROMPT_TIERS["qwen-flash"],
        ("qwen", "tier_fast", "qwen3.7-flash"): SC4B_PROMPT_TIERS["qwen3.7-flash"],
        ("qwen", "tier_balanced", "qwen-plus"): SC4B_PROMPT_TIERS["qwen-plus"],
        ("grok", "tier_fast", "grok-4.3"): SC4B_PROMPT_TIERS["grok-4.3"],
        ("grok", "tier_balanced", "grok-4.3"): SC4B_PROMPT_TIERS["grok-4.3"],
        ("grok", "tier_powerful", "grok-4.7"): SC4B_PROMPT_TIERS["grok-4.7"],
    }
    assert shipped_table()["providers"]["qwen"]["models"]["tier_fast"][1] == QWEN37_FLASH


@pytest.mark.parametrize("now", CLOCKS, ids=lambda d: d.strftime("%a-%H%M"))
def test_pre_sc1g_table_prices_and_routes_identically_at_any_clock(now):
    # SC4a regression, on the band-free table it was written for: at fixed peak,
    # boundary, off-peak and weekend instants it matches the SC1f snapshot
    # exactly, and every estimate reports base prices on both band axes.
    reg = providers._build_providers(unlimited_windows(pre_sc1g(shipped_table())))
    _assert_same(json.loads(FIXTURE_SC1F.read_text()), compute(reg, now=now))
    d = route(reg, "tier_balanced", 200_000, 500, user_keys={p: "k" for p in ALL},
              health_aware=False, now=now)
    assert all(e.price_band.to_dict() == {"time": None, "prompt_tier_above": None}
               for e in d.all_estimates)


@pytest.mark.parametrize("now", OFF_PEAK_CLOCKS, ids=lambda d: d.strftime("%a-%H%M"))
def test_shipped_table_off_peak_matches_sc1g_snapshot(now):
    # Off-peak (the 04:00 gap edge, a weekday afternoon, a Saturday during the
    # weekday peak hours) the shipped table routes exactly as the SC1g fixture,
    # and no estimate reports a time band.
    reg = unlimited_registry()
    _assert_same(json.loads(FIXTURE_SC1G.read_text()), compute(reg, now=now))
    d = route(reg, "tier_balanced", 1000, 500, user_keys={p: "k" for p in ALL},
              health_aware=False, now=now)
    assert all(e.price_band.time is None for e in d.all_estimates)


@pytest.mark.parametrize("now", PEAK_CLOCKS, ids=lambda d: d.strftime("%a-%H%M"))
def test_shipped_table_at_peak_prices_deepseek_at_its_peak_rates(now):
    # At peak (inside both windows and at the last minute of the second) the
    # shipped table routes exactly as the same table with DeepSeek's base prices
    # replaced by its peak prices, and that differs from off-peak routing.
    reg = unlimited_registry()
    peak = compute(reg, now=now)
    _assert_same(compute(providers._build_providers(unlimited_windows(at_peak_prices(shipped_table()))),
                         now=now), peak)
    assert peak != json.loads(FIXTURE_SC1G.read_text())
    for tier in TIERS:
        d = route(reg, tier, 1000, 500, user_keys={p: "k" for p in ALL},
                  health_aware=False, now=now)
        assert {e.model_id for e in d.all_estimates if e.price_band.time == "peak"} == \
            ({"deepseek-v4-pro"} if tier == "tier_powerful" else {"deepseek-flash"})


def _fits(reg, tier, entry, need):
    return reg[entry[0]].model_for(tier, entry[1]).context_window >= need


def test_context_window_changes_only_what_cannot_fit():
    """SC4a context check on the real shipped table, case by case, against the
    same table with windows lifted: estimates (prices and order) are identical;
    the eligible entries are the old ones minus the models too small for the
    request, in the same order, and the winner is the first of them; every new
    exclusion row is a context-window row naming only models that can't fit.
    Only cases whose volume exceeds a window change; all 1000/500 cases are
    identical. The changed-case count is pinned so any later change shows."""
    real, wide = shipped_registry(), unlimited_registry()
    changed = []
    for name, kw in cases():
        d, w = route(real, now=SNAPSHOT_CLOCK, **kw), route(wide, now=SNAPSHOT_CLOCK, **kw)
        need = kw["input_tokens"] + kw["output_tokens"]
        assert [e.to_dict() for e in d.all_estimates] == [e.to_dict() for e in w.all_estimates]
        fit = [e for e in w.ranked_entries or []
               if _fits(real, kw["tier"], (e["provider_id"], e["model_id"]), need)]
        assert (d.ranked_entries or []) == fit, name
        if fit:
            assert (d.winner.provider_id, d.winner.model_id) == (fit[0]["provider_id"], fit[0]["model_id"])
        else:
            assert d.winner is None, name
        for row in d.excluded:
            if row in w.excluded:
                continue
            assert row["reason"].startswith("prompt exceeds context window"), (name, row)
            for mid in row.get("model_ids", [row["model_id"]]):
                assert not _fits(real, kw["tier"], (row["provider_id"], mid), need), (name, mid)
        if project(d) != project(w):
            changed.append(name)
    assert not [c for c in changed if "|1000/500|" in c]
    assert {c.split("|")[1] for c in changed} == {"200000/500", "20/50000"}
    assert len(changed) == CONTEXT_CHANGED_CASES, len(changed)


def test_sc3b_changes_no_winner_and_only_adds_its_own_models():
    """Against the pre-SC3a fixture, case by case: SC3b keeps every winner, ranked
    pool, deprioritized list, exclusion row and savings figure; the old estimates
    keep their order; the extra estimates are exactly the SC3b models'."""
    expected = json.loads(FIXTURE.read_text())
    reg = providers._build_providers(unlimited_windows(pre_sc1f(pre_sc1g(shipped_table()))))   # the SC3b table, windows lifted
    vs_models = set()
    for name, kw in cases():
        d, exp = route(reg, **kw), expected["cases"][name]
        act = project(d)
        for key in ("winner", "ranked_pool", "deprioritized", "excluded", "savings"):
            assert act[key] == exp[key], (name, key)
        assert d.winner is None or d.winner.model_id not in SC3B_IDS, name
        group = "|".join(name.split("|")[:3])
        assert [x for x in estimate_order(d) if x[1] not in SC3B_IDS] == expected["estimates"][group]
        assert {x[1] for x in estimate_order(d)} - {x[1] for x in expected["estimates"][group]} \
            == {m for (_, t), ms in SC3B_MODELS.items() if t == kw["tier"] for m in ms}
        assert [e.provider_id for e in d.all_estimates
                if e.is_configured and e.model_id not in SC3B_IDS] == exp["configured"], name
        # One excluded row per provider; a list tier names all its models.
        for x in d.excluded:
            added = SC3B_MODELS.get((x["provider_id"], kw["tier"]))
            assert x["model_id"] not in SC3B_IDS, name
            if added:
                assert set(added) < set(x["model_ids"]), name
        if d.savings is not None:
            vs_models.add(d.savings["vs_model_id"])
    # The baseline is always a provider's cheapest model, never an SC3b row here.
    assert vs_models and not vs_models & SC3B_IDS


def _route_both(tier, inp, out, cached, keys):
    # SC3b's effect, on the table it was made on: SC1g's and SC1f's changes undone
    # on both sides.
    kw = dict(user_keys={k: "sk-test-FAKE" for k in keys}, health_aware=False)
    sc3b = pre_sc1f(pre_sc1g(shipped_table()))
    old = providers._build_providers(strip_sc3b(sc3b))
    return (route(old, tier, inp, out, cached_input_tokens=cached, **kw),
            route(providers._build_providers(sc3b), tier, inp, out,
                  cached_input_tokens=cached, **kw))


def _sv(d):
    s = d.savings
    return None if s is None else (s["vs_provider"], s["vs_model_id"], s["saved_usd"], s["saved_pct"])


def test_sc3b_headline_savings_unchanged_at_1000_500():
    # Every key: same winner and the same Opus/Sonnet/Grok baseline as before
    # SC3b. Single-key callers: savings stay null (no other provider), even
    # where the provider now lists Fable, Astra or a second Gemini model.
    for tier in ("tier_fast", "tier_balanced", "tier_powerful"):
        for keys in [ALL, [p for p in ALL if p != "groq"]] + [[p] for p in ALL]:
            old, new = _route_both(tier, 1000, 500, 0, keys)
            assert (new.winner.model_id, _sv(new)) == (old.winner.model_id, _sv(old)), (tier, keys)
            if len(keys) == 1:
                assert new.savings is None, (tier, keys)
    _, new = _route_both("tier_powerful", 1000, 500, 0, ALL)
    assert _sv(new) == ("Anthropic", "claude-opus-5-5", 0.01355, 96.79)


def test_sc3b_savings_move_only_through_gemini_4_neon():
    # tier_powerful, 100000 input, 99% cached, 1000 output: gemini-4-neon
    # (3/15, cache 0.15) is now Gemini's cheapest model, below
    # gemini-3.1-pro-preview (2/12, cache 0.20).
    args = ("tier_powerful", 100_000, 1000, 99_000)
    # Gemini only: the one winner change in SC3b's grid; savings stay null.
    old, new = _route_both(*args, ["gemini"])
    assert (old.winner.model_id, new.winner.model_id) == ("gemini-3.1-pro-preview", "gemini-4-neon")
    assert old.savings is None and new.savings is None
    # Gemini wins against a dearer provider: the winner is cheaper, so the
    # saving vs the same baseline (Opus) grows.
    old, new = _route_both(*args, ["anthropic", "gemini"])
    assert new.winner.model_id == "gemini-4-neon"
    assert _sv(old) == ("Anthropic", "claude-opus-5-5", 0.01, 22.83)
    assert _sv(new) == ("Anthropic", "claude-opus-5-5", 0.01095, 25.0)
    # Gemini is the baseline: it is now represented by neon, so the saving shrinks.
    old, new = _route_both(*args, ["openai", "gemini"])
    assert old.winner.model_id == new.winner.model_id == "gpt-6.1-sol"
    assert _sv(old) == ("Google Gemini", "gemini-3.1-pro-preview", 0.0119, 35.21)
    assert _sv(new) == ("Google Gemini", "gemini-4-neon", 0.01095, 33.33)
    # Every key: Gemini neither wins nor is the dearest provider (at 99% cached
    # grok-4.7's 0.50 cache rate puts it above Opus), so nothing changes.
    old, new = _route_both(*args, ALL)
    assert _sv(old) == _sv(new) and _sv(new)[:2] == ("xAI Grok", "grok-4.7")
    # At 95% cached, gemini-3.1-pro-preview is still Gemini's cheapest: no change.
    old, new = _route_both("tier_powerful", 100_000, 1000, 95_000, ["openai", "gemini"])
    assert _sv(old) == _sv(new)


def test_snapshot_grid_is_not_trivial():
    expected = json.loads(FIXTURE.read_text())
    assert len(expected["cases"]) == 3 * 3 * 2 * len(KEYSETS) * len(OPTIONS)
    assert len(expected["estimates"]) == 3 * 3 * 2
    winners = {tuple(v["winner"][:2]) for v in expected["cases"].values() if v["winner"]}
    assert len(winners) >= 5   # many different winners across the grid


def test_shipped_decision_dict_keeps_every_pre_sc3a_key():
    reg = shipped_registry()
    d = route(reg, "tier_fast", 1000, 500, user_keys={p: "k" for p in ALL},
              health_aware=False).to_dict()
    assert {"winner", "all_estimates", "excluded", "savings", "tier",
            "latency_sensitive", "deprioritized", "ranked_pool"} <= set(d)
    assert all(isinstance(p, str) for p in d["ranked_pool"])


if __name__ == "__main__":
    # Used once at 213ec79 to write FIXTURE, once with "sc3b" on the SC3b table
    # to write FIXTURE_SC3B, once with "sc1f" on the SC1f table (2026-12-08)
    # to write FIXTURE_SC1F, and once with "sc1g" on the SC1g table (2026-12-25)
    # to write FIXTURE_SC1G. Each writes the current shipped table's routing,
    # with context windows lifted (SC4a), priced at SNAPSHOT_CLOCK (off-peak):
    # every fixture records pricing and ranking only, and the context check is
    # pinned separately. Never rerun to make a failing test pass.
    target = {"sc3b": FIXTURE_SC3B, "sc1f": FIXTURE_SC1F, "sc1g": FIXTURE_SC1G}.get(
        sys.argv[1] if sys.argv[1:] else "", FIXTURE)
    target.write_text(json.dumps(compute(unlimited_registry()), separators=(",", ":"),
                                 sort_keys=True) + "\n")
