"""SC4a: time-of-day and prompt-size price bands, and context-window eligibility.

Every test here builds a SYNTHETIC table; none adds bands to the shipped
prices.json (tests/test_shipped_routing_snapshot.py pins that it still routes
and prices exactly as before, at any clock). The clock is always fixed: either
passed as `now=` or by replacing pricing.now.

  cheap  (us)  fast: cheap-fast 0.10/0.40 cache 0.02, 2x peak 01:00-04:00 and
               06:00-10:00 UTC Mon-Fri (0.20/0.80 cache 0.04)
               balanced: cheap-mid 0.80/3.20     powerful: cheap-max 3/12, ctx 100K
  steady (us)  fast: steady-fast 0.15/0.60 (no bands)
               powerful: [steady-small 1/4 ctx 50K, steady-big 2/8 ctx 500K]
  long   (eu)  balanced: long-mid 0.50/2.00, above 200K tokens 1.00/4.00 (no cache
               rate), above 1M tokens 2.00/8.00/0.20
"""

import asyncio
import copy
import importlib.util
import json
import math
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

import bands
import pricing
import pricing_table as pt
import providers
import refresh
from pricing import CostEstimate, estimate_all_providers
from router import context_window_reason, route

ROOT = Path(__file__).resolve().parent.parent
FAKE = "sk-test-FAKE"
UTC = timezone.utc

# 2026-12-07 is a Monday, 2026-12-12 a Saturday.
MON = date(2026, 12, 7)
SAT = date(2026, 12, 12)


def at(day: date, hh: int, mm: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hh, mm, tzinfo=UTC)


PEAK = at(MON, 2, 30)
OFF_PEAK = at(MON, 15, 0)

WEEKDAYS = ["mon", "tue", "wed", "thu", "fri"]


def _m(mid, inp, out, cache=None, ctx=2_000_000, **extra):
    m = {"model_id": mid, "input_price_per_1m": inp, "output_price_per_1m": out,
         "context_window": ctx}
    if cache is not None:
        m["cached_input_price_per_1m"] = cache
    m.update(extra)
    return m


def _band(start, end, inp, out, cache=None, days=None, name=None):
    b = {"days": list(days or WEEKDAYS), "start_utc": start, "end_utc": end,
         "input_price_per_1m": inp, "output_price_per_1m": out}
    if cache is not None:
        b["cached_input_price_per_1m"] = cache
    if name is not None:
        b["name"] = name
    return b


PEAK_BANDS = [_band("01:00", "04:00", 0.20, 0.80, 0.04), _band("06:00", "10:00", 0.20, 0.80, 0.04)]
LONG_TIERS = [{"above_input_tokens": 200_000, "input_price_per_1m": 1.0, "output_price_per_1m": 4.0},
              {"above_input_tokens": 1_000_000, "input_price_per_1m": 2.0, "output_price_per_1m": 8.0,
               "cached_input_price_per_1m": 0.2}]


def _prov(name, region, models, refresh_cfg=None):
    p = {"name": name, "region": region, "base_url": f"https://api.{name.lower()}.test",
         "api_key_env": f"{name.upper()}_SC4A_TEST_KEY", "protocol": "openai", "models": models}
    if refresh_cfg is not None:
        p["refresh"] = refresh_cfg
    return p


def synthetic_table() -> dict:
    return {
        "schema_version": 1, "verified_at": "2026-12-01", "max_age_days": 45,
        "verified_by": "synthetic SC4a test table", "notes": {},
        "pricing_urls": {"cheap": "https://cheap.test/pricing"},
        "providers": {
            "cheap": _prov("Cheap", "us", {
                "tier_fast": _m("cheap-fast", 0.10, 0.40, 0.02, time_bands=copy.deepcopy(PEAK_BANDS)),
                "tier_balanced": _m("cheap-mid", 0.80, 3.20),
                "tier_powerful": _m("cheap-max", 3.0, 12.0, ctx=100_000),
            }, {"strategy": "openrouter", "ids": {"tier_fast": "cheap/fast",
                                                  "tier_balanced": "cheap/mid"}}),
            "steady": _prov("Steady", "us", {
                "tier_fast": _m("steady-fast", 0.15, 0.60),
                "tier_balanced": _m("steady-mid", 5.0, 20.0),
                "tier_powerful": [_m("steady-small", 1.0, 4.0, ctx=50_000),
                                  _m("steady-big", 2.0, 8.0, ctx=500_000)],
            }, {"strategy": "manual"}),
            "long": _prov("Long", "eu", {
                "tier_fast": _m("long-fast", 1.0, 4.0),
                "tier_balanced": _m("long-mid", 0.50, 2.00, prompt_tiers=copy.deepcopy(LONG_TIERS)),
                "tier_powerful": _m("long-max", 9.0, 36.0),
            }, {"strategy": "manual"}),
        },
    }


KEYS = {"cheap": FAKE, "steady": FAKE, "long": FAKE}


def registry(table=None):
    return providers._build_providers(table or synthetic_table())


@pytest.fixture(autouse=True)
def _synthetic_ids_resolve(monkeypatch):
    """resolve_api_key only knows ids in providers.PROVIDERS (see SC3a's tests)."""
    monkeypatch.setattr(providers, "PROVIDERS", registry())


def _est(reg, pid, tier, inp, out, cached=0, now=PEAK, model_id=None):
    p = reg[pid]
    return CostEstimate.compute(pid, p, p.model_for(tier, model_id), tier, inp, out, {},
                                cached_input_tokens=cached, now=now)


# ─── time bands: selection at fixed clocks ────────────────────────────────────

