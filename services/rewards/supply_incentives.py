"""Overlay supply-side incentives from the two aggregators onto pool dicts.

Sources:
  - Merkl LEND campaigns: candidate lookup {(chain_lower, proto, SYM): [apr,...]}
    from build_lend_lookup. The list multiplicity carries vault-level confidence:
    a key hit by ONE campaign (or several that agree) is a confident match; a key
    hit by several DIVERGING campaigns means the (chain, proto, symbol) collapsed
    multiple distinct vaults of the same asset — we cannot attribute a rate to THIS
    pool, so we refuse to fabricate one (the termmax-RLUSD-10001 bug).
  - ACI Merit map: {(defillama_chain, NORM_SYM): {'merit': apr, 'self': apr}} from
    parse_merit_aprs. merit+self are DISTINCT programs -> summed within ACI. ACI is
    keyed per (chain, asset) program (not per vault) -> always a confident source.

Cross-source rule: take the MAX of (confirmed merkl_lend, aci_total) — never sum
across sources (could be the same program surfaced twice). Never LOWER an existing
DefiLlama apyReward. Self present -> incentive_conditional=1.

When the only Merkl signal is UNCERTAIN (diverging vaults), we DON'T touch
apyReward (so it stays the conservative DefiLlama value and never enters the spread
math) but tag reward_source='merkl_uncertain' + reward_uncertain=1 so the dashboard
can still surface "a Merkl campaign exists here — verify the vault" rather than
hiding the signal.
"""
from config.config import normalize_symbol
from services.rewards.merkl_match import _norm_chain, _norm_proto, _norm_sym

# Candidate APRs on one key are treated as the SAME opportunity (confident) when
# the spread between them is within this ratio; beyond it they're distinct vaults
# we can't disambiguate -> uncertain.
AGREEMENT_RATIO = 1.15


def _classify_merkl(candidates: list[float]) -> tuple[float, str] | None:
    """(value, 'confirmed') | (max, 'uncertain') | None. Candidates are >0 (the
    lookup filtered apr<=0), so min>0 and the ratio is safe."""
    if not candidates:
        return None
    hi, lo = max(candidates), min(candidates)
    if len(candidates) == 1 or hi / lo <= AGREEMENT_RATIO:
        return hi, "confirmed"
    return hi, "uncertain"


def overlay_supply_incentives(pools: list[dict],
                              merkl_lend: dict[tuple[str, str, str], list[float]],
                              aci_map: dict[tuple[str, str], dict]) -> list[dict]:
    out: list[dict] = []
    for p in pools:
        merged = dict(p)
        chain_l = _norm_chain(p.get("chain"))
        sym_u = _norm_sym(p.get("symbol"))
        full_proto = _norm_proto(p.get("project"))
        proto_prefix = full_proto.split("-")[0] if "-" in full_proto else full_proto

        merkl = None
        for proto in (full_proto, proto_prefix):
            cands = merkl_lend.get((chain_l, proto, sym_u))
            if cands:
                merkl = _classify_merkl(cands)
                break

        merkl_confirmed = merkl[0] if merkl and merkl[1] == "confirmed" else 0.0

        aci = aci_map.get((p.get("chain"), normalize_symbol(p.get("symbol"))))
        aci_apr = (aci["merit"] + aci["self"]) if aci else 0.0

        incentive = max(merkl_confirmed, aci_apr)
        existing = merged.get("apyReward") or 0
        if incentive > existing:
            merged["apyReward"] = incentive
            merged["reward_source"] = "aci_merit" if aci_apr >= merkl_confirmed else "merkl_lend"
        elif merkl and merkl[1] == "uncertain" and merkl[0] > existing:
            # A real Merkl campaign exists but we can't attribute it to THIS vault.
            # Surface the signal without fabricating a rate or feeding the spread math.
            if merged.get("reward_source", "defillama") in ("defillama", "none", None):
                merged["reward_source"] = "merkl_uncertain"
            merged["reward_uncertain"] = 1

        if aci and aci.get("self"):
            merged["incentive_conditional"] = 1
        out.append(merged)
    return out
