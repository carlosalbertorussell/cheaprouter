#!/usr/bin/env python3
"""
Regenerate the pricing table in MCPIZE_LISTING.md from prices.json (ST4).

The block between the BEGIN/END markers is owned by this script; everything
else in the listing is hand-written. Run from anywhere:

    python scripts/gen_listing.py           # rewrite the block in place
    python scripts/gen_listing.py --check   # exit 1 if the block is out of date

tests/test_listing.py runs the --check logic, so CI fails when the listing's
prices drift from prices.json.
"""

import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import bands  # noqa: E402  (no import side effects: never loads prices.json)
PRICES = ROOT / "prices.json"
LISTING = ROOT / "MCPIZE_LISTING.md"

BEGIN = "<!-- BEGIN GENERATED: prices (scripts/gen_listing.py) -->"
END = "<!-- END GENERATED: prices -->"

TIER_ORDER = ["tier_fast", "tier_balanced", "tier_powerful"]
TIER_LABEL = {"tier_fast": "fast", "tier_balanced": "balanced", "tier_powerful": "powerful"}
CARRIED_MARK = "CARRIED, NOT RE-READ"


def _fmt(x) -> str:
    """Price with at least two decimals, no trailing float noise."""
    if x is None:
        return "—"
    s = f"{float(x):.6f}".rstrip("0")
    whole, _, frac = s.partition(".")
    return f"{whole}.{frac.ljust(2, '0')}"


def carried_providers(table: dict) -> list[str]:
    """Providers whose prices.json notes say their prices were carried, not re-read."""
    notes = table.get("notes", {})
    return [pid for pid in table["providers"]
            if any(k.startswith(pid) and CARRIED_MARK in str(v) for k, v in notes.items())]


def tier_models(entry) -> list:
    """A tier's models: one object (the original form) or a list of them (SC3a).
    Same rule as pricing_table.tier_models, without importing it (which would
    load the shipped prices.json rather than the table passed in)."""
    return [entry] if isinstance(entry, dict) else list(entry)


def rows(table: dict) -> list[str]:
    """One row per provider per distinct model/price, tiers merged (e.g. fast/balanced).
    A tier listing several models (SC3a) gives each its own row."""
    carried = set(carried_providers(table))
    out = []
    for pid, p in table["providers"].items():
        groups: list[tuple[tuple, list[str]]] = []
        for tier in TIER_ORDER:
            for m in tier_models(p["models"][tier]):
                key = (m["model_id"], m["input_price_per_1m"], m["output_price_per_1m"],
                       m.get("cached_input_price_per_1m"),
                       json.dumps({k: m[k] for k in ("time_bands", "prompt_tiers") if k in m},
                                  sort_keys=True))
                for k, tiers in groups:
                    if k == key:
                        tiers.append(TIER_LABEL[tier])
                        break
                else:
                    groups.append((key, [TIER_LABEL[tier]]))
        status = "carried, not re-read" if pid in carried else "re-read"
        for (model_id, inp, outp, cache, _bands), tiers in groups:
            out.append(f"| {p['name']} | {'/'.join(tiers)} | {model_id} | {_fmt(inp)} "
                       f"| {_fmt(outp)} | {_fmt(cache)} | {status} |")
    return out


def band_rows(table: dict) -> list[str]:
    """SC4a: one line per model with price bands, e.g.
    '- DeepSeek deepseek-flash (fast): 2x 01:00–04:00, 06:00–10:00 UTC Mon–Fri'.
    Empty for a table without bands."""
    out = []
    for p in table["providers"].values():
        seen = []
        for tier in TIER_ORDER:
            for m in tier_models(p["models"][tier]):
                if not bands.has_bands(m):
                    continue
                base = bands.Rates(float(m["input_price_per_1m"]), float(m["output_price_per_1m"]),
                                   None if m.get("cached_input_price_per_1m") is None
                                   else float(m["cached_input_price_per_1m"]))
                tb = bands.parse_time_bands(m["time_bands"]) if "time_bands" in m else ()
                pt = bands.parse_prompt_tiers(m["prompt_tiers"]) if "prompt_tiers" in m else ()
                text = f"- {p['name']} {m['model_id']}: {bands.describe(base, tb, pt)}"
                for entry in seen:
                    if entry[0] == text:
                        entry[1].append(TIER_LABEL[tier])
                        break
                else:
                    seen.append((text, [TIER_LABEL[tier]]))
        for text, tiers in seen:
            name, _, rest = text.partition(": ")
            out.append(f"{name} ({'/'.join(tiers)}): {rest}")
    return out