@pytest.mark.parametrize("when, band", [
    (at(MON, 0, 59), None),          # just before the first window
    (at(MON, 1, 0), "peak"),         # start is inclusive
    (at(MON, 3, 59), "peak"),
    (at(MON, 4, 0), None),           # end is exclusive
    (at(MON, 5, 59), None),          # the gap between the two windows
    (at(MON, 6, 0), "peak"),
    (at(date(2026, 12, 11), 9, 59), "peak"),   # Friday
    (at(date(2026, 12, 11), 10, 0), None),
    (at(SAT, 2, 30), None),          # weekend: base prices all day
    (at(date(2026, 12, 13), 7, 0), None),      # Sunday
    (OFF_PEAK, None),
])
def test_time_band_selection_at_fixed_clocks(when, band):
    e = _est(registry(), "cheap", "tier_fast", 1_000_000, 1_000_000, now=when)
    assert e.price_band.to_dict() == {"time": band, "prompt_tier_above": None}
    assert e.total_cost_usd == (1.0 if band else 0.5)     # 0.20+0.80 at peak, 0.10+0.40 off


def test_clock_is_converted_to_utc_and_naive_means_utc():
    reg = registry()
    # 03:30 at UTC-3 is 06:30 UTC: peak. 23:30 Sunday at UTC-3 is 02:30 Monday UTC: peak.
    minus3 = timezone(timedelta(hours=-3))
    assert _est(reg, "cheap", "tier_fast", 1, 1, now=datetime(2026, 12, 7, 3, 30, tzinfo=minus3)).price_band.time == "peak"
    assert _est(reg, "cheap", "tier_fast", 1, 1, now=datetime(2026, 12, 6, 23, 30, tzinfo=minus3)).price_band.time == "peak"
    assert _est(reg, "cheap", "tier_fast", 1, 1, now=datetime(2026, 12, 7, 2, 30)).price_band.time == "peak"


@pytest.mark.real_clock
def test_pricing_clock_is_injectable(monkeypatch):
    real = pricing.now()
    assert real.tzinfo is not None and real.utcoffset() == timedelta(0)
    monkeypatch.setattr(pricing, "now", lambda: PEAK)
    assert pricing.resolve_now() == PEAK
    reg = registry()
    p = reg["cheap"]
    e = CostEstimate.compute("cheap", p, p.model_for("tier_fast"), "tier_fast", 10, 10, {})
    assert e.price_band.time == "peak"
    d = route(reg, "tier_fast", 10, 10, user_keys=KEYS, health_aware=False)
    assert d.priced_at == PEAK


def test_named_band_and_day_numbers():
    t = synthetic_table()
    t["providers"]["cheap"]["models"]["tier_fast"]["time_bands"] = [
        _band("22:00", "24:00", 0.05, 0.20, days=[6], name="night"),      # Sunday, to midnight
        _band("00:00", "02:00", 0.05, 0.20, days=[0], name="night")]      # Monday after midnight
    reg = registry(t)
    assert _est(reg, "cheap", "tier_fast", 1, 1, now=at(date(2026, 12, 13), 23, 59)).price_band.time == "night"
    assert _est(reg, "cheap", "tier_fast", 1, 1, now=at(MON, 1, 59)).price_band.time == "night"
    assert _est(reg, "cheap", "tier_fast", 1, 1, now=at(MON, 2, 0)).price_band.time is None


def test_peak_pricing_flips_the_winner():
    reg = registry()
    off = route(reg, "tier_fast", 1000, 500, user_keys=KEYS, health_aware=False, now=OFF_PEAK)
    peak = route(reg, "tier_fast", 1000, 500, user_keys=KEYS, health_aware=False, now=PEAK)
    assert off.winner.model_id == "cheap-fast"
    assert peak.winner.model_id == "steady-fast"           # cheap loses at 2x
    assert [e["model_id"] for e in peak.ranked_entries][:2] == ["steady-fast", "cheap-fast"]
    weekend = route(reg, "tier_fast", 1000, 500, user_keys=KEYS, health_aware=False, now=at(SAT, 2, 30))
    assert weekend.winner.model_id == "cheap-fast"
    # The savings baseline is priced in the same band: at peak, cheap is the
    # dearest other provider at its peak price.
    long_ = peak.all_estimates[[e.provider_id for e in peak.all_estimates].index("long")]
    assert peak.savings["vs_provider"] == "Long" and peak.savings["vs_cost_usd"] == long_.total_cost_usd
    no_long = route(reg, "tier_fast", 1_000_000, 1_000_000, user_keys={"cheap": FAKE, "steady": FAKE},
                    health_aware=False, now=PEAK)
    assert no_long.savings == {"saved_usd": 0.25, "saved_pct": 25.0, "vs_provider": "Cheap",
                               "vs_model_id": "cheap-fast", "vs_cost_usd": 1.0}


# ─── prompt tiers ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("inp, tier_above, rate", [
    (200_000, None, 0.50),          # exactly at the threshold: base (strictly greater applies)
    (200_001, 200_000, 1.00),
    (1_000_000, 200_000, 1.00),
    (1_000_001, 1_000_000, 2.00),   # the highest tier exceeded applies
])
def test_prompt_tier_boundary_is_strictly_greater(inp, tier_above, rate):
    e = _est(registry(), "long", "tier_balanced", inp, 0)
    assert e.price_band.to_dict() == {"time": None, "prompt_tier_above": tier_above}
    assert math.isclose(e.input_cost_usd, inp * rate / 1e6, rel_tol=1e-9)


def test_prompt_tier_applies_to_the_whole_request_and_counts_cached_tokens():
    reg = registry()
    # 250K input of which 200K cached: the full prompt (cached included) exceeds 200K.
    e = _est(reg, "long", "tier_balanced", 250_000, 10_000, cached=200_000)
    assert e.price_band.prompt_tier_above == 200_000
    # The tier has no cache rate: cached tokens at the tier's input rate, output at its rate.
    assert (e.input_cost_usd, e.output_cost_usd) == (0.25, 0.04)
    assert e.cache_supported is False


