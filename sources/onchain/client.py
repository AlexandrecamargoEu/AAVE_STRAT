"""Per-pool fee via public JSON-RPC eth_call. HTTP-only, read-only (no signing).

One eth_call per pool, bounded concurrency, fail-open: a reverted/empty call or a
chain with no configured RPC is omitted from the result (caller keeps the prior
value). Mirrors sources/gas/client.py."""
import asyncio
import logging

import aiohttp

from sources.onchain.parse import fee_calldata, decode_fee

DEFAULT_TIMEOUT = aiohttp.ClientTimeout(total=20)
MAX_CONCURRENCY = 20

log = logging.getLogger("codee.onchain")


class OnchainClient:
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

    async def _eth_call(self, url: str, to: str, data: str) -> str:
        assert self._session is not None, "use as async context manager"
        body = {"jsonrpc": "2.0", "id": 1, "method": "eth_call",
                "params": [{"to": to, "data": data}, "latest"]}
        async with self._session.post(url, json=body) as resp:
            resp.raise_for_status()
            out = await resp.json(content_type=None)
        if "error" in out:
            raise RuntimeError(out["error"])
        return out["result"]

    async def _one(self, sem, urls, call):
        async with sem:
            data = fee_calldata(call["fam"])
            for url in urls:
                try:
                    ret = await self._eth_call(url, call["address"], data)
                    fee = decode_fee(call["fam"], ret)
                    if fee is not None:
                        return call["pool_id"], fee
                    return None
                except Exception as e:
                    log.warning("[onchain] %s via %s failed (%s)",
                                call["pool_id"], url, e)
            return None

    async def fetch_fees(self, rpcs: dict[str, list[str]],
                         calls: list[dict]) -> dict[str, float]:
        sem = asyncio.Semaphore(MAX_CONCURRENCY)
        tasks = [self._one(sem, rpcs[c["chain"]], c)
                 for c in calls if c["chain"] in rpcs]
        results = await asyncio.gather(*tasks)
        return {pid: fee for r in results if r for (pid, fee) in [r]}