def has_time_bands(table: dict) -> bool:
    return any("time_bands" in m for p in table["providers"].values()
               for e in p["models"].values() for m in tier_models(e))


def tier_winners(table: dict, input_tokens: int = 1000, output_tokens: int = 500) -> dict:
    """What route() picks per tier with every key supplied, no constraints, no
    cache and health ignored — computed, never hand-written. Time bands are
    left out (SC4a): the winners are at base prices, so the listing does not
    depend on the hour it was generated."""
    from providers import _build_providers
    from router import route
    table = copy.deepcopy(table)
    for p in table["providers"].values():
        for e in p["models"].values():
            for m in tier_models(e):
                m.pop("time_bands", None)
    registry = _build_providers(table)
    keys = {pid: "listing" for pid in registry}
    out = {}
    for tier in TIER_ORDER:
        w = route(registry, tier, input_tokens, output_tokens, keys, health_aware=False).winner
        out[tier] = f"{w.provider_name} {w.model_id}"
    return out


def render(table: dict) -> str:
    v = table["verified_at"]
    carried = [table["providers"][pid]["name"] for pid in carried_providers(table)]
    lines = [
        BEGIN,
        f"Prices are USD per 1M tokens from `prices.json` (verified_at {v}, "
        f"max_age_days {table['max_age_days']}). Cache = the cache-read rate cheaprouter "
        f"models; — means cached tokens are billed at the full input rate.",
        "",
        "| Provider | Tier | Model | Input | Output | Cache | Status |",
        "|----------|------|-------|------:|-------:|------:|--------|",
        *rows(table),
        "",
    ]
    br = band_rows(table)
    if br:
        lines += [
            "**Price bands** (USD per 1M tokens, input/output[/cache], or a multiple of the "
            "row's prices; the table shows base prices, which apply outside every band; "
            "times are UTC, start inclusive, end exclusive; \"above N tokens\" means a "
            "prompt of more than N input tokens, billed whole at that rate; a band without "
            "its own cache rate bills cached tokens at that band's input rate, not the "
            "base cache rate):",
            "",
            *br,
            "",
        ]
    if carried:
        lines.append(
            f"**Carried, not re-read on {v}:** {', '.join(carried)}. `prices.json` keeps "
            f"their previous values because no priced page could be read; treat them as "
            f"unverified until the next sweep.")
        lines.append("")
    lines.append(
        "These are list prices at standard context. DeepSeek is encoded at off-peak rates "
        "(peak is about 2x), Qwen at the Singapore endpoint with qwen-plus at the "
        "non-thinking rate. See the `notes` in `prices.json` for every caveat. Your "
        "negotiated rates may differ.")
    w = tier_winners(table)
    lines.append("")
    lines.append(
        f"With every key supplied, no constraints and no cache, routing picks "
        f"**{w['tier_fast']}** for fast, **{w['tier_balanced']}** for balanced and "
        f"**{w['tier_powerful']}** for powerful (1,000 input / 500 output tokens). "
        f"Other volumes, cache hits, `latency_sensitive` or excluded providers can "
        f"change the winner; `arbitrage_estimate_cost` shows it for your request."
        + (" These winners use base prices, outside every time band; at peak times "
           "routing prices the band." if has_time_bands(table) else ""))
    lines.append(END)
    return "\n".join(lines)


def splice(listing: str, block: str) -> str:
    start, end = listing.index(BEGIN), listing.index(END) + len(END)
    return listing[:start] + block + listing[end:]


def main(argv: list[str]) -> int:
    table = json.loads(PRICES.read_text())
    current = LISTING.read_text()
    updated = splice(current, render(table))
    if "--check" in argv:
        if updated != current:
            print("MCPIZE_LISTING.md pricing block is out of date; run scripts/gen_listing.py")
            return 1
        print("MCPIZE_LISTING.md pricing block matches prices.json")
        return 0
    LISTING.write_text(updated)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
