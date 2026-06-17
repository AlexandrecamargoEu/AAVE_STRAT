"""Resolve a pool's contract address for on-chain fee reads. NO I/O.

GT-sourced rows carry the address in the pool_id ('gt:network:address').
llama-sourced rows (DefiLlama UUID, no address) are matched against the
GT-crawl harvest map keyed '{chain}|{NORMSYM}|{project}'."""
from config.config import normalize_symbol


def resolve_pool_address(pool_id: str, chain: str, project: str,
                         symbol: str, addr_map: dict) -> str | None:
    if pool_id.startswith("gt:"):
        addr = pool_id.split(":", 2)[-1]
        return addr or None
    # Key assumes one pool per (chain, pair, project); on collision the highest-TVL
    # entry wins (acceptable: a miss, or the dominant pool — never a crash).
    hit = addr_map.get(f"{chain}|{normalize_symbol(symbol)}|{project}")
    return hit[0] if hit else None
