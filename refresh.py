"""
Price refresh path for cheaprouter (S4b).

The S4a guard makes stale prices refuse; S4b is how you clear it without editing
JSON by hand — while never inventing a number.

Reality: there is no universal pricing API. So each provider declares a fetch
strategy in prices.json under "refresh":

    "refresh": {"strategy": "json_api", "url": "...", "map": {...}}   # fetchable
    "refresh": {"strategy": "manual"}                                # human-entered

check_drift() fetches every json_api provider, compares the fetched price against
the current table, and returns a structured report: matches, drifts (with old vs
new), fetch failures, and the manual providers that always need human eyes.

Crucially this module NEVER writes prices.json and NEVER advances verified_at.
It proposes; a human disposes. propose_updated_table() returns a *candidate* dict
for review — applying it is a deliberate, separate, human step. This keeps the
handover's hard rule intact: no invented or silently-guessed prices.

Price bands (SC4a): only a model's BASE prices (input, output, cache read) are
compared with the feed. Its `time_bands` / `prompt_tiers` are never drift-checked,
because the OpenRouter feed carries one price per model and has no bands; a human
checks them on the provider's page. A proposal changes only the base fields it
names and copies every band unchanged, and the fingerprint covers base-price
changes only, so a table without bands fingerprints exactly as before. When a
significant change lands on a model that has bands, the PR checklist adds a line
asking the verifier to re-check its bands too.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from typing import Optional

import httpx

from pricing_table import find_model, openrouter_id, raw_table, tier_models

FETCH_TIMEOUT = 15.0


@dataclass
class ProviderDrift:
    provider_id: str
    strategy: str
    status: str                       # "match" | "drift" | "fetch_failed" | "manual"
    detail: str = ""
    changes: list = field(default_factory=list)   # [{tier, model_id, field, old, new}]

    def to_dict(self) -> dict:
        return {
            "provider_id": self.provider_id,
            "strategy": self.strategy,
            "status": self.status,
            "detail": self.detail,
            "changes": self.changes,
        }


def _fetch_json(url: str) -> Optional[dict]:
    """GET a JSON pricing document. Returns None on any failure (best-effort)."""
    try:
        with httpx.Client(timeout=FETCH_TIMEOUT, follow_redirects=True) as c:
            r = c.get(url, headers={"Accept": "application/json"})
            r.raise_for_status()
            return r.json()
    except Exception:
        return None


# ─── OpenRouter shared feed (SC2) ─────────────────────────────────────────────
#
# OpenRouter (https://openrouter.ai/api/v1/models) exposes one public JSON feed
# covering hundreds of models — the programmatic price source S4b was built for.
# Two things make it different from the generic json_api path:
#   1. ONE endpoint serves ALL providers, so we fetch it once and index by model
#      id, rather than fetching per-provider.
#   2. Its prices are PER-TOKEN strings (e.g. "0.0000025"); our table is
#      per-1M-tokens, so every value is multiplied by 1_000_000.
# A model opts in with refresh: {"strategy": "openrouter", "ids": {tier: "<or-id>"}}.
# A tier that lists several models (SC3a) maps each one by its model_id instead:
#     "ids": {"tier_fast": {"<model_id>": "<or-id>", "<model_id>": "<or-id>"}}
# The plain string stays valid for a one-model tier; pricing_table validates both.

OPENROUTER_MODELS_URL = "https://openrouter.ai/api/v1/models"
_PER_TOKEN_TO_PER_1M = 1_000_000


def _index_openrouter(doc: dict) -> dict[str, dict]:
    """Index an OpenRouter /models response by model id → pricing dict."""
    out: dict[str, dict] = {}
    for m in (doc or {}).get("data", []):
        mid = m.get("id")
        if mid:
            out[mid] = m.get("pricing", {}) or {}
    return out


def _usable_price(value) -> Optional[float]:
    """A real price as a float, or None. Accepts only real numbers or numeric
    strings that are finite and > 0; booleans, NaN, infinities, zero and negatives
    are rejected (OpenRouter uses "-1" for a variable price, "0" for free)."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(f) or f <= 0:
        return None
    return f