def test_long_prompt_flips_the_winner():
    reg = registry()
    keys = {"cheap": FAKE, "long": FAKE}
    short = route(reg, "tier_balanced", 200_000, 1000, user_keys=keys, health_aware=False, now=PEAK)
    big = route(reg, "tier_balanced", 200_001, 1000, user_keys=keys, health_aware=False, now=PEAK)
    assert short.winner.model_id == "long-mid"
    assert big.winner.model_id == "cheap-mid"
    assert big.ranked_entries[1]["model_id"] == "long-mid"
    assert big.savings["vs_model_id"] == "long-mid"
    assert big.savings["vs_cost_usd"] == round(200_001 * 1.0 / 1e6 + 1000 * 4.0 / 1e6, 8)


# ─── cache with bands ─────────────────────────────────────────────────────────

def test_band_cache_rate_applies_when_given():
    e = _est(registry(), "cheap", "tier_fast", 1_000_000, 0, cached=1_000_000, now=PEAK)
    assert e.input_cost_usd == 0.04 and e.cache_supported is True
    off = _est(registry(), "cheap", "tier_fast", 1_000_000, 0, cached=1_000_000, now=OFF_PEAK)
    assert off.input_cost_usd == 0.02


def test_band_without_cache_rate_bills_cached_tokens_at_the_band_input_rate():
    # Base has a cache rate (0.02), the band omits one: cached tokens pay the
    # band's input rate, never the base discount, so the band can't look cheaper.
    t = synthetic_table()
    for b in t["providers"]["cheap"]["models"]["tier_fast"]["time_bands"]:
        del b["cached_input_price_per_1m"]
    reg = registry(t)
    e = _est(reg, "cheap", "tier_fast", 1_000_000, 0, cached=1_000_000, now=PEAK)
    assert e.input_cost_usd == 0.20 and e.cache_supported is False
    assert _est(reg, "cheap", "tier_fast", 1_000_000, 0, cached=1_000_000, now=OFF_PEAK).input_cost_usd == 0.02


def test_top_prompt_tier_cache_rate_applies():
    e = _est(registry(), "long", "tier_balanced", 2_000_000, 0, cached=1_000_000)
    assert e.input_cost_usd == 2.2 and e.cache_supported is True   # 1M * 2.0 + 1M * 0.2


def test_estimates_in_one_ranking_share_one_instant(monkeypatch):
    ticks = iter([PEAK, OFF_PEAK, OFF_PEAK, OFF_PEAK])
    monkeypatch.setattr(pricing, "now", lambda: next(ticks))
    ests = estimate_all_providers(registry(), "tier_fast", 10, 10, KEYS)
    assert {e.price_band.time for e in ests if e.provider_id == "cheap"} == {"peak"}


# ─── validation ───────────────────────────────────────────────────────────────

def _with_bands(**fields):
    t = synthetic_table()
    m = t["providers"]["steady"]["models"]["tier_fast"]
    m.update(fields)
    return t


def _tb(*bs):
    return {"time_bands": list(bs)}


@pytest.mark.parametrize("fields, match", [
    (_tb(_band("01:00", "04:00", 1, 1), _band("03:00", "05:00", 1, 1, days=["fri", "sat"])), "overlap"),
    (_tb(_band("01:00", "04:00", 1, 1), _band("01:00", "04:00", 1, 1, days=["mon"])), "overlap"),
    (_tb(_band("1:00", "04:00", 1, 1)), "must be 'HH:MM'"),
    (_tb(_band("25:00", "26:00", 1, 1)), "not a valid time"),
    (_tb(_band("10:60", "11:00", 1, 1)), "not a valid time"),
    (_tb(_band("24:00", "24:00", 1, 1)), "not a valid time"),
    (_tb(_band("04:00", "04:00", 1, 1)), "is not after start_utc"),
    (_tb(_band("05:00", "04:00", 1, 1)), "is not after start_utc"),
    (_tb(_band("22:00", "02:00", 1, 1)), "cannot cross midnight"),
    (_tb(_band("01:00", "02:00", 1, 1, days=["monday"])), "invalid day"),
    (_tb(_band("01:00", "02:00", 1, 1, days=[7])), "invalid day"),
    (_tb(_band("01:00", "02:00", 1, 1, days=[True])), "invalid day"),
    (_tb(_band("01:00", "02:00", 1, 1, days=["mon", 0])), "more than once"),
    (_tb({**_band("01:00", "02:00", 1, 1), "days": []}), "days must be a non-empty list"),
    (_tb(_band("01:00", "02:00", -1, 1)), "finite, non-negative"),
    (_tb(_band("01:00", "02:00", float("nan"), 1)), "finite, non-negative"),
    (_tb(_band("01:00", "02:00", 1, float("inf"))), "finite, non-negative"),
    (_tb(_band("01:00", "02:00", 1, 1, cache=-0.1)), "finite, non-negative"),
    (_tb(_band("01:00", "02:00", True, 1)), "finite, non-negative"),
    (_tb({k: v for k, v in _band("01:00", "02:00", 1, 1).items() if k != "output_price_per_1m"}),
     "missing output_price_per_1m"),
    (_tb({k: v for k, v in _band("01:00", "02:00", 1, 1).items() if k != "end_utc"}), "missing end_utc"),
    (_tb({**_band("01:00", "02:00", 1, 1), "multiplier": 2}), "unknown key"),
    (_tb(_band("01:00", "02:00", 1, 1, name=" ")), "name must be a non-empty string"),
    (_tb("peak"), "is not an object"),
    ({"time_bands": []}, "non-empty list"),
    ({"prompt_tiers": []}, "non-empty list"),
    ({"prompt_tiers": [{"above_input_tokens": 200_000, "input_price_per_1m": 1, "output_price_per_1m": 1},
                       {"above_input_tokens": 100_000, "input_price_per_1m": 1, "output_price_per_1m": 1}]},
     "strictly ascending"),
    ({"prompt_tiers": [{"above_input_tokens": 200_000, "input_price_per_1m": 1, "output_price_per_1m": 1},
                       {"above_input_tokens": 200_000, "input_price_per_1m": 2, "output_price_per_1m": 2}]},
     "strictly ascending"),
    ({"prompt_tiers": [{"above_input_tokens": 0, "input_price_per_1m": 1, "output_price_per_1m": 1}]},
     "positive integer"),
    ({"prompt_tiers": [{"above_input_tokens": 1.5, "input_price_per_1m": 1, "output_price_per_1m": 1}]},
     "positive integer"),
    ({"prompt_tiers": [{"above_input_tokens": True, "input_price_per_1m": 1, "output_price_per_1m": 1}]},
     "positive integer"),
    ({"prompt_tiers": [{"above_input_tokens": 10, "input_price_per_1m": -2, "output_price_per_1m": 1}]},
     "finite, non-negative"),
    ({"prompt_tiers": [{"above_input_tokens": 10, "input_price_per_1m": 1, "output_price_per_1m": 1,
                        "start_utc": "01:00"}]}, "unknown key"),
    ({"prompt_tiers": [7]}, "is not an object"),
    ({"prompt_tiers": copy.deepcopy(LONG_TIERS), **_tb(_band("01:00", "02:00", 1, 1))},
     "both time_bands and prompt_tiers"),
    ({"input_price_per_1m": float("nan")}, "invalid input_price_per_1m"),
    ({"output_price_per_1m": True}, "invalid output_price_per_1m"),
    ({"cached_input_price_per_1m": -1}, "invalid cached_input_price_per_1m"),
])
def test_validation_rejects_bad_bands(fields, match):
    t = _with_bands(**fields)
    with pytest.raises(pt.PriceTableError, match=match) as exc:
        pt.validate_providers(t["providers"])
    assert "Provider 'steady' tier 'tier_fast'" in str(exc.value)
    with pytest.raises(pt.PriceTableError):
        providers._build_providers(t)


