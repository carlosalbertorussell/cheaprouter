"""
Price bands (SC4a): a model's price can vary by time of day or by prompt size.

prices.json may give a model, besides its base prices, ONE of two optional lists:

    "time_bands": [                                   # time-of-day pricing
      {"name": "peak", "days": ["mon", "tue", "wed", "thu", "fri"],
       "start_utc": "01:00", "end_utc": "04:00",
       "input_price_per_1m": 0.30, "output_price_per_1m": 1.20,
       "cached_input_price_per_1m": 0.006}
    ]
    "prompt_tiers": [                                 # prompt-size pricing
      {"above_input_tokens": 200000,
       "input_price_per_1m": 4.0, "output_price_per_1m": 18.0,
       "cached_input_price_per_1m": 0.40}
    ]

Rules (each enforced by validate_model_bands and pinned in tests/test_price_bands.py):

- Prices in a band are ABSOLUTE USD per 1M tokens, never multipliers: they are
  what the provider publishes and what a human verifies. The listing shows "2x"
  only as a description, when the band's prices are an exact multiple of base.
- Time bands: `days` are UTC weekdays (0-6, Monday = 0, or "mon".."sun");
  `start_utc` is inclusive and `end_utc` exclusive, both "HH:MM" UTC, end after
  start ("24:00" allowed as an end). A band never crosses midnight: write two
  bands (22:00-24:00 on one day, 00:00-02:00 on the next). Bands may not
  overlap. Outside every band the base prices apply. `name` (optional, default
  "peak") is what responses report.
- Prompt tiers: strictly ascending `above_input_tokens`; the highest tier whose
  threshold the request's input tokens EXCEED (input_tokens > N, strictly)
  applies to the whole request (all input, cached input and output tokens), as
  the providers bill it. A prompt of exactly N tokens pays the lower rate. A
  provider that documents ">= N" is encoded as N - 1. Input tokens are the full
  prompt, cached tokens included.
- A model may carry time_bands OR prompt_tiers, not both: no provider publishes
  a price per (time band, prompt tier) cell, and combining two absolute price
  sets would mean guessing. Validation rejects it; add a combined form when a
  provider needs one.
- Cache: a band's `cached_input_price_per_1m` applies when given. When a band
  omits it, cached tokens in that band are billed at the BAND'S INPUT RATE, even
  if the base prices have a cache rate: a cache discount never carries into a
  band it was not verified for, so a band never makes a model look cheaper than
  it is.

This module has no import side effects (it never loads prices.json), so
scripts/gen_listing.py can use it on any table.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

DAY_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DEFAULT_TIME_BAND_NAME = "peak"

_PRICE_KEYS = ("input_price_per_1m", "output_price_per_1m")
_TIME_KEYS = {"name", "days", "start_utc", "end_utc", *_PRICE_KEYS, "cached_input_price_per_1m"}
_TIER_KEYS = {"above_input_tokens", *_PRICE_KEYS, "cached_input_price_per_1m"}
_HHMM = re.compile(r"^(\d{2}):(\d{2})$")


class BandError(ValueError):
    """A band definition is invalid (pricing_table turns it into PriceTableError)."""


@dataclass(frozen=True)
class Rates:
    """One set of per-1M prices. cached None = no cache rate (cached tokens are
    billed at input_price_per_1m)."""
    input_price_per_1m: float
    output_price_per_1m: float
    cached_input_price_per_1m: Optional[float] = None


@dataclass(frozen=True)
class TimeBand:
    name: str
    days: tuple            # sorted weekday ints, Monday = 0
    start_min: int         # minutes after 00:00 UTC, inclusive
    end_min: int           # minutes after 00:00 UTC, exclusive (1440 = 24:00)
    rates: Rates

    def contains(self, now: datetime) -> bool:
        now = to_utc(now)
        minute = now.hour * 60 + now.minute
        return now.weekday() in self.days and self.start_min <= minute < self.end_min


@dataclass(frozen=True)
class PromptTier:
    above_input_tokens: int
    rates: Rates

    def applies(self, input_tokens: int) -> bool:
        return input_tokens > self.above_input_tokens   # strictly greater (see module doc)


@dataclass(frozen=True)
class PriceBand:
    """Which band priced an estimate. None on an axis = the base prices applied."""
    time: Optional[str] = None
    prompt_tier_above: Optional[int] = None

    def to_dict(self) -> dict:
        return {"time": self.time, "prompt_tier_above": self.prompt_tier_above}


def to_utc(now: datetime) -> datetime:
    """A datetime in UTC. A naive datetime is taken to be UTC already."""
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)


# ─── validation ───────────────────────────────────────────────────────────────

def _price(value, what: str, required: bool = True) -> Optional[float]:
    if value is None and not required:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) \
            or not math.isfinite(value) or value < 0:
        raise BandError(f"{what} must be a finite, non-negative number, got {value!r}")
    return float(value)


def _rates(d: dict, where: str) -> Rates:
    for k in _PRICE_KEYS:
        if k not in d:
            raise BandError(f"{where} is missing {k}")
    return Rates(_price(d["input_price_per_1m"], f"{where} input_price_per_1m"),
                 _price(d["output_price_per_1m"], f"{where} output_price_per_1m"),
                 _price(d.get("cached_input_price_per_1m"),
                        f"{where} cached_input_price_per_1m", required=False))


def _minutes(raw, what: str, allow_2400: bool) -> int:
    m = _HHMM.match(raw) if isinstance(raw, str) else None
    if not m:
        raise BandError(f"{what} must be 'HH:MM' (UTC), got {raw!r}")
    hh, mm = int(m.group(1)), int(m.group(2))
    if allow_2400 and (hh, mm) == (24, 0):
        return 1440
    if hh > 23 or mm > 59:
        raise BandError(f"{what} is not a valid time: {raw!r}")
    return hh * 60 + mm


def _day(raw, where: str) -> int:
    if isinstance(raw, bool):
        raise BandError(f"{where} has an invalid day {raw!r}")
    if isinstance(raw, int) and 0 <= raw <= 6:
        return raw
    if isinstance(raw, str) and raw.lower() in DAY_NAMES:
        return DAY_NAMES.index(raw.lower())
    raise BandError(f"{where} has an invalid day {raw!r}; use 0-6 (Monday = 0) or 'mon'..'sun'")


def _unknown_keys(d: dict, allowed: set, where: str) -> None:
    extra = sorted(set(d) - allowed)
    if extra:
        raise BandError(f"{where} has unknown key(s) {extra}")


def parse_time_bands(raw) -> tuple:
    """Validated TimeBands from a model's `time_bands` list. Raises BandError."""
    if not isinstance(raw, list) or not raw:
        raise BandError("time_bands must be a non-empty list (drop the key for none)")
    out = []
    for i, b in enumerate(raw):
        where = f"time_bands[{i}]"
        if not isinstance(b, dict):
            raise BandError(f"{where} is not an object")
        _unknown_keys(b, _TIME_KEYS, where)
        for k in ("days", "start_utc", "end_utc"):
            if k not in b:
                raise BandError(f"{where} is missing {k}")
        name = b.get("name", DEFAULT_TIME_BAND_NAME)
        if not isinstance(name, str) or not name.strip():
            raise BandError(f"{where} name must be a non-empty string")
        if not isinstance(b["days"], list) or not b["days"]:
            raise BandError(f"{where} days must be a non-empty list")
        days = [_day(d, where) for d in b["days"]]
        if len(set(days)) != len(days):
            raise BandError(f"{where} lists a day more than once")
        start = _minutes(b["start_utc"], f"{where} start_utc", allow_2400=False)
        end = _minutes(b["end_utc"], f"{where} end_utc", allow_2400=True)
        if end <= start:
            raise BandError(f"{where} end_utc {b['end_utc']} is not after start_utc "
                            f"{b['start_utc']}; a band cannot cross midnight, split it in two")
        out.append(TimeBand(name.strip(), tuple(sorted(days)), start, end, _rates(b, where)))
    for i, a in enumerate(out):
        for j in range(i + 1, len(out)):
            b = out[j]
            if set(a.days) & set(b.days) and a.start_min < b.end_min and b.start_min < a.end_min:
                raise BandError(f"time_bands[{i}] and time_bands[{j}] overlap")
    return tuple(out)