def _or_price(pricing: dict, key: str) -> Optional[float]:
    """Pull one OpenRouter price (per-token string) and convert to per-1M float.
    None when the key is absent or its value is not a usable price (see
    _usable_price): that is a failed lookup for the field, never drift."""
    per_token = _usable_price(pricing.get(key))
    if per_token is None:
        return None
    per_1m = per_token * _PER_TOKEN_TO_PER_1M
    return per_1m if math.isfinite(per_1m) else None


# Map our table field → OpenRouter pricing key
_OR_FIELD_KEYS = {
    "input_price_per_1m": "prompt",
    "output_price_per_1m": "completion",
    "cached_input_price_per_1m": "input_cache_read",
}


def _extract_price(doc: dict, path: list) -> Optional[float]:
    """
    Walk a dotted/keyed path into a fetched JSON doc to pull one price value.
    path is a list of keys/indices, e.g. ["data", "gpt-4o", "input"].
    Returns None if the path doesn't resolve to a number.
    """
    cur = doc
    try:
        for key in path:
            cur = cur[key]
        return float(cur)
    except (KeyError, IndexError, TypeError, ValueError):
        return None


def check_drift(table: Optional[dict] = None) -> dict:
    """
    Compare fetchable provider prices against the current table.

    Returns a report dict:
      {
        "checked_at": <ISO>,
        "providers": [ProviderDrift...],
        "summary": {matches, drifts, fetch_failures, manual, total},
        "any_drift": bool,
      }

    Does not mutate anything. json_api providers are fetched; manual providers
    are reported as needing human verification, never auto-passed.
    """
    from datetime import datetime, timezone
    t = table or raw_table()
    results: list[ProviderDrift] = []

    # Fetch the OpenRouter feed once if any provider uses the openrouter strategy.
    _or_index: Optional[dict] = None
    _or_fetch_failed = False
    if any((p.get("refresh") or {}).get("strategy") == "openrouter"
           for p in t["providers"].values()):
        _or_doc = _fetch_json(OPENROUTER_MODELS_URL)
        if _or_doc is None:
            _or_fetch_failed = True
        else:
            _or_index = _index_openrouter(_or_doc)

    for pid, prov in t["providers"].items():
        refresh = prov.get("refresh") or {"strategy": "manual"}
        strategy = refresh.get("strategy", "manual")

        if strategy == "manual":
            results.append(ProviderDrift(pid, strategy, "manual",
                           detail="No programmatic source; requires human verification."))
            continue

        if strategy == "openrouter":
            if _or_fetch_failed or _or_index is None:
                results.append(ProviderDrift(pid, strategy, "fetch_failed",
                               detail=f"Could not fetch or parse {OPENROUTER_MODELS_URL}"))
                continue
            ids = refresh.get("ids", {})   # {tier: "<or-id>" | {model_id: "<or-id>"}}
            changes = []
            missing = []
            unusable = []   # feed carries the key, but not a real price ("-1", "0", "inf", true, ...)
            for tier, model, n in _each_model(prov):
                or_id = openrouter_id(ids, tier, model.get("model_id"), n)
                if not or_id:
                    continue
                pricing = _or_index.get(or_id)
                if pricing is None:
                    missing.append(or_id)
                    continue
                for field_name in ("input_price_per_1m", "output_price_per_1m",
                                   "cached_input_price_per_1m"):
                    if field_name not in model:
                        continue  # e.g. no cache price in our table for this model
                    or_key = _OR_FIELD_KEYS[field_name]
                    fetched = _or_price(pricing, or_key)
                    if fetched is None:
                        if pricing.get(or_key) is not None:
                            # A failed lookup for this field, like a missing model id.
                            unusable.append(f"{tier}.{field_name}")
                        continue
                    current = float(model[field_name])
                    # OpenRouter values are already per-1M after conversion; compare
                    # with a small relative tolerance to avoid float-noise drifts.
                    if abs(fetched - current) > max(1e-9, 1e-6 * current):
                        changes.append({"tier": tier, "model_id": model.get("model_id"),
                                        "field": field_name,
                                        "old": current, "new": round(fetched, 8)})
            if missing or unusable:
                parts = []
                if missing:
                    parts.append(f"model id(s) not found in feed: {missing}")
                if unusable:
                    parts.append(f"unusable feed value(s) for: {unusable}")
                detail = "; ".join(parts)
                if changes:
                    results.append(ProviderDrift(pid, strategy, "drift",
                                   detail=f"{len(changes)} price(s) differ; " + detail, changes=changes))
                else:
                    results.append(ProviderDrift(pid, strategy, "fetch_failed", detail=detail))
            elif changes:
                results.append(ProviderDrift(pid, strategy, "drift",
                               detail=f"{len(changes)} price(s) differ from the table.",
                               changes=changes))
            else:
                results.append(ProviderDrift(pid, strategy, "match",
                               detail="Fetched prices match the table."))
            continue

        if strategy == "json_api":
            url = refresh.get("url")
            price_map = refresh.get("map", {})  # {tier: {field: [json path]}}
            doc = _fetch_json(url) if url else None
            if doc is None:
                results.append(ProviderDrift(pid, strategy, "fetch_failed",
                               detail=f"Could not fetch or parse {url}"))
                continue

            changes = []
            unchecked = []   # mapped tiers of several models (rejected at load, SC3a)
            for tier, model, n in _each_model(prov):
                if n > 1:
                    # The json_api map is per tier: one model only. Never let
                    # such a tier pass as a match.
                    if tier in price_map and tier not in unchecked:
                        unchecked.append(tier)
                    continue
                tier_map = price_map.get(tier, {})
                for field_name in ("input_price_per_1m", "output_price_per_1m"):
                    path = tier_map.get(field_name)
                    if not path:
                        continue
                    fetched = _extract_price(doc, path)
                    if fetched is None:
                        continue
                    current = float(model[field_name])
                    if abs(fetched - current) > 1e-9:
                        changes.append({"tier": tier, "model_id": model.get("model_id"),
                                        "field": field_name,
                                        "old": current, "new": fetched})
            note = (f"tier(s) {unchecked} not checked: the json_api map is per tier "
                    f"and the tier lists several models; requires human verification."
                    if unchecked else "")
            if changes:
                results.append(ProviderDrift(pid, strategy, "drift",
                               detail=f"{len(changes)} price(s) differ from the table."
                                      + (f" {note}" if note else ""),
                               changes=changes))
            elif unchecked:
                results.append(ProviderDrift(pid, strategy, "manual", detail=note))
            else:
                results.append(ProviderDrift(pid, strategy, "match",
                               detail="Fetched prices match the table."))
            continue

        results.append(ProviderDrift(pid, strategy, "manual",
                       detail=f"Unknown strategy {strategy!r}; treated as manual."))

    summary = {
        "matches": sum(1 for r in results if r.status == "match"),
        "drifts": sum(1 for r in results if r.status == "drift"),
        "fetch_failures": sum(1 for r in results if r.status == "fetch_failed"),
        "manual": sum(1 for r in results if r.status == "manual"),
        "total": len(results),
    }
    return {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "providers": [r.to_dict() for r in results],
        "summary": summary,
        "any_drift": summary["drifts"] > 0,
    }