def test_validation_accepts_adjacent_and_other_day_bands():
    t = _with_bands(**_tb(_band("01:00", "04:00", 1, 1), _band("04:00", "24:00", 2, 2),
                          _band("01:00", "04:00", 3, 3, days=["sat", "sun"])))
    pt.validate_providers(t["providers"])
    reg = registry(t)
    assert len(reg["steady"].model_for("tier_fast").time_bands) == 3


def test_loader_rejects_a_bad_band_at_import(tmp_path, monkeypatch):
    import importlib
    bad = _with_bands(**_tb(_band("05:00", "04:00", 1, 1)))
    f = tmp_path / "prices.json"
    f.write_text(json.dumps(bad))
    monkeypatch.setenv("ARBITRAGE_PRICES_FILE", str(f))
    try:
        # reload redefines PriceTableError before raising, so match by name
        with pytest.raises(Exception, match="is not after start_utc") as exc:
            importlib.reload(pt)
        assert type(exc.value).__name__ == "PriceTableError"
    finally:
        monkeypatch.delenv("ARBITRAGE_PRICES_FILE")
        importlib.reload(pt)


# ─── context window (SC4a scope addition) ─────────────────────────────────────

def _ctx_rows(d):
    return [x for x in d.excluded if x["reason"].startswith("prompt exceeds context window")]


def test_big_prompt_skips_the_small_window_model_and_routes_to_the_next():
    reg = registry()
    keys = {"cheap": FAKE, "steady": FAKE}
    small = route(reg, "tier_powerful", 40_000, 1000, user_keys=keys, health_aware=False, now=PEAK)
    assert small.winner.model_id == "steady-small" and _ctx_rows(small) == []
    big = route(reg, "tier_powerful", 60_000, 1000, user_keys=keys, health_aware=False, now=PEAK)
    assert big.winner.model_id == "steady-big"      # same provider's next model
    assert _ctx_rows(big) == [{"provider_id": "steady", "model_id": "steady-small",
                             "reason": "prompt exceeds context window (61,000 tokens incl. "
                                       "1,000 reserved for output > 50,000)"}]
    assert ("steady", "steady-small") not in {(e["provider_id"], e["model_id"]) for e in big.ranked_entries}
    assert big.ranked_pool == ["steady", "cheap"]   # the provider stays eligible
    huge = route(reg, "tier_powerful", 150_000, 1000, user_keys=keys, health_aware=False, now=PEAK)
    assert huge.winner.model_id == "steady-big" and huge.ranked_pool == ["steady"]
    assert [x["model_id"] for x in _ctx_rows(huge)] == ["steady-small", "cheap-max"]
    assert huge.savings is None


def test_all_models_too_small_means_no_eligible_provider():
    reg = registry()
    d = route(reg, "tier_powerful", 600_000, 1, user_keys={"cheap": FAKE, "steady": FAKE},
              health_aware=False, now=PEAK)
    assert d.winner is None
    assert {x["provider_id"] for x in _ctx_rows(d)} == {"cheap", "steady"}
    assert [x["reason"] for x in d.excluded if x not in _ctx_rows(d)] == [
        "no API key provided for this provider"]                    # long, unkeyed


def test_models_of_one_provider_sharing_a_window_share_a_row():
    t = synthetic_table()
    t["providers"]["steady"]["models"]["tier_powerful"][1]["context_window"] = 50_000
    d = route(registry(t), "tier_powerful", 60_000, 0, user_keys={"steady": FAKE},
              health_aware=False, now=PEAK)
    assert _ctx_rows(d) == [{"provider_id": "steady", "model_id": "steady-small",
                           "model_ids": ["steady-small", "steady-big"],
                           "reason": "prompt exceeds context window (60,000 tokens incl. "
                                     "0 reserved for output > 50,000)"}]


def test_provider_level_reason_wins_over_the_context_window():
    d = route(registry(), "tier_powerful", 60_000, 0, user_keys={"cheap": FAKE},
              health_aware=False, now=PEAK)
    steady = [x for x in d.excluded if x["provider_id"] == "steady"]
    assert steady == [{"provider_id": "steady", "model_id": "steady-small",
                       "model_ids": ["steady-small", "steady-big"],
                       "reason": "no API key provided for this provider"}]


