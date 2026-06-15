"""Pure DEX-pool classification. NO I/O — analyzer-twin (config dicts injected).

Type: poolMeta markers win over the project-slug map (raydium-amm hosts both
Concentrated and Standard pools and labels each in poolMeta); unknown -> '?'.
Markers are PREFIX matches, first match wins — "CL" intentionally covers
"CL 0.05%"/"CL1 - …" and must stay LAST in meta_markers (longer markers first).
Fee: only unambiguous percent patterns ("0.3%", "CL 0.05%") — aerodrome's
"CL1 - 0.00" is tick-spacing-like, dynamic-fee DEXes have nothing: both -> None,
never guessed. CEX match: fold wrappers (WETH->ETH), then membership in the full
Binance coin list; empty list (keyless dev) -> '?' for everything."""
import re

from config.config import normalize_symbol

_FEE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%")
_MAX_FEE_PCT = 10.0   # fee tiers above this are adapter junk (cetus "100%"), not fees


# slug-suffix fallback for the long tail of forks (Paul 12-jun top-50 backfill):
# only fires when the project is absent from the explicit map. Order matters —
# '-dlmm' before '-cl' would never be reached the other way around.
_SUFFIX_TYPES = (("-dlmm", "LB"), ("-clmm", "CL"), ("-cl", "CL"), ("-v3", "CL"),
                 ("-amm", "AMM"), ("-v2", "AMM"))


def classify_pool_type(project: str, pool_meta: str | None,
                       type_by_project: dict, meta_markers: dict) -> str:
    meta = pool_meta or ""
    for marker, ptype in meta_markers.items():
        if meta.startswith(marker):
            return ptype
    if project in type_by_project:
        return type_by_project[project]
    for suffix, ptype in _SUFFIX_TYPES:
        if project.endswith(suffix):
            return ptype
    return "?"


def parse_fee_pct(pool_meta: str | None) -> float | None:
    if not pool_meta:
        return None
    m = _FEE_RE.search(pool_meta)
    if not m:
        return None
    fee = float(m.group(1))
    return fee if 0 < fee <= _MAX_FEE_PCT else None


def family_covered(dex_id: str, families: list[str]) -> bool:
    """True when a GT dex id belongs to a DefiLlama-covered DEX family.
    GT suffixes ids per chain/version (uniswap-v4-base, aerodrome-slipstream-3,
    curve-base) — exact-id matching let ~100 dupes through on Base (PoC 12-jun).
    Boundary-aware prefix: 'curve-base' matches family 'curve'; 'curvex' does NOT."""
    for f in families:
        if dex_id == f or dex_id.startswith(f + "-") or dex_id.startswith(f + "_"):
            return True
    return False


def cex_legs(symbol: str, spot: set, futures: set, withdraw: set, wrapper_map: dict) -> list[dict]:
    """Per-LEG Binance availability for a DEX pair (Paul 12-jun: 'usdc-sol = is sol
    on binance spot? on binance futures?' — per pool, not % per platform).

    Each leg (wrapper-folded, WETH->ETH) gets {sym, spot, fut, wd} booleans; a flag
    is None when the corresponding asset list isn't cached (renders '?'), never a
    guessed False. sym keeps the ORIGINAL leg ticker for display."""
    out = []
    for leg in (symbol or "").split("-"):
        leg = leg.strip()
        if not leg:
            continue
        folded = wrapper_map.get(normalize_symbol(leg), normalize_symbol(leg))
        out.append({
            "sym": leg,
            "spot": (folded in spot) if spot else None,
            "fut": (folded in futures) if futures else None,
            "wd": (folded in withdraw) if withdraw else None,
        })
    return out


def resolve_protocol_volumes(overview_protocols: list[dict], our_projects: list[str],
                             aliases: dict | None = None) -> dict:
    """{our project slug: {"d1": 24h vol, "d7": 7d vol}} from DefiLlama overview/dexs.

    The yields feed has no per-pool volume for many DEXes (dedust, curve, orca…);
    the overview product carries the PROTOCOL aggregate under a display name.
    `aliases` ({our slug: DefiLlama name/slug}) wins first — for renames the fuzzy
    matcher can't bridge (rhea-finance = DefiLlama 'Rhea Dex'/ref-finance). Then
    fuzzy on alnum-stripped names: exact, trailing 'dex' dropped, then prefix
    containment (>=4 chars, longest candidate wins). No match, or both windows
    null -> absent (advisory display data, never guessed); a missing window stays None."""
    def strip(x):
        return re.sub(r"[^a-z0-9]", "", (x or "").lower())

    aliases = aliases or {}
    by_name = {}
    for p in overview_protocols:
        vols = {"d1": p.get("total24h"), "d7": p.get("total7d")}
        if vols["d1"] is None and vols["d7"] is None:
            continue
        # index under every identifier the protocol exposes so an alias can target
        # name, slug or module ("Rhea Dex" / "rhea-dex" / "ref-finance")
        for key in (p.get("name"), p.get("slug"), p.get("module")):
            n = strip(key)
            if n:
                by_name.setdefault(n, vols)
    out = {}
    for proj in our_projects:
        if proj in aliases:
            hit = by_name.get(strip(aliases[proj]))
            if hit is not None:
                out[proj] = hit
            continue
        sp = strip(proj)
        candidates = []
        for n, vols in by_name.items():
            if sp == n or sp.removesuffix("dex") == n or sp == n.removesuffix("dex"):
                candidates.append((2, len(n), n))
            elif len(min(sp, n, key=len)) >= 4 and (sp.startswith(n) or n.startswith(sp)):
                candidates.append((1, len(n), n))
        if candidates:
            out[proj] = by_name[max(candidates)[2]]
    return out


def cex_match(symbol: str, binance_coins: set, wrapper_map: dict) -> str:
    if not binance_coins:
        return "?"
    legs = [l for l in (symbol or "").split("-") if l]
    if not legs:
        return "?"
    folded = [wrapper_map.get(normalize_symbol(l.strip()), normalize_symbol(l.strip())) for l in legs]
    hits = sum(1 for f in folded if f in binance_coins)
    if hits == len(folded):
        return "full"
    return "partial" if hits else "none"