def _each_model(prov: dict):
    """(tier, model dict, number of models in that tier) for every model a
    provider lists, in prices.json order (SC3a)."""
    for tier, entry in prov.get("models", {}).items():
        ms = tier_models(entry)
        for m in ms:
            yield tier, m, len(ms)


def _target_model(table: dict, provider: str, tier: str, model_id: Optional[str]) -> dict:
    """The model dict a change applies to. A change names its model_id; one
    without (a pre-SC3a report) is only unambiguous on a one-model tier."""
    entry = table["providers"][provider]["models"][tier]
    if model_id is not None:
        m = find_model(entry, model_id)
        if m is None:
            raise KeyError(f"{provider} {tier} lists no model {model_id!r}")
        return m
    ms = tier_models(entry)
    if len(ms) != 1:
        raise KeyError(f"{provider} {tier} lists {len(ms)} models; the change must name a model_id")
    return ms[0]


def propose_updated_table(report: dict, table: Optional[dict] = None) -> dict:
    """
    Build a CANDIDATE price table applying only the drifts found by check_drift().

    This is a proposal for human review — it is NOT written to disk and does NOT
    set verified_at (the caller must do that deliberately, only after verifying).
    Manual and fetch-failed providers are left untouched.
    """
    import copy
    t = copy.deepcopy(table or raw_table())
    for prov_report in report["providers"]:
        if prov_report["status"] != "drift":
            continue
        pid = prov_report["provider_id"]
        for ch in prov_report["changes"]:
            _target_model(t, pid, ch["tier"], ch.get("model_id"))[ch["field"]] = ch["new"]
    # Deliberately do NOT touch verified_at here. A human sets it on confirmation.
    t["_candidate"] = True
    return t


