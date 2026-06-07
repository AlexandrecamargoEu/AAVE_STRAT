"""Pure route execution-cost math. NO I/O. NO state. analyzer.py's twin.

Cost model (spec 2026-06-07): capital lives on Binance. Entry bridges it to
chain0 (withdrawFee, fraction 1.0), supplies, then per transition borrows and
either walks the asset across the street (same-chain edge: gas only) or round-
trips it through Binance (transfer + withdrawFee on the dest chain). Exit
mirrors everything in reverse and ends transferring the capital back to
Binance. Same-chain edges omit the intra-chain ERC-20 transfer in BOTH directions (entry
and exit) — it is folded into the adjacent approve+supply / approve+repay legs
(cents-level approximation; withdrawFee dominates 10-100x). Fees/mins arrive in COIN units; class_usd converts at read time.

min_capital = max(withdrawMin_usd / capital_fraction) over every bridge leg in
BOTH directions — the smallest capital Binance will physically move through
the whole cycle. Profitability is the client's job (payback/drag from an
editable capital — nothing static).
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class CostLeg:
    kind: str            # supply | borrow | bridge | transfer | repay | withdraw
    chain: str
    detail: str
    usd: float | None    # None = no data for this leg (fail-open, surfaced as "—")


@dataclass(frozen=True)
class RouteCost:
    entry_usd: float | None
    exit_usd: float | None
    cycle_usd: float | None
    min_capital_usd: float | None
    stale: bool
    legs: tuple[CostLeg, ...]


def _sum(legs) -> float | None:
    vals = [l.usd for l in legs]
    return None if any(v is None for v in vals) else sum(vals)


class _Builder:
    def __init__(self, units, gas_table, fees, mins, class_usd):
        self.units, self.gas, self.fees = units, gas_table, fees
        self.mins, self.class_usd = mins, class_usd
        self.legs: list[CostLeg] = []
        self.stale = False
        self.min_caps: list[float | None] = []

    def gas_leg(self, kind, chain, ops, detail):
        g = self.gas.get(chain) or {}
        upg = g.get("usd_per_gas")
        if upg is not None:
            usd = sum(self.units[o] for o in ops) * upg
            self.stale = self.stale or bool(g.get("stale"))
        elif g.get("flat_usd") is not None:
            usd = g["flat_usd"] * len(ops)      # flat per-tx fallback (non-EVM / RPC down)
            self.stale = True
        else:
            usd = None
            self.stale = True
        self.legs.append(CostLeg(kind, chain, detail, usd))

    def bridge_leg(self, cls, dest, frac, detail):
        fee = (self.fees.get(cls) or {}).get(dest)
        px = self.class_usd.get(cls)
        usd = fee * px if (fee is not None and px is not None) else None
        self.legs.append(CostLeg("bridge", dest, detail, usd))
        mn = (self.mins.get(cls) or {}).get(dest)
        self.min_caps.append(mn * px / frac if (mn is not None and px is not None) else None)


def _finish(b: _Builder, n_entry: int) -> RouteCost:
    entry = _sum(b.legs[:n_entry])
    exit_ = _sum(b.legs[n_entry:])
    cycle = entry + exit_ if (entry is not None and exit_ is not None) else None
    mc = (None if (not b.min_caps or any(m is None for m in b.min_caps))
          else max(b.min_caps))
    return RouteCost(entry, exit_, cycle, mc, b.stale, tuple(b.legs))


def multihop_route_cost(nodes, borrows, fractions, entry_class, *,
                        units, gas_table, fees, mins, class_usd, asset_class_fn) -> RouteCost:
    """nodes: ((chain, project, symbol), ...); borrows: ((symbol, apr), ...);
    fractions: capital share moved per transition (aligned with borrows)."""
    b = _Builder(units, gas_table, fees, mins, class_usd)
    c0, p0 = nodes[0][0], nodes[0][1]

    # ---- entry ----
    b.bridge_leg(entry_class, c0, 1.0, f"Binance→{c0} {entry_class} withdrawFee")
    b.gas_leg("supply", c0, ("approve", "supply"), f"approve+supply @ {p0}")
    for i, (bsym, _apr) in enumerate(borrows):
        src, sproj = nodes[i][0], nodes[i][1]
        dst, dproj = nodes[i + 1][0], nodes[i + 1][1]
        b.gas_leg("borrow", src, ("borrow",), f"borrow {bsym} @ {sproj}")
        if src != dst:
            bcls = asset_class_fn(bsym)
            if bcls is None:            # unmapped borrow symbol: price as entry class, flag it
                bcls, b.stale = entry_class, True
            b.gas_leg("transfer", src, ("transfer",), f"send {bsym} to Binance")
            b.bridge_leg(bcls, dst, fractions[i], f"Binance→{dst} {bcls} withdrawFee")
        b.gas_leg("supply", dst, ("approve", "supply"), f"approve+supply @ {dproj}")
    n_entry = len(b.legs)

    # ---- exit (mirror) ----
    for i in range(len(borrows) - 1, -1, -1):
        bsym = borrows[i][0]
        src, sproj = nodes[i][0], nodes[i][1]
        dst, dproj = nodes[i + 1][0], nodes[i + 1][1]
        b.gas_leg("withdraw", dst, ("withdraw",), f"withdraw @ {dproj}")
        if src != dst:
            bcls = asset_class_fn(bsym)
            if bcls is None:            # unmapped borrow symbol: price as entry class, flag it
                bcls, b.stale = entry_class, True
            b.gas_leg("transfer", dst, ("transfer",), f"send {bsym} to Binance")
            b.bridge_leg(bcls, src, fractions[i], f"Binance→{src} {bcls} withdrawFee")
        b.gas_leg("repay", src, ("approve", "repay"), f"approve+repay @ {sproj}")
    b.gas_leg("withdraw", c0, ("withdraw",), f"withdraw @ {p0}")
    b.gas_leg("transfer", c0, ("transfer",), f"send {entry_class} back to Binance")

    return _finish(b, n_entry)


def passive_route_cost(chain, project, entry_class, *,
                       units, gas_table, fees, mins, class_usd) -> RouteCost:
    """Single passive deposit: bridge in, approve+supply; exit: withdraw, send back."""
    b = _Builder(units, gas_table, fees, mins, class_usd)
    b.bridge_leg(entry_class, chain, 1.0, f"Binance→{chain} {entry_class} withdrawFee")
    b.gas_leg("supply", chain, ("approve", "supply"), f"approve+supply @ {project}")
    n_entry = len(b.legs)
    b.gas_leg("withdraw", chain, ("withdraw",), f"withdraw @ {project}")
    b.gas_leg("transfer", chain, ("transfer",), f"send {entry_class} back to Binance")
    return _finish(b, n_entry)
