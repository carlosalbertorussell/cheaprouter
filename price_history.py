"""
Price history — the trajectory record (SP1b).

A snapshot answers "what does X cost?"; a *series* answers "how has X moved?" —
and under the financial-KPI framing (PRICING_STRATEGY.md) the series is the core
asset: a KPI's value is its trajectory, and a citable, provenanced record of LLM
price movement is the thing no scraper keeps well.

Design (per PRICING_SERVER_BLUEPRINT.md §7):
- **Append-only.** Each entry records one price change: what moved, from→to, with
  which provenance tier and source, when. Never mutated, never deleted.
- **Pluggable backend** (like S1) so the store choice isn't load-bearing:
    - FileHistoryBackend (default) — versioned append-only JSONL. Weekly-scale
      volume is tiny; git itself becomes the immutable audit log, which for a
      *certified* product is stronger provenance than a database. START HERE.
    - (later) Postgres/Timescale for live analytical queries at scale — same
      interface, swap without touching history logic.
- **Metadata only.** Prices + provenance. Never keys, never content — same
  invariant as S1, and it holds here too.

This module is standalone in SP1b: it defines the record, the store, capture, and
the query surface. Wiring capture into the verification flow is SP1d/SC8; nothing
here touches the router.
"""

from __future__ import annotations

import json
import os
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Protocol

from provenance import Tier

# Default history file — versioned in the repo so git is the audit log.
HISTORY_FILE = Path(os.getenv("PRICE_HISTORY_FILE", str(Path(__file__).parent / "price_history.jsonl")))

# Fields allowed in a history entry — the schema, enforced so nothing else leaks in.
_ALLOWED = frozenset({
    "ts", "provider", "model_id", "tier", "field", "old", "new",
    "provenance_tier", "source", "served_model_id",
})


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def build_entry(
    *,
    provider: str,
    model_id: str,
    tier: str,                    # capability tier: tier_fast/balanced/powerful
    field: str,                   # input_price_per_1m / output_price_per_1m / cached_input_price_per_1m
    old: Optional[float],
    new: float,
    provenance_tier: str,         # provenance.Tier value: verified/proxy/observed
    source: Optional[str] = None, # provider page URL, feed name, "router"
    ts: Optional[str] = None,
) -> dict:
    """Build one append-only history entry. The ONLY way entries are made."""
    Tier(provenance_tier)  # validate it's a real tier; raises on garbage
    return {
        "ts": ts or _now(),
        "provider": provider,
        "model_id": model_id,
        "tier": tier,
        "field": field,
        "old": round(old, 8) if old is not None else None,
        "new": round(float(new), 8),
        "provenance_tier": str(provenance_tier),
        "source": source,
    }


def _sanitize(entry: dict) -> dict:
    """Drop anything not in the schema — defense in depth against content/key leaks."""
    return {k: v for k, v in entry.items() if k in _ALLOWED}


# ─── Backend interface ────────────────────────────────────────────────────────

class HistoryBackend(Protocol):
    def append(self, entry: dict) -> None: ...
    def read(self, provider: Optional[str], model_id: Optional[str], limit: int) -> list[dict]: ...
    @property
    def name(self) -> str: ...


class FileHistoryBackend:
    """Append-only JSONL. Versioned in the repo → git is the immutable audit log."""

    def __init__(self, path: Optional[str] = None):
        self.path = Path(path) if path else HISTORY_FILE

    @property
    def name(self) -> str:
        return "file"

    def append(self, entry: dict) -> None:
        rec = _sanitize(entry)
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")

    def read(self, provider: Optional[str] = None, model_id: Optional[str] = None,
             limit: int = 1000) -> list[dict]:
        if not self.path.exists():
            return []
        out = []
        for line in reversed(self.path.read_text(encoding="utf-8").strip().splitlines()):
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if provider and rec.get("provider") != provider:
                continue
            if model_id and rec.get("model_id") != model_id:
                continue
            out.append(rec)
            if len(out) >= limit:
                break
        return out  # newest first


def get_backend() -> HistoryBackend:
    """File backend by default. (Postgres/Timescale later, same interface.)"""
    return FileHistoryBackend()


# ─── Capture ──────────────────────────────────────────────────────────────────

def record_change(
    *, provider: str, model_id: str, tier: str, field: str,
    old: Optional[float], new: float, provenance_tier: str,
    source: Optional[str] = None, backend: Optional[HistoryBackend] = None,
) -> dict:
    """Append one price change to history. Best-effort; returns the stored entry."""
    entry = build_entry(provider=provider, model_id=model_id, tier=tier, field=field,
                        old=old, new=new, provenance_tier=provenance_tier, source=source)
    (backend or get_backend()).append(entry)
    return entry


def _old_model(old_entry, new_entry, model: dict) -> dict:
    """The old table's counterpart of one new model (SC3a): the same model_id in
    the same tier. When both tiers hold exactly one model, the old one is the
    counterpart even under a new model_id (a migration), as before SC3a."""
    from pricing_table import find_model, tier_models
    if old_entry is None:
        return {}
    found = find_model(old_entry, model.get("model_id"))
    if found is not None:
        return found
    olds = tier_models(old_entry)
    if len(olds) == 1 and len(tier_models(new_entry)) == 1:
        return olds[0]
    return {}