def format_drift_report(report: dict) -> str:
    """Human-readable summary of a drift report."""
    s = report["summary"]
    lines = [
        f"Price drift check — {report['checked_at']}",
        f"  matches: {s['matches']}  drifts: {s['drifts']}  "
        f"fetch-failed: {s['fetch_failures']}  manual: {s['manual']}  (of {s['total']})",
        "",
    ]
    for p in report["providers"]:
        tag = {"match": "✓", "drift": "≠", "fetch_failed": "✗", "manual": "…"}.get(p["status"], "?")
        lines.append(f"  {tag} {p['provider_id']:10s} [{p['strategy']}] {p['detail']}")
        for ch in p.get("changes", []):
            where = ch["tier"] + (f"[{ch['model_id']}]" if ch.get("model_id") else "")
            lines.append(f"        {where}.{ch['field']}: {ch['old']} → {ch['new']}")
    if s["drifts"]:
        lines.append("")
        lines.append("Review the proposed changes, verify against the provider's pricing page,")
        lines.append("then update prices.json and set verified_at to today. Nothing was changed.")
    return "\n".join(lines)


# ─── Observed-vs-verified validation (SP1d) ───────────────────────────────────
#
# Compares OBSERVED-tier history (what real completions actually cost, from the
# router) against the VERIFIED table. Observed matching verified is a confidence
# signal; observed materially diverging is a drift trigger — "reality disagrees,
# go verify" — stronger than a feed comparison because it's real spend.
#
# This NEVER changes any price. Observed data challenges the verified tier; it
# does not promote into it (provenance.can_promote is always False). The output is
# a report a human (or SC8) acts on.

OBSERVED_DRIFT_THRESHOLD = 0.15   # >15% divergence flags a re-verify


def observed_validation(table: Optional[dict] = None, limit: int = 1000) -> dict:
    """
    Compare recent observed unit-costs to the verified table.

    Returns { checked_at, findings: [...], summary }. Each finding classifies a
    provider/model/field as 'confirms' (observed ~ verified) or 'diverges'
    (observed materially off → re-verify signal). Providers with no observed data
    simply don't appear. Never mutates the table.
    """
    from datetime import datetime, timezone
    import price_history as ph
    t = table or raw_table()

    # index verified prices: (provider, model_id, field) -> price
    verified = {}
    for pid, prov in t["providers"].items():
        for tier, m, _n in _each_model(prov):
            mid = m.get("model_id")
            for field in ("input_price_per_1m", "output_price_per_1m"):
                if field in m:
                    verified[(pid, mid, field)] = float(m[field])

    findings = []
    for e in ph.observed_entries(limit=limit):
        key = (e.get("provider"), e.get("model_id"), e.get("field"))
        v = verified.get(key)
        if v is None:
            continue
        obs = float(e["new"])
        if v <= 0:
            continue
        rel = abs(obs - v) / v
        findings.append({
            "provider": e["provider"], "model_id": e["model_id"], "field": e["field"],
            "verified": v, "observed": round(obs, 8), "rel_diff": round(rel, 4),
            "status": "diverges" if rel > OBSERVED_DRIFT_THRESHOLD else "confirms",
            "ts": e.get("ts"),
        })

    diverges = [f for f in findings if f["status"] == "diverges"]
    return {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "findings": findings,
        "summary": {
            "observed_points": len(findings),
            "confirms": len(findings) - len(diverges),
            "diverges": len(diverges),
            "threshold": OBSERVED_DRIFT_THRESHOLD,
        },
        "any_divergence": bool(diverges),
        "note": "Observed cost validates or challenges the verified table; it never becomes a published price.",
    }


