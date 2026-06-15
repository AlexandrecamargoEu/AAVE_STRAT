"""Pure parsing of GeckoTerminal pool payloads. NO I/O.

GT names look like "WETH / USDC 0.05%" — the trailing token of the last leg may
be a fee tier; it feeds parse_fee_pct and is stripped from the pair symbol.
IMPORTANT: the GT name is NOT poolMeta — type classification must receive
pool_meta=None for GT rows (a token literally named "CLOUD" would otherwise
trip the "CL" prefix marker)."""
from services.dex.classify import parse_fee_pct


def sum_recent_volume(ohlcv_list, days: int = 7):
    """Sum the volume column of the `days` most recent OHLCV candles -> a real
    per-pool window the GT pools API doesn't expose (it stops at 24h). Candle is
    [ts, open, high, low, close, volume], newest first. Non-numeric volumes are
    skipped; empty/None -> None (never a misleading 0)."""
    if not ohlcv_list:
        return None
    total = None
    for candle in ohlcv_list[:days]:
        try:
            v = float(candle[5])
        except (TypeError, ValueError, IndexError):
            continue
        total = v if total is None else total + v
    return total


def parse_gt_pool(raw: dict, gt_network: str, chain: str) -> dict | None:
    try:
        a = raw["attributes"]
        dex = raw["relationships"]["dex"]["data"]["id"]
        address = a["address"]
    except (KeyError, TypeError):
        return None
    name = a.get("name") or ""
    legs = [s.strip() for s in name.split(" / ")]
    if len(legs) < 2:
        return None
    fee = parse_fee_pct(name)
    last = legs[-1].split()
    if len(last) > 1 and last[-1].endswith("%"):
        legs[-1] = " ".join(last[:-1])           # strip the fee token from the pair
    symbol = "-".join(l.replace(" ", "") for l in legs)

    def _f(x):
        try:
            return float(x)
        except (TypeError, ValueError):
            return None

    vol = _f((a.get("volume_usd") or {}).get("h24"))
    return {
        "pool_id": f"gt:{gt_network}:{address}",
        "chain": chain, "project": dex, "symbol": symbol, "fee_pct": fee,
        "tvl_usd": _f(a.get("reserve_in_usd")) or 0.0,
        "volume_1d": vol, "volume_7d": None, "apy_base": None,
    }