def record_diff(old_table: dict, new_table: dict, *, provenance_tier: str,
                source: Optional[str] = None, backend: Optional[HistoryBackend] = None) -> list[dict]:
    """
    Diff two price tables (raw prices.json dicts) and append an entry per changed
    price field. The bridge from a verified table update to the history series.

    Price bands (SC4a) are deliberately IGNORED: only a model's base prices
    (input, output, cache read) are diffed. An entry holds one scalar old -> new
    per field, and a band is a list of windows or thresholds with their own
    prices, so it has no single number to record; adding, changing or removing
    a band writes nothing. A base-price change on a model with bands is recorded
    as usual. The table's git history remains the record of band changes.
    """
    from pricing_table import tier_models   # lazy: importing it loads prices.json
    be = backend or get_backend()
    entries = []
    op = old_table.get("providers", {})
    npv = new_table.get("providers", {})
    for pid, prov in npv.items():
        for tier, entry in prov.get("models", {}).items():
            old_entry = op.get(pid, {}).get("models", {}).get(tier)
            for model in tier_models(entry):
                old_model = _old_model(old_entry, entry, model)
                for field in ("input_price_per_1m", "output_price_per_1m", "cached_input_price_per_1m"):
                    if field not in model:
                        continue
                    new_val = float(model[field])
                    old_raw = old_model.get(field)
                    old_val = float(old_raw) if old_raw is not None else None
                    # Record when the field is genuinely new (old_val is None) or changed.
                    if old_val is None or abs(new_val - old_val) > 1e-9:
                        e = build_entry(provider=pid, model_id=model.get("model_id", ""),
                                        tier=tier, field=field, old=old_val, new=new_val,
                                        provenance_tier=provenance_tier, source=source)
                        be.append(e)
                        entries.append(e)
    return entries


# ─── Query surface (the trajectory) ───────────────────────────────────────────

def history(provider: Optional[str] = None, model_id: Optional[str] = None,
            limit: int = 1000) -> list[dict]:
    """Recent change entries, newest first, optionally filtered."""
    return get_backend().read(provider, model_id, limit)


def trajectory(provider: str, model_id: str, field: str = "input_price_per_1m",
               limit: int = 1000) -> list[dict]:
    """
    The price series for one provider/model/field, oldest→newest — the 'chart'
    behind a ticker symbol. Each point: {ts, new}.
    """
    rows = [r for r in get_backend().read(provider, model_id, limit) if r.get("field") == field]
    rows.reverse()  # oldest first for a time series
    return [{"ts": r["ts"], "price": r["new"]} for r in rows]


def summary(limit: int = 1000) -> dict:
    """Aggregate: total changes, per-provider change counts, recent movement count."""
    rows = get_backend().read(limit=limit)
    if not rows:
        return {"total_changes": 0, "message": "No price history recorded yet."}
    by_provider: dict[str, int] = defaultdict(int)
    for r in rows:
        by_provider[r.get("provider", "unknown")] += 1
    return {
        "total_changes": len(rows),
        "changes_by_provider": dict(by_provider),
        "most_recent": rows[0].get("ts"),
    }


# ─── Observed signal (SP1d — the waist interaction) ───────────────────────────
#
# The router, after a real completion, knows what the call ACTUALLY cost. It
# records that here as an OBSERVED-tier entry — the empirical ground truth. This
# is a validation/drift SIGNAL, never a published price: an observed cost may be a
# caller's negotiated (SC5) or off-peak/regional (SC4) rate, so it can inform and
# challenge the verified table but must never auto-become a list price.
#
# CROSSING THE WAIST: this is the router writing to the shared spine (this module),
# NOT calling the pricing server. Tied at the waist (shared module), not entangled
# (no server-to-server call) — either server still stands alone. And it is
# METADATA ONLY: provider, model, tier, per-1M unit cost, timestamp. Never tokens
# of content, never keys. build_entry()/_sanitize() enforce the schema.

def record_observed(
    *, provider: str, model_id: str, tier: str,
    observed_input_per_1m: Optional[float] = None,
    observed_output_per_1m: Optional[float] = None,
    served_model_id: Optional[str] = None,
    backend: Optional[HistoryBackend] = None,
) -> list[dict]:
    """
    Record what a real completion effectively cost, as OBSERVED-tier history.

    The caller passes *effective per-1M unit prices* already derived from the
    completion's real cost and token counts — NOT raw usage, and never content or
    keys. Stored with provenance_tier='observed', source='router'. Returns the
    entries written (one per field supplied).

    `model_id` must be the price table's model ID (what prices.json lists), so
    refresh.observed_validation can match the entry to a verified price. The ID
    the provider reported back (often a dated snapshot of the same model) goes in
    `served_model_id`, stored only when it differs (ST5).

    The router passes the model's BASE table prices (SC4a), not a band's, so
    observed_validation keeps comparing like with like; a request priced in a
    time band or prompt tier is still recorded at base.
    """
    be = backend or get_backend()
    out = []
    for field, val in (("input_price_per_1m", observed_input_per_1m),
                       ("output_price_per_1m", observed_output_per_1m)):
        if val is None:
            continue
        e = build_entry(provider=provider, model_id=model_id, tier=tier, field=field,
                        old=None, new=float(val), provenance_tier="observed", source="router")
        if served_model_id and served_model_id != model_id:
            e["served_model_id"] = str(served_model_id)[:120]
        be.append(e)
        out.append(e)
    return out


def observed_entries(provider: Optional[str] = None, model_id: Optional[str] = None,
                     limit: int = 1000) -> list[dict]:
    """Recent OBSERVED-tier entries only (the empirical signal), newest first."""
    return [r for r in get_backend().read(provider, model_id, limit)
            if r.get("provenance_tier") == "observed"]