# ─── Freshness SLA: scheduled drift check (SC7) ───────────────────────────────
#
# Pure functions over a check_drift() report and a price table, so the daily job
# (scripts/drift_check.py, run on a schedule by GitHub Actions) is testable
# without the network. They classify each feed change as significant or minor,
# compute the table's expiry, fingerprint the significant set, render the PR body,
# and build a proposal that applies ONLY significant changes.
#
# Provenance holds throughout: nothing here touches verified_at/verified_by or
# marks a price verified. Only openrouter-strategy (SC2) changes are classified;
# manual providers, a drifting provider on any other strategy, and fetch-failed
# providers are listed for a human and never proposed.

import hashlib
from datetime import date, datetime, timedelta

DEFAULT_THRESHOLD_PCT = 5.0
DEFAULT_EXPIRY_WARN_DAYS = 10
FINGERPRINT_MARKER = "sc7-fingerprint"
_PROPOSABLE_STRATEGY = "openrouter"


def drift_pct(table_value: float, feed_value: float) -> Optional[float]:
    """|feed - table| / table * 100. None when the table price is 0 and the feed
    price is not (an infinite relative change)."""
    table_value, feed_value = float(table_value), float(feed_value)
    if table_value == 0:
        return None if feed_value != 0 else 0.0
    return abs(feed_value - table_value) / table_value * 100.0


def is_significant(table_value: float, feed_value: float, threshold_pct: float) -> bool:
    """Significant when the drift is >= threshold_pct (inclusive). A table price of
    0 with a non-zero feed price is always significant."""
    pct = drift_pct(table_value, feed_value)
    if pct is None:
        return True
    # Round away float noise so exactly N% counts as N% (0.10 -> 0.105 is 5%).
    return round(pct, 6) >= threshold_pct


def classify_drift(report: dict, table: dict,
                   threshold_pct: float = DEFAULT_THRESHOLD_PCT) -> dict:
    """
    Split a check_drift() report into significant and minor changes.

    Returns {"significant", "minor", "fetch_failed", "manual"}. Each change is
    {provider, tier, model_id, field, table, feed, pct}; pct is None when the
    table price is 0. Only openrouter-strategy providers are classified; a
    drifting provider on any other strategy is listed as manual.
    """
    significant, minor, fetch_failed, manual = [], [], [], []
    for p in report.get("providers", []):
        pid, status = p["provider_id"], p["status"]
        if status == "fetch_failed":
            fetch_failed.append(pid)
            continue
        if status == "manual" or (status == "drift" and p.get("strategy") != _PROPOSABLE_STRATEGY):
            manual.append(pid)
            continue
        if status != "drift":
            continue
        models = table["providers"].get(pid, {}).get("models", {})
        for ch in p.get("changes", []):
            old, new = float(ch["old"]), float(ch["new"])
            pct = drift_pct(old, new)
            model_id = ch.get("model_id")
            if model_id is None:   # a pre-SC3a change: the tier's only model
                ms = tier_models(models[ch["tier"]]) if ch["tier"] in models else []
                if len(ms) > 1:
                    raise ValueError(f"{pid} {ch['tier']} lists {len(ms)} models; "
                                     f"the change must name a model_id")
                model_id = ms[0].get("model_id") if ms else None
            item = {
                "provider": pid,
                "tier": ch["tier"],
                "model_id": model_id,
                "field": ch["field"],
                "table": old,
                "feed": new,
                "pct": None if pct is None else round(pct, 2),
            }
            (significant if is_significant(old, new, threshold_pct) else minor).append(item)

    def key(c):
        # model_id sits before field so a multi-model tier's changes group by
        # model; within a one-model tier it is constant, so the order is as before.
        return (c["provider"], c["tier"], c["model_id"] or "", c["field"])

    return {
        "significant": sorted(significant, key=key),
        "minor": sorted(minor, key=key),
        "fetch_failed": sorted(fetch_failed),
        "manual": sorted(manual),
    }


def expiry_status(table: dict, today: date,
                  expiry_warn_days: int = DEFAULT_EXPIRY_WARN_DAYS) -> dict:
    """expires_on = verified_at + max_age_days. Warns when days_to_expiry <=
    expiry_warn_days, which includes an already-expired table (negative days)."""
    verified = datetime.strptime(table["verified_at"], "%Y-%m-%d").date()
    max_age = int(table["max_age_days"])
    expires_on = verified + timedelta(days=max_age)
    days_left = (expires_on - today).days
    return {
        "verified_at": verified.isoformat(),
        "max_age_days": max_age,
        "expires_on": expires_on.isoformat(),
        "days_to_expiry": days_left,
        "expiry_warning": days_left <= expiry_warn_days,
    }