def parse_prompt_tiers(raw) -> tuple:
    """Validated PromptTiers from a model's `prompt_tiers` list. Raises BandError."""
    if not isinstance(raw, list) or not raw:
        raise BandError("prompt_tiers must be a non-empty list (drop the key for none)")
    out = []
    for i, t in enumerate(raw):
        where = f"prompt_tiers[{i}]"
        if not isinstance(t, dict):
            raise BandError(f"{where} is not an object")
        _unknown_keys(t, _TIER_KEYS, where)
        n = t.get("above_input_tokens")
        if isinstance(n, bool) or not isinstance(n, int) or n < 1:
            raise BandError(f"{where} above_input_tokens must be a positive integer, got {n!r}")
        if out and n <= out[-1].above_input_tokens:
            raise BandError(f"{where} above_input_tokens {n} is not above the previous tier's "
                            f"{out[-1].above_input_tokens}; list tiers in strictly ascending order")
        out.append(PromptTier(n, _rates(t, where)))
    return tuple(out)


def validate_model_bands(m: dict) -> None:
    """Check a raw model object's optional bands. Raises BandError."""
    has_time, has_tiers = "time_bands" in m, "prompt_tiers" in m
    if has_time and has_tiers:
        raise BandError("has both time_bands and prompt_tiers; a model may carry one kind of "
                        "band (no rule for combining two absolute price sets is defined)")
    if has_time:
        parse_time_bands(m["time_bands"])
    if has_tiers:
        parse_prompt_tiers(m["prompt_tiers"])


