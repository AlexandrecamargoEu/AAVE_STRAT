"""Per-chain gas price via public JSON-RPC + coin prices via DefiLlama.

HTTP-only (no signing, no wallet) per the sources-layer rule. Ethereum is the
only volatile-fee chain that matters (PoC 06-jun: p95 = 2.5x median intraday),
so it uses p75 of recent eth_feeHistory instead of spot eth_gasPrice; every
other chain's spot price is stable enough. Failures omit the chain — the
ingestor falls back to last-known-good (never guess a cost)."""
import asyncio
import logging

import aiohttp

DEFAULT_TIMEOUT = aiohttp.ClientTimeout(total=15)
PRICES_URL = "https://coins.llama.fi/prices/current/"
FEEHISTORY_BLOCKS = 256
TIP_WEI = int(0.1e9)          # flat 0.1 gwei priority tip on top of p75 base fee

log = logging.getLogger("codee.gas")


def p75_plus_tip(fee_history: dict, tip_wei: int = TIP_WEI) -> int:
    """Base fee one slot above the strict 75th percentile of an eth_feeHistory
    window, + a flat tip. Intentionally skews high — a conservative inclusion
    price (validated vs real receipts: effectiveGasPrice clustered p50-p95)."""
    fees = [int(x, 16) for x in (fee_history.get("baseFeePerGas") or [])]
    if not fees:
        raise ValueError("empty feeHistory")
    fees.sort()
    return fees[int(len(fees) * 0.75)] + tip_wei


class GasClient:
    def __init__(self, session: aiohttp.ClientSession | None = None):
        self._session = session
        self._owns_session = session is None

    async def __aenter__(self):
        if self._session is None:
            self._session = aiohttp.ClientSession(timeout=DEFAULT_TIMEOUT)
        return self

    async def __aexit__(self, exc_type, exc, tb):
        if self._owns_session and self._session is not None:
            await self._session.close()
            self._session = None

    async def _rpc(self, url: str, method: str, params: list):
        assert self._session is not None, "use as async context manager"
        body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        async with self._session.post(url, json=body) as resp:
            resp.raise_for_status()
            out = await resp.json(content_type=None)
        if "error" in out:
            raise RuntimeError(out["error"])
        return out["result"]

    async def _chain_price_wei(self, chain: str, urls: list[str]) -> int | None:
        for url in urls:
            try:
                if chain == "Ethereum":
                    fh = await self._rpc(url, "eth_feeHistory",
                                         [hex(FEEHISTORY_BLOCKS), "latest", []])
                    return p75_plus_tip(fh)
                return int(await self._rpc(url, "eth_gasPrice", []), 16)
            except Exception as e:
                log.warning("[gas] %s via %s failed (%s)", chain, url, e)
        log.warning("[gas] %s: all RPCs failed — chain omitted", chain)
        return None

    async def fetch_gas_prices(self, rpcs: dict[str, list[str]]) -> dict[str, int]:
        """{chain: gas price in WEI}. Chains whose every RPC failed are omitted."""
        results = await asyncio.gather(
            *(self._chain_price_wei(c, urls) for c, urls in rpcs.items()))
        return {c: w for c, w in zip(rpcs.keys(), results) if w is not None}

    async def fetch_coin_prices(self, coin_ids: list[str]) -> dict[str, float]:
        """{coingecko:<id>: usd} via DefiLlama. {} on failure (fail-open)."""
        if not coin_ids:
            return {}
        url = PRICES_URL + ",".join(sorted(set(coin_ids)))
        try:
            async with self._session.get(url) as resp:
                resp.raise_for_status()
                data = await resp.json(content_type=None)
            return {k: v["price"] for k, v in (data.get("coins") or {}).items()
                    if v.get("price") is not None}
        except Exception:
            log.exception("[gas] coin price fetch failed")
            return {}
