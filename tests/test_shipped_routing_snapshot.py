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
  What it does change is checked exactly: the extra exclusions and estimates
  are the SC3b models', and savings move only in tier_powerful, where the
  baseline becomes claude-fable-5-2 or gpt-6.2-astra;
- tests/fixtures/shipped_routing_snapshot_sc3b.json, generated once from the
  SC3b table (`python tests/test_shipped_routing_snapshot.py sc3b`), pins its
  full routing so any later change shows up. Same rule: never regenerate it to
  make a test pass.
"""

import copy
import json
import sys
from pathlib import Path

import providers
from pricing import compute_savings
from pricing_table import tier_models
from router import route

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "shipped_routing_snapshot.json"
FIXTURE_SC3B = Path(__file__).resolve().parent / "fixtures" / "shipped_routing_snapshot_sc3b.json"

# The models SC3b (2026-11-23) added, by provider and tier.
SC3B_MODELS = {
    ("anthropic", "tier_powerful"): ["claude-fable-5-2"],
    ("openai", "tier_powerful"): ["gpt-6.2-sol", "gpt-6.2-astra"],
    ("gemini", "tier_fast"): ["gemini-3.5-flash-lite"],
    ("gemini", "tier_balanced"): ["gemini-4-hydrogen"],
    ("gemini", "tier_powerful"): ["gemini-4-neon"],
}
SC3B_IDS = {m for ms in SC3B_MODELS.values() for m in ms}
# The SC3b models dearer than every other row of their tier, which become the
# savings baseline (most expensive eligible model) in tier_powerful.
SC3B_BASELINES = {"claude-fable-5-2", "gpt-6.2-astra"}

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

OLD_SAVINGS_KEYS = ("saved_usd", "saved_pct", "vs_provider", "vs_cost_usd")


def shipped_table() -> dict:
    return json.loads((ROOT / "prices.json").read_text())


def shipped_registry():
    return providers._build_providers(shipped_table())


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


def compute(reg=None) -> dict:
    reg = reg or shipped_registry()
    out = {"cases": {}, "estimates": {}}
    for name, kw in cases():
        d = route(reg, **kw)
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
    stripped = strip_sc3b(shipped_table())
    assert all(isinstance(m, dict) for p in stripped["providers"].values()
               for m in p["models"].values())
    _assert_same(json.loads(FIXTURE.read_text()), compute(providers._build_providers(stripped)))


def test_shipped_table_routes_identically_to_sc3b_snapshot():
    _assert_same(json.loads(FIXTURE_SC3B.read_text()), compute())


def _savings_without_sc3b(d) -> dict | None:
    """The savings route() would report if the SC3b models were not in the pool."""
    pool = [e for e in d.all_estimates
            if {"provider_id": e.provider_id, "model_id": e.model_id} in (d.ranked_entries or [])
            and e.model_id not in SC3B_IDS]
    if len(pool) < 2:
        return None
    base = max(pool, key=lambda e: e.total_cost_usd)
    if base.total_cost_usd <= d.winner.total_cost_usd:
        return None
    return {k: compute_savings(d.winner, base)[k] for k in OLD_SAVINGS_KEYS}


def test_sc3b_changes_no_winner_and_only_adds_its_own_models():
    """Against the pre-SC3a fixture, case by case: SC3b keeps every winner, ranked
    pool and deprioritized list; the old estimates keep their order; the extra
    estimates and exclusions are exactly the SC3b models'; and savings change only
    through the baseline, which is then an SC3b flagship in tier_powerful."""
    expected = json.loads(FIXTURE.read_text())
    reg = shipped_registry()
    savings_moved = set()
    for name, kw in cases():
        d, exp = route(reg, **kw), expected["cases"][name]
        act = project(d)
        for key in ("winner", "ranked_pool", "deprioritized"):
            assert act[key] == exp[key], (name, key)
        assert d.winner is None or d.winner.model_id not in SC3B_IDS, name
        group = "|".join(name.split("|")[:3])
        assert [x for x in estimate_order(d) if x[1] not in SC3B_IDS] == expected["estimates"][group]
        assert {x[1] for x in estimate_order(d)} - {x[1] for x in expected["estimates"][group]} \
            == {m for (_, t), ms in SC3B_MODELS.items() if t == kw["tier"] for m in ms}
        assert [e.provider_id for e in d.all_estimates
                if e.is_configured and e.model_id not in SC3B_IDS] == exp["configured"], name
        assert [[x["provider_id"], " ".join(x["reason"].split()[:4])]
                for x in d.excluded if x["model_id"] not in SC3B_IDS] == exp["excluded"], name
        assert _savings_without_sc3b(d) == exp["savings"], name
        if act["savings"] != exp["savings"]:
            assert kw["tier"] == "tier_powerful", name
            assert d.savings["vs_model_id"] in SC3B_BASELINES, name
            savings_moved.add(name)
    # 72 of the 144 tier_powerful cases: every one with at least two eligible
    # models and Anthropic or OpenAI keyed (the "all", "no_groq" and
    # "anthropic+openai" key sets), never another tier.
    assert len(savings_moved) == 72
    assert {n.split("|")[3] for n in savings_moved} == {"all", "no_groq", "anthropic+openai"}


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
    # Used once at 213ec79 to write FIXTURE, and once with "sc3b" on the SC3b
    # table to write FIXTURE_SC3B. Never rerun to make a failing test pass.
    target = FIXTURE_SC3B if sys.argv[1:] == ["sc3b"] else FIXTURE
    target.write_text(json.dumps(compute(), separators=(",", ":"), sort_keys=True) + "\n")