def drift_fingerprint(significant: list, table: Optional[dict] = None) -> str:
    """sha256 hex of the sorted significant set, one 'provider|tier|field|table|feed'
    line each. Independent of input order. It changes when the proposed number
    changes, and also when the table value on the default branch changes while
    the feed stays the same, so the PR is refreshed against the new base.

    SC3a: a change on a tier that lists several models (per `table`) appends
    '|model_id', so two models of one tier drifting the same way can't share a
    fingerprint. A one-model tier keeps the original line, so fingerprints of
    drift PRs opened before SC3a stay the same and a closed one is not reopened."""
    def line(c):
        base = (f"{c['provider']}|{c['tier']}|{c['field']}|"
                f"{float(c['table'])!r}|{float(c['feed'])!r}")
        if table is not None and _models_in_tier(table, c["provider"], c["tier"]) > 1:
            base += f"|{c['model_id']}"
        return base
    lines = sorted(line(c) for c in significant)
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def _models_in_tier(table: dict, provider: str, tier: str) -> int:
    entry = table.get("providers", {}).get(provider, {}).get("models", {}).get(tier)
    return 0 if entry is None else len(tier_models(entry))


def no_feed_signal(report: dict) -> bool:
    """True when no openrouter-strategy provider produced a usable result (every
    one is fetch_failed, or there are none): the check says nothing about drift."""
    ors = [p for p in report.get("providers", []) if p.get("strategy") == _PROPOSABLE_STRATEGY]
    return all(p["status"] == "fetch_failed" for p in ors)


def build_sla_report(report: dict, table: dict, today: date,
                     threshold_pct: float = DEFAULT_THRESHOLD_PCT,
                     expiry_warn_days: int = DEFAULT_EXPIRY_WARN_DAYS) -> dict:
    """The SC7 JSON document (contract shape) from a check_drift() report."""
    cls = classify_drift(report, table, threshold_pct)
    out = {"checked_at": report.get("checked_at")}
    out.update(expiry_status(table, today, expiry_warn_days))
    out.update({
        "threshold_pct": float(threshold_pct),
        "significant": cls["significant"],
        "minor": cls["minor"],
        "fetch_failed": cls["fetch_failed"],
        "manual": cls["manual"],
        "fingerprint": drift_fingerprint(cls["significant"], table),
    })
    banded = _banded_changes(cls["significant"], table)
    if banded:   # SC4a: only for tables with bands, so other reports are unchanged
        out["banded_models"] = banded
    return out


def _banded_changes(significant: list, table: dict) -> list:
    """{provider, tier, model_id} of each significantly drifting model that has
    price bands (not drift-checked; see the module doc), each once, in order."""
    from bands import has_bands
    out = []
    for c in significant:
        try:
            m = _target_model(table, c["provider"], c["tier"], c.get("model_id"))
        except KeyError:
            continue
        item = {"provider": c["provider"], "tier": c["tier"], "model_id": m.get("model_id")}
        if has_bands(m) and item not in out:
            out.append(item)
    return out


def apply_significant(table: dict, significant: list) -> dict:
    """A deep copy of the table with ONLY the given (significant) changes applied.
    verified_at / verified_by are never touched and no _candidate key is added.

    Second line of defence behind _or_price: raises ValueError for any proposed
    value that is not a real, finite, positive number, so a proposal can never
    carry NaN/Infinity (invalid strict JSON), a zero, a negative or a boolean."""
    import copy
    for c in significant:
        v = c["feed"]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0:
            raise ValueError(f"refusing to propose {v!r} for {c['provider']} {c['tier']} "
                             f"{c['field']}: not a finite positive price")
    t = copy.deepcopy(table)
    t.pop("_candidate", None)
    for c in significant:
        _target_model(t, c["provider"], c["tier"], c.get("model_id"))[c["field"]] = c["feed"]
    return t