def test_context_window_boundary_is_deterministic():
    assert context_window_reason(50_000, 49_000, 1000) is None          # exactly at the window
    assert context_window_reason(50_000, 49_001, 1000) is not None      # one over
    assert context_window_reason(None, 10 ** 9, 10 ** 9) is None        # no window: eligible
    assert context_window_reason(0, 10 ** 9, 0) is None
    reg = registry()
    at_limit = route(reg, "tier_powerful", 49_000, 1000, user_keys={"steady": FAKE},
                     health_aware=False, now=PEAK)
    over = route(reg, "tier_powerful", 49_001, 1000, user_keys={"steady": FAKE},
                 health_aware=False, now=PEAK)
    assert at_limit.winner.model_id == "steady-small"
    assert over.winner.model_id == "steady-big"
    # reserve_output_tokens (route_completion's max_tokens) replaces output_tokens.
    reserved = route(reg, "tier_powerful", 40_000, 500, user_keys={"steady": FAKE},
                     health_aware=False, now=PEAK, reserve_output_tokens=20_000)
    assert reserved.winner.model_id == "steady-big"
    assert reserved.winner.output_tokens == 500      # still priced at the estimate


# ─── server tools, end to end ─────────────────────────────────────────────────

@pytest.fixture
def env(route_env, monkeypatch):
    t = synthetic_table()
    route_env.write_table(lambda x: x.update(providers=t["providers"], pricing_urls=t["pricing_urls"]))
    monkeypatch.setattr(pricing, "now", lambda: PEAK)
    return route_env


def _run(coro):
    return asyncio.run(coro)


def _usage(prompt, completion):
    def handle(req):
        model = json.loads(req.content)["model"]
        return httpx.Response(200, json={"model": model, "choices": [{"message": {"content": "ok"}}],
                                         "usage": {"prompt_tokens": prompt,
                                                   "completion_tokens": completion}})
    return handle


def _route(server, **kw):
    base = dict(messages=[{"role": "user", "content": "hello"}], tier="tier_fast",
                health_aware=False, session="sc4a", api_keys={"cheap": FAKE, "steady": FAKE})
    base.update(kw)
    return json.loads(_run(server.arbitrage_route_completion(server.RouteCompletionInput(**base))))


def test_estimate_and_actual_use_the_band_captured_at_request_start(env, mock_http, monkeypatch):
    # The clock reads peak once, then off-peak for ever after: everything priced
    # for this request must still be in the peak band.
    ticks = iter([PEAK])
    monkeypatch.setattr(pricing, "now", lambda: next(ticks, OFF_PEAK))
    http = mock_http(_usage(100_000, 10_000))
    out = _route(env.server)
    assert len(http.requests) == 1
    assert out["routing"]["model_id"] == "steady-fast"        # cheap loses at peak
    cost = out["cost"]
    assert cost["priced_at"] == PEAK.isoformat()
    assert cost["price_band"] == {"time": None, "prompt_tier_above": None}   # steady has no bands
    assert cost["actual_cost_usd"] == 0.021                    # 100K*0.15 + 10K*0.60
    # Savings baseline (cheap) priced at its PEAK rate at the actual tokens.
    assert cost["savings"] == {"saved_usd": 0.007, "saved_pct": 25.0, "vs_provider": "Cheap",
                               "vs_model_id": "cheap-fast", "vs_cost_usd": 0.028,
                               "vs_provider_id": "cheap"}
    assert cost["estimated_savings"]["vs_model_id"] == "cheap-fast"


def test_actual_cost_reports_the_band_of_the_model_that_answered(env, mock_http):
    mock_http(_usage(100_000, 10_000))
    out = _route(env.server, api_keys={"cheap": FAKE})
    assert out["cost"]["price_band"] == {"time": "peak", "prompt_tier_above": None}
    assert out["cost"]["actual_cost_usd"] == 0.028


def test_actual_prompt_tier_follows_actual_input_tokens(env, mock_http):
    # The estimate (a few tokens) is base; the provider billed 300K input tokens,
    # which exceed the 200K tier: the actual cost uses the tier, as billed.
    mock_http(_usage(300_000, 1000))
    out = _route(env.server, tier="tier_balanced", api_keys={"long": FAKE})
    assert out["routing"]["model_id"] == "long-mid"
    assert out["cost"]["price_band"] == {"time": None, "prompt_tier_above": 200_000}
    assert out["cost"]["actual_cost_usd"] == 0.304             # 300K*1.0 + 1K*4.0


def test_route_completion_reserves_max_tokens_in_the_context_window(env, mock_http):
    http = mock_http(_usage(10, 10))
    out = _route(env.server, tier="tier_powerful", api_keys={"steady": FAKE},
                 max_tokens=32_000, messages=[{"role": "user", "content": "word " * 20_000}])
    assert out["routing"]["model_id"] == "steady-big"
    assert json.loads(http.requests[0].content)["model"] == "steady-big"
    steady = [x for x in out["excluded_providers"] if x["provider_id"] == "steady"]
    assert steady[0]["model_id"] == "steady-small"
    assert steady[0]["reason"].startswith("prompt exceeds context window")


def test_route_completion_with_every_model_too_small_names_the_reason(env, mock_http):
    http = mock_http(_usage(10, 10))
    out = _route(env.server, tier="tier_powerful", api_keys={"cheap": FAKE},
                 max_tokens=32_000, messages=[{"role": "user", "content": "word " * 80_000}])
    assert out["error"].startswith("No eligible providers")
    cheap = [x for x in out["excluded"] if x["provider_id"] == "cheap"]
    assert cheap[0]["reason"].startswith("prompt exceeds context window")
    assert http.requests == []


