"""Match Merkl BORROW opportunities to DefiLlama pools (spec 2b.A, Q6).

Match key: (chain name lowercased, protocol id lowercased, asset symbol uppercased).

Protocol id matching: Merkl uses 'aave', DefiLlama uses 'aave-v3' — we try the
full project string first, then the prefix before '-' (handles aave-v3/-v2,
compound-v3, morpho-blue, etc.).
"""


# Merkl occasionally serves placeholder/garbage APRs on LIVE campaigns (e.g. a
# TermMax RLUSD vault reporting apr=10001). No real lending incentive approaches
# this; anything at/above the ceiling is dropped on both the borrow and supply
# paths. Well below validators._IMPOSSIBLE_APY (10_000) so it catches placeholders
# without touching plausible campaigns (highest real LEND apr observed ~11%).
MAX_SANE_APR = 1000.0


def _norm_chain(s: str | None) -> str:
    return (s or "").lower().strip()


def _norm_proto(s: str | None) -> str:
    return (s or "").lower().strip()


def _norm_sym(s: str | None) -> str:
    return (s or "").upper().strip()


def build_rebate_lookup(opps: list[dict]) -> dict[tuple[str, str, str], float]:
    """Returns {(chain, protocol, symbol): max_apr}. Picks max if multiple opps match.

    Opportunities with apr <= 0 are skipped — a zero-APR Merkl entry would
    silently clobber a pool's `apyRewardBorrow=None` if inserted.
    """
    out: dict[tuple[str, str, str], float] = {}
    for o in opps:
        apr = float(o.get("apr") or 0)
        if apr <= 0 or apr >= MAX_SANE_APR:
            continue
        chain = _norm_chain((o.get("chain") or {}).get("name"))
        proto = _norm_proto((o.get("protocol") or {}).get("id"))
        for t in o.get("tokens") or []:
            sym = _norm_sym(t.get("symbol"))
            if not (chain and proto and sym):
                continue
            key = (chain, proto, sym)
            if apr > out.get(key, 0):
                out[key] = apr
    return out


def build_lend_lookup(opps: list[dict]) -> dict[tuple[str, str, str], list[float]]:
    """Like build_rebate_lookup but keeps EVERY candidate apr per key instead of
    collapsing to max — the supply overlay needs the multiplicity to tell a
    vault-level match (one campaign on the key) from an unattributable one (many
    vaults of the same asset collapsed onto the underlying symbol).

    Same sanity cap and apr>0 filter as build_rebate_lookup.
    """
    out: dict[tuple[str, str, str], list[float]] = {}
    for o in opps:
        apr = float(o.get("apr") or 0)
        if apr <= 0 or apr >= MAX_SANE_APR:
            continue
        chain = _norm_chain((o.get("chain") or {}).get("name"))
        proto = _norm_proto((o.get("protocol") or {}).get("id"))
        for t in o.get("tokens") or []:
            sym = _norm_sym(t.get("symbol"))
            if not (chain and proto and sym):
                continue
            out.setdefault((chain, proto, sym), []).append(apr)
    return out


def overlay_rebates(pools: list[dict], rebates: dict[tuple[str, str, str], float]) -> list[dict]:
    """For each pool, look up the Merkl rebate by (chain, protocol_prefix, symbol).

    Sets `apyRewardBorrow = max(existing, merkl_apr)` and marks
    `reward_source_borrow = 'merkl'` when Merkl supplied the value.
    """
    out: list[dict] = []
    for p in pools:
        merged = dict(p)
        chain = _norm_chain(p.get("chain"))
        sym = _norm_sym(p.get("symbol"))
        full_proto = _norm_proto(p.get("project"))
        proto_prefix = full_proto.split("-")[0] if "-" in full_proto else full_proto

        merkl_apr = None
        for proto in (full_proto, proto_prefix):
            r = rebates.get((chain, proto, sym))
            if r is not None:
                merkl_apr = r
                break

        if merkl_apr is not None:
            existing = p.get("apyRewardBorrow")
            if existing is None or merkl_apr > existing:
                merged["apyRewardBorrow"] = merkl_apr
                merged["reward_source_borrow"] = "merkl"
            else:
                merged.setdefault("reward_source_borrow", "defillama")
        else:
            merged.setdefault("reward_source_borrow", "defillama" if p.get("apyRewardBorrow") else "none")

        out.append(merged)
    return out