def has_bands(m: dict) -> bool:
    return "time_bands" in m or "prompt_tiers" in m


# ─── selection ────────────────────────────────────────────────────────────────

def active_time_band(time_bands, now: datetime) -> Optional[TimeBand]:
    """The time band containing `now`, or None (bands never overlap)."""
    for b in time_bands or ():
        if b.contains(now):
            return b
    return None


def active_prompt_tier(prompt_tiers, input_tokens: int) -> Optional[PromptTier]:
    """The highest tier whose threshold input_tokens exceeds, or None."""
    applied = None
    for t in prompt_tiers or ():
        if t.applies(input_tokens):
            applied = t
    return applied


def select_rates(base: Rates, time_bands, prompt_tiers, input_tokens: int,
                 now: datetime) -> tuple:
    """(Rates, PriceBand) for one request: base prices unless a band applies.
    A model has at most one kind of band (validated), so at most one applies.
    A band without a cache rate yields Rates with cached None, i.e. cached
    tokens at the band's input rate (see module doc)."""
    tb = active_time_band(time_bands, now)
    if tb is not None:
        return tb.rates, PriceBand(time=tb.name)
    pt = active_prompt_tier(prompt_tiers, input_tokens)
    if pt is not None:
        return pt.rates, PriceBand(prompt_tier_above=pt.above_input_tokens)
    return base, PriceBand()


# ─── views ────────────────────────────────────────────────────────────────────

def _hhmm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _rates_view(r: Rates) -> dict:
    d = {"input_price_per_1m": r.input_price_per_1m, "output_price_per_1m": r.output_price_per_1m}
    if r.cached_input_price_per_1m is not None:
        d["cached_input_price_per_1m"] = r.cached_input_price_per_1m
    return d


def time_bands_view(time_bands) -> list:
    """Normalised JSON view: day names, HH:MM, the band's prices."""
    return [{"name": b.name, "days": [DAY_NAMES[d] for d in b.days],
             "start_utc": _hhmm(b.start_min), "end_utc": _hhmm(b.end_min), **_rates_view(b.rates)}
            for b in time_bands]