def test_estimate_cost_shows_the_band(env):
    s = env.server
    out = json.loads(_run(s.arbitrage_estimate_cost(s.EstimateCostInput(
        tier="tier_fast", input_tokens=1000, output_tokens=500, api_keys={"cheap": FAKE, "steady": FAKE}))))
    assert out["priced_at"] == PEAK.isoformat()
    assert out["winner"]["model_id"] == "steady-fast"
    by = {e["model_id"]: e for e in out["all_estimates"]}
    assert by["cheap-fast"]["price_band"] == {"time": "peak", "prompt_tier_above": None}
    assert by["steady-fast"]["price_band"] == {"time": None, "prompt_tier_above": None}
    big = json.loads(_run(s.arbitrage_estimate_cost(s.EstimateCostInput(
        tier="tier_balanced", input_tokens=250_000, output_tokens=500, api_keys={"long": FAKE}))))
    assert big["winner"]["price_band"] == {"time": None, "prompt_tier_above": 200_000}


def test_get_pricing_lists_applied_bands_and_too_small_models(env):
    s = env.server
    text = _run(s.arbitrage_get_pricing(s.GetPricingInput(tier="tier_fast", api_keys={"cheap": FAKE})))
    assert "**Price bands** (priced at Mon 2026-12-07 02:30 UTC):" in text
    assert "- Cheap `cheap-fast`: time band `peak`" in text
    big = _run(s.arbitrage_get_pricing(s.GetPricingInput(tier="tier_balanced", input_tokens=250_000)))
    assert "- Long `long-mid`: prompt above 200,000 input tokens" in big
    none = _run(s.arbitrage_get_pricing(s.GetPricingInput(tier="tier_balanced", input_tokens=1000)))
    assert "none applies to this request; base prices shown" in none
    plain = _run(s.arbitrage_get_pricing(s.GetPricingInput(tier="tier_powerful", input_tokens=60_000,
                                                           api_keys={"steady": FAKE})))
    assert "Price bands" not in plain                          # no model of this tier has bands
    assert "**Too small for this request**" in plain
    assert "- Steady `steady-small`: prompt exceeds context window" in plain
    assert "**Cheapest (your keys):** Steady (`steady-big`)" in plain


def test_provider_status_shows_bands_and_the_band_now(env):
    s = env.server
    out = json.loads(_run(s.arbitrage_provider_status(s.ProviderStatusInput())))["providers"]
    fast = out["cheap"]["models"]["tier_fast"]
    assert fast["time_bands"][0] == {"name": "peak", "days": WEEKDAYS, "start_utc": "01:00",
                                     "end_utc": "04:00", "input_price_per_1m": 0.2,
                                     "output_price_per_1m": 0.8, "cached_input_price_per_1m": 0.04}
    assert fast["price_band"] == {"time": "peak", "at": PEAK.isoformat()}
    assert fast["input_price_per_1m_usd"] == 0.1                # base prices kept
    mid = out["long"]["models"]["tier_balanced"]
    assert mid["prompt_tiers"][0] == {"above_input_tokens": 200_000, "input_price_per_1m": 1.0,
                                      "output_price_per_1m": 4.0}
    assert "price_band" not in mid
    assert set(out["steady"]["models"]["tier_fast"]) == {"model_id", "input_price_per_1m_usd",
                                                         "output_price_per_1m_usd", "context_window"}


def test_pricing_server_exposes_bands(env, monkeypatch):
    import pricing_server as ps
    monkeypatch.setattr(ps, "PROVIDERS", providers.PROVIDERS)
    got = json.loads(_run(ps.pricing_get(ps.PricingGetInput(provider="cheap", tier="tier_fast"))))
    price = got["price_per_1m_usd"]
    assert price["input_price_per_1m"] == 0.1 and len(price["time_bands"]) == 2
    assert price["time_bands"][1]["start_utc"] == "06:00"
    rows = json.loads(_run(ps.pricing_list(ps.PricingListInput(tier="tier_balanced"))))["prices"]
    by = {r["model_id"]: r for r in rows}
    assert [t["above_input_tokens"] for t in by["long-mid"]["prompt_tiers"]] == [200_000, 1_000_000]
    assert "time_bands" not in by["cheap-mid"] and "prompt_tiers" not in by["cheap-mid"]