def dump_like(table: dict, original_text: str) -> str:
    """Serialise a table formatted exactly like prices.json (indent 2, key order
    kept, trailing newline as the original has it), so a diff shows only the
    changed numbers. Uses whichever ensure_ascii setting reproduces the original."""
    trailing = "\n" if original_text.endswith("\n") else ""
    original = json.loads(original_text)
    ensure_ascii = False
    if json.dumps(original, indent=2, ensure_ascii=True) + trailing == original_text:
        ensure_ascii = True
    return json.dumps(table, indent=2, ensure_ascii=ensure_ascii) + trailing


def _fmt_price(v) -> str:
    return f"{float(v):g}"


def _fmt_pct(c: dict) -> str:
    if c["pct"] is None:
        return "new (table 0)"
    sign = "+" if c["feed"] > c["table"] else "-"
    return f"{sign}{c['pct']:g}%"


def _change_rows(changes: list) -> list:
    if not changes:
        return ["None."]
    rows = ["| Provider | Tier | Model | Field | Table → Feed | Change |",
            "|---|---|---|---|---|---|"]
    for c in changes:
        rows.append(f"| {c['provider']} | {c['tier']} | `{c['model_id']}` | `{c['field']}` | "
                    f"{_fmt_price(c['table'])} → {_fmt_price(c['feed'])} | {_fmt_pct(c)} |")
    return rows


def render_drift_markdown(sla: dict, pricing_urls: dict) -> str:
    """The PR body (SC7 contract): significant changes, a per-change verification
    checklist with each provider's pricing URL, the proxy-provenance warning,
    minor drifts, fetch-failed and manual providers, expiry status, and the
    hidden fingerprint marker."""
    sig = sla["significant"]
    lines = [
        "## Price drift check (SC7)",
        "",
        f"Checked at `{sla['checked_at']}` against the OpenRouter feed. Threshold: "
        f"**{sla['threshold_pct']:g}%**. A change at or above it is significant and proposed "
        f"here; smaller drifts are listed as minor and never proposed.",
        "",
        "**These numbers come from the OpenRouter feed (proxy provenance), not from the "
        "providers. Check each one on the provider's own pricing page before merging, and "
        "update `verified_at` and `verified_by` in prices.json yourself. This PR leaves both "
        "unchanged and does not make any price verified.**",
        "",
        f"### Significant changes ({len(sig)})",
        "",
        *_change_rows(sig),
        "",
        "### Verification checklist",
        "",
    ]
    for c in sig:
        url = pricing_urls.get(c["provider"]) or "(no pricing URL in prices.json)"
        lines.append(f"- [ ] {c['provider']} {c['tier']} `{c['model_id']}` `{c['field']}`: "
                     f"{_fmt_price(c['table'])} → {_fmt_price(c['feed'])}, check on {url}")
    for b in sla.get("banded_models", []):
        url = pricing_urls.get(b["provider"]) or "(no pricing URL in prices.json)"
        lines.append(f"- [ ] {b['provider']} {b['tier']} `{b['model_id']}` has price bands "
                     f"(time_bands / prompt_tiers), which the feed does not carry and this PR "
                     f"leaves unchanged: re-check them on {url}")
    lines.append("- [ ] `verified_at` and `verified_by` updated by a human after checking")

    if sla["expiry_warning"]:
        when = (f"expires in {sla['days_to_expiry']} day(s)" if sla["days_to_expiry"] >= 0
                else f"expired {-sla['days_to_expiry']} day(s) ago")
        expiry = f"**Warning: {when}.**"
    else:
        expiry = f"OK, {sla['days_to_expiry']} day(s) left."
    lines += [
        "",
        f"### Minor drifts ({len(sla['minor'])}, below threshold, not proposed)",
        "",
        *_change_rows(sla["minor"]),
        "",
        "### Not checked against the feed",
        "",
        f"- Fetch failed (no signal, never treated as drift): {', '.join(sla['fetch_failed']) or 'none'}",
        f"- Manual (needs a manual check on the provider's page): {', '.join(sla['manual']) or 'none'}",
        "",
        "### Expiry",
        "",
        f"`verified_at` {sla['verified_at']} + {sla['max_age_days']} days: expires on "
        f"{sla['expires_on']}. {expiry}",
        "",
        f"<!-- {FINGERPRINT_MARKER}: {sla['fingerprint']} -->",
    ]
    return "\n".join(lines) + "\n"