def prompt_tiers_view(prompt_tiers) -> list:
    return [{"above_input_tokens": t.above_input_tokens, **_rates_view(t.rates)}
            for t in prompt_tiers]


def bands_view(time_bands, prompt_tiers) -> dict:
    """{"time_bands": [...]} and/or {"prompt_tiers": [...]}; {} for a model without bands."""
    out = {}
    if time_bands:
        out["time_bands"] = time_bands_view(time_bands)
    if prompt_tiers:
        out["prompt_tiers"] = prompt_tiers_view(prompt_tiers)
    return out


def _num(x: float) -> str:
    """Price with at least two decimals, no trailing float noise (as the listing)."""
    s = f"{float(x):.6f}".rstrip("0")
    whole, _, frac = s.partition(".")
    return f"{whole}.{frac.ljust(2, '0')}"


def tokens_label(n: int) -> str:
    """200000 -> '200K', 1000000 -> '1M', 32768 -> '32,768'."""
    if n % 1_000_000 == 0:
        return f"{n // 1_000_000}M"
    if n % 1000 == 0:
        return f"{n // 1000}K"
    return f"{n:,}"


def days_label(days) -> str:
    """(0,1,2,3,4) -> 'Mon–Fri'; all seven -> 'daily'; runs joined with ', '."""
    days = sorted(days)
    if len(days) == 7:
        return "daily"
    runs, start, prev = [], days[0], days[0]
    for d in days[1:] + [None]:
        if d is not None and d == prev + 1:
            prev = d
            continue
        a, b = DAY_NAMES[start].title(), DAY_NAMES[prev].title()
        runs.append(a if start == prev else (f"{a}–{b}" if prev > start + 1 else f"{a}, {b}"))
        if d is not None:
            start = prev = d
    return ", ".join(runs)


def _multiple(rates: Rates, base: Rates) -> Optional[float]:
    """k when every price of `rates` is exactly k times base's (cache included,
    both present or both absent), else None."""
    if base.input_price_per_1m <= 0 or base.output_price_per_1m <= 0:
        return None
    k = rates.input_price_per_1m / base.input_price_per_1m
    if not math.isclose(rates.output_price_per_1m, k * base.output_price_per_1m, rel_tol=1e-9):
        return None
    bc, rc = base.cached_input_price_per_1m, rates.cached_input_price_per_1m
    if (bc is None) != (rc is None):
        return None
    if bc is not None and not math.isclose(rc, k * bc, rel_tol=1e-9, abs_tol=1e-12):
        return None
    return k


def _price_label(rates: Rates, base: Rates) -> str:
    k = _multiple(rates, base)
    if k is not None:
        return f"{k:g}x"
    s = f"{_num(rates.input_price_per_1m)}/{_num(rates.output_price_per_1m)}"
    if rates.cached_input_price_per_1m is not None:
        s += f"/{_num(rates.cached_input_price_per_1m)}"
    return s


def describe(base: Rates, time_bands, prompt_tiers) -> str:
    """Compact text for the listing, e.g. '2x 01:00–04:00, 06:00–10:00 UTC Mon–Fri'
    or 'above 200K tokens: 4.00/18.00/0.40'. Time bands with the same prices,
    name and days are grouped."""
    parts = []
    groups: list = []   # [(key, [band...])]
    for b in time_bands or ():
        key = (b.name, b.days, b.rates)
        for k, bs in groups:
            if k == key:
                bs.append(b)
                break
        else:
            groups.append((key, [b]))
    for (name, days, rates), bs in groups:
        windows = ", ".join(f"{_hhmm(b.start_min)}–{_hhmm(b.end_min)}" for b in bs)
        label = f"{name} " if name != DEFAULT_TIME_BAND_NAME else ""
        parts.append(f"{label}{_price_label(rates, base)} {windows} UTC {days_label(days)}")
    for t in prompt_tiers or ():
        parts.append(f"above {tokens_label(t.above_input_tokens)} tokens: "
                     f"{_price_label(t.rates, base)}")
    return "; ".join(parts)