# ─── listing ──────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def gen():
    spec = importlib.util.spec_from_file_location("gen_listing_sc4a", ROOT / "scripts" / "gen_listing.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_listing_shows_bands_compactly(gen):
    t = synthetic_table()
    assert gen.band_rows(t) == [
        "- Cheap cheap-fast (fast): 2x 01:00–04:00, 06:00–10:00 UTC Mon–Fri",
        "- Long long-mid (balanced): above 200K tokens: 2x; above 1M tokens: 2.00/8.00/0.20",
    ]
    block = gen.render(t)
    assert "**Price bands**" in block and "2x 01:00–04:00, 06:00–10:00 UTC Mon–Fri" in block
    assert "These winners use base prices, outside every time band" in block
    # Winners are at base prices whatever the hour: cheap-fast wins fast.
    assert gen.tier_winners(t)["tier_fast"] == "Cheap cheap-fast"
    # Base-price rows are unchanged by bands.
    assert "| Cheap | fast | cheap-fast | 0.10 | 0.40 | 0.02 | re-read |" in gen.rows(t)


def test_listing_without_bands_has_no_band_text(gen):
    t = synthetic_table()
    del t["providers"]["cheap"]["models"]["tier_fast"]["time_bands"]
    del t["providers"]["long"]["models"]["tier_balanced"]["prompt_tiers"]
    block = gen.render(t)
    assert "Price bands" not in block and "time band" not in block


def test_describe_labels():
    base = bands.Rates(1.0, 4.0, None)
    tb = bands.parse_time_bands([_band("01:00", "04:00", 1.5, 6.0, days=["sat", "sun"], name="busy"),
                                 _band("01:00", "02:00", 0.5, 3.0, days=[0, 2])])
    assert bands.describe(base, tb, ()) == ("busy 1.5x 01:00–04:00 UTC Sat, Sun; "
                                            "0.50/3.00 01:00–02:00 UTC Mon, Wed")
    assert bands.days_label(range(7)) == "daily"
    assert bands.days_label([0, 1, 2, 4]) == "Mon–Wed, Fri"
    assert bands.tokens_label(32_768) == "32,768" and bands.tokens_label(32_000) == "32K"
    # A cache rate in only one of base/band is not a pure multiple.
    assert bands.describe(bands.Rates(1.0, 4.0, 0.1),
                          bands.parse_time_bands([_band("01:00", "02:00", 2.0, 8.0)]), ()) \
        == "2.00/8.00 01:00–02:00 UTC Mon–Fri"
    assert bands.describe(bands.Rates(0.0, 4.0), (),
                          bands.parse_prompt_tiers([{"above_input_tokens": 5, "input_price_per_1m": 1,
                                                     "output_price_per_1m": 8}])) \
        == "above 5 tokens: 1.00/8.00"


# ─── drift (SC7) and price history ────────────────────────────────────────────

def _feed(table, overrides=None):
    overrides = overrides or {}
    data = []
    for prov in table["providers"].values():
        cfg = prov.get("refresh") or {}
        if cfg.get("strategy") != "openrouter":
            continue
        for tier, oid in cfg["ids"].items():
            m = prov["models"][tier]
            pricing_ = {key: repr(overrides.get(oid, {}).get(f, m[f]) / 1_000_000)
                        for f, key in refresh._OR_FIELD_KEYS.items() if f in m}
            data.append({"id": oid, "pricing": pricing_})
    return {"data": data}


def _strip_bands(table):
    t = copy.deepcopy(table)
    for p in t["providers"].values():
        for m in p["models"].values():
            for mm in (m if isinstance(m, list) else [m]):
                mm.pop("time_bands", None)
                mm.pop("prompt_tiers", None)
    return t


def test_drift_check_compares_base_prices_only(monkeypatch):
    t = synthetic_table()
    monkeypatch.setattr(refresh, "_fetch_json", lambda url: _feed(t))
    rep = refresh.check_drift(t)
    assert {p["provider_id"]: p["status"] for p in rep["providers"]}["cheap"] == "match"


def test_drift_proposal_preserves_bands_and_fingerprint(monkeypatch):
    t = synthetic_table()
    text = json.dumps(t, indent=2) + "\n"
    over = {"cheap/fast": {"input_price_per_1m": 0.12}}
    monkeypatch.setattr(refresh, "_fetch_json", lambda url: _feed(t, over))
    rep = refresh.check_drift(t)
    sla = refresh.build_sla_report(rep, t, date(2026, 12, 8))
    assert [(c["model_id"], c["field"], c["feed"]) for c in sla["significant"]] == [
        ("cheap-fast", "input_price_per_1m", 0.12)]
    proposal = refresh.apply_significant(t, sla["significant"])
    fast = proposal["providers"]["cheap"]["models"]["tier_fast"]
    assert fast["time_bands"] == PEAK_BANDS and fast["input_price_per_1m"] == 0.12
    assert proposal["providers"]["long"]["models"]["tier_balanced"]["prompt_tiers"] == LONG_TIERS
    dumped = refresh.dump_like(proposal, text)
    changed = [(a, b) for a, b in zip(text.splitlines(), dumped.splitlines()) if a != b]
    assert [(a.strip(), b.strip()) for a, b in changed] == [
        ('"input_price_per_1m": 0.1,', '"input_price_per_1m": 0.12,')]
    cand = refresh.propose_updated_table(rep, t)
    assert cand["providers"]["cheap"]["models"]["tier_fast"]["time_bands"] == PEAK_BANDS
    # Fingerprint: the same as for the same table without bands.
    plain = _strip_bands(t)
    monkeypatch.setattr(refresh, "_fetch_json", lambda url: _feed(plain, over))
    sla_plain = refresh.build_sla_report(refresh.check_drift(plain), plain, date(2026, 12, 8))
    assert sla["fingerprint"] == sla_plain["fingerprint"]
    # The checklist asks the verifier to re-check the bands; a band-free report is unchanged.
    assert sla["banded_models"] == [{"provider": "cheap", "tier": "tier_fast", "model_id": "cheap-fast"}]
    assert "banded_models" not in sla_plain
    md = refresh.render_drift_markdown(sla, t["pricing_urls"])
    assert ("- [ ] cheap tier_fast `cheap-fast` has price bands (time_bands / prompt_tiers), "
            "which the feed does not carry and this PR leaves unchanged: re-check them on "
            "https://cheap.test/pricing") in md
    md_plain = refresh.render_drift_markdown({**sla_plain, "checked_at": sla["checked_at"]},
                                             t["pricing_urls"])
    assert "price bands" not in md_plain
    assert md.replace(md.splitlines()[md.splitlines().index(
        next(l for l in md.splitlines() if "has price bands" in l))] + "\n", "") == md_plain


class _Mem:
    def __init__(self):
        self.rows = []

    def append(self, e):
        self.rows.append(e)


def test_price_history_ignores_band_changes():
    import price_history as ph
    old = synthetic_table()
    new = copy.deepcopy(old)
    new["providers"]["cheap"]["models"]["tier_fast"]["time_bands"][0]["input_price_per_1m"] = 0.3
    new["providers"]["long"]["models"]["tier_balanced"]["prompt_tiers"].pop()
    del new["providers"]["cheap"]["models"]["tier_fast"]["time_bands"][1]
    assert ph.record_diff(old, new, provenance_tier="verified", backend=_Mem()) == []
    new["providers"]["cheap"]["models"]["tier_fast"]["output_price_per_1m"] = 0.5
    out = ph.record_diff(old, new, provenance_tier="verified", backend=_Mem())
    assert [(e["model_id"], e["field"], e["old"], e["new"]) for e in out] == [
        ("cheap-fast", "output_price_per_1m", 0.4, 0.5)]


# ─── review fixes: messages when only the context window excludes ─────────────

def _ctx_error(inp, out):
    return (f"No eligible providers: the request ({inp:,} input + {out:,} output tokens) "
            f"exceeds the context window of every model you have keys for")


def test_get_pricing_keys_supplied_but_every_keyed_model_too_small(env):
    s = env.server
    text = _run(s.arbitrage_get_pricing(s.GetPricingInput(
        tier="tier_powerful", input_tokens=120_000, output_tokens=500, api_keys={"cheap": FAKE})))
    assert "No api_keys supplied" not in text
    assert ("**No keyed model fits this request:** the request (120,000 input + 500 output "
            "tokens) exceeds the context window of every model you have keys for "
            "(largest: 100,000).") in text
    assert "Cheapest (your keys)" not in text
    rows = [l for l in text.splitlines() if l.startswith("| ") and "`" in l]
    # Eligible rows rank first; too-small rows follow, marked, never ✅ alone.
    assert rows[0].startswith("| 1 | Steady |") and "`steady-big`" in rows[0]
    assert rows[0].endswith("| ⚠️ no key |")
    by = {r.split("`")[1]: r for r in rows}
    assert by["cheap-max"].endswith("| ⛔ too small (✅ key) |")
    assert by["steady-small"].endswith("| ⛔ too small (no key) |")
    # The cheapest labels apply only to rows that fit: steady-small is cheaper
    # but too small.
    assert "**Overall cheapest:** Steady (`steady-big`) — $0.244000" in text
    assert "**Most expensive:** Long (`long-max`) — $1.098000" in text


def test_get_pricing_configured_cheapest_skips_too_small_rows(env):
    s = env.server
    text = _run(s.arbitrage_get_pricing(s.GetPricingInput(
        tier="tier_powerful", input_tokens=60_000, api_keys={"steady": FAKE, "cheap": FAKE})))
    assert "**Cheapest (your keys):** Steady (`steady-big`)" in text
    assert "**Overall cheapest:** Steady (`steady-big`)" in text
    by = {r.split("`")[1]: r for r in text.splitlines() if r.startswith("| ") and "`" in r}
    assert by["steady-small"].endswith("| ⛔ too small (✅ key) |")
    assert by["steady-big"].endswith("| ✅ |")


def test_get_pricing_nothing_fits_and_no_keys(env):
    s = env.server
    text = _run(s.arbitrage_get_pricing(s.GetPricingInput(tier="tier_powerful", input_tokens=1_999_999)))
    assert "**No api_keys supplied**" in text                  # keys really are missing
    assert "**Overall cheapest:** none — no model's context window fits this request" in text
    assert "Most expensive" not in text and "Price spread" not in text
    assert all("⛔ too small (no key)" in r for r in text.splitlines()
               if r.startswith("| ") and "`" in r)


def test_estimate_cost_names_the_context_window_when_it_is_the_only_reason(env):
    s = env.server
    out = json.loads(_run(s.arbitrage_estimate_cost(s.EstimateCostInput(
        tier="tier_powerful", input_tokens=120_000, output_tokens=500, api_keys={"cheap": FAKE}))))
    assert out["error"] == _ctx_error(120_000, 500) + " (largest: 100,000)."
    assert set(out) == {"error", "excluded", "known_providers"}
    cheap = [x for x in out["excluded"] if x["provider_id"] == "cheap"]
    assert cheap[0]["reason"].startswith("prompt exceeds context window")
    # Two keyed providers, every model too small: the largest window is named.
    out = json.loads(_run(s.arbitrage_estimate_cost(s.EstimateCostInput(
        tier="tier_powerful", input_tokens=600_000, output_tokens=500,
        api_keys={"cheap": FAKE, "steady": FAKE}))))
    assert out["error"] == _ctx_error(600_000, 500) + " (largest: 500,000)."


def test_estimate_cost_keeps_the_key_message_when_keys_are_missing(env):
    s = env.server
    out = json.loads(_run(s.arbitrage_estimate_cost(s.EstimateCostInput(
        tier="tier_powerful", input_tokens=600_000, output_tokens=500))))
    assert out["error"].startswith("No eligible providers found. Check that you supplied api_keys")


def test_estimate_cost_mixed_reasons_give_a_combined_message(env):
    s = env.server
    out = json.loads(_run(s.arbitrage_estimate_cost(s.EstimateCostInput(
        tier="tier_powerful", input_tokens=120_000, output_tokens=500,
        api_keys={"cheap": FAKE, "steady": FAKE}, excluded_providers=["steady"]))))
    err = out["error"]
    assert err.startswith("No eligible providers: the request (120,000 input + 500 output "
                          "tokens) exceeds the context window of every keyed model your "
                          "filters left (largest: 100,000)")
    assert "excluded_providers" in err and "`excluded`" in err
    reasons = {x["provider_id"]: x["reason"] for x in out["excluded"]}
    assert reasons["steady"] == "explicitly excluded by caller"


def test_route_completion_headline_names_the_context_window(env, mock_http):
    http = mock_http(_usage(10, 10))
    msgs = [{"role": "user", "content": "word " * 80_000}]
    n = env.server.count_message_tokens(msgs, None)
    out = _route(env.server, tier="tier_powerful", api_keys={"cheap": FAKE},
                 max_tokens=32_000, messages=msgs)
    assert out["error"] == _ctx_error(n, 32_000) + " (largest: 100,000)."
    assert set(out) == {"error", "excluded", "known_providers"}
    assert http.requests == []
    # No key at all: the old message.
    out = _route(env.server, tier="tier_powerful", api_keys={}, max_tokens=32_000, messages=msgs)
    assert out["error"].startswith("No eligible providers found. Check that api_keys")


def test_listing_states_the_band_cache_rule(gen):
    block = gen.render(synthetic_table())
    assert ("a band without its own cache rate bills cached tokens at that band's input "
            "rate, not the base cache rate") in block
