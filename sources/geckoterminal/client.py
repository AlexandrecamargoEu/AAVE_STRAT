"""GeckoTerminal HTTP client (public, keyless). HTTP-only per the sources rule.

Rate limit is stricter than the documented 30/min (PoC 12-jun: 429s at 24/min)
— the CALLER throttles between calls and backs off on RateLimited; this client
only distinguishes 429 from other failures."""
import aiohttp

BASE_URL = "https://api.geckoterminal.com/api/v2"
CG_ONCHAIN_URL = "https://api.coingecko.com/api/v3/onchain"   # same data, keyed, separate limit
DEFAULT_TIMEOUT = aiohttp.ClientTimeout(total=30)


class RateLimited(Exception):
    pass


class GeckoTerminalClient:
    def __init__(self, session: aiohttp.ClientSession | None = None, api_key: str | None = None):
        # api_key (CoinGecko Demo) routes OHLCV through api.coingecko.com — its rate
        # limit is SEPARATE from the anonymous GeckoTerminal crawl, so seeding no
        # longer contends with the crawl. The high-volume crawl stays anonymous to
        # avoid the Demo plan's monthly cap.
        self.api_key = api_key or ""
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

    async def fetch_network_pools(self, network: str, page: int) -> list[dict]:
        """One page (20 pools, sorted by 24h volume desc). Raises RateLimited on
        429, aiohttp errors otherwise — the ingest step decides what to do."""
        assert self._session is not None, "use as async context manager"
        url = f"{BASE_URL}/networks/{network}/pools"
        async with self._session.get(url, params={"page": page},
                                     headers={"Accept": "application/json"}) as resp:
            if resp.status == 429:
                raise RateLimited(network)
            resp.raise_for_status()
            data = await resp.json(content_type=None)
            return data.get("data") or []

    def _ohlcv_request(self, network: str, pool_address: str) -> tuple[str, dict]:
        """(url, headers) for the daily OHLCV call — keyed CoinGecko when an api_key
        is set (separate rate limit), else anonymous GeckoTerminal."""
        headers = {"Accept": "application/json"}
        if self.api_key:
            headers["x-cg-demo-api-key"] = self.api_key
            return (f"{CG_ONCHAIN_URL}/networks/{network}/pools/{pool_address}/ohlcv/day", headers)
        return (f"{BASE_URL}/networks/{network}/pools/{pool_address}/ohlcv/day", headers)

    async def fetch_pool_ohlcv_day(self, network: str, pool_address: str,
                                   limit: int = 7) -> list[list]:
        """Daily OHLCV candles for one pool (newest first). The pools API stops at a
        24h volume window; summing these daily volumes is the only per-pool 7d GT
        exposes. Returns the ohlcv_list ([ts,o,h,l,c,volume]); RateLimited on 429."""
        assert self._session is not None, "use as async context manager"
        url, headers = self._ohlcv_request(network, pool_address)
        async with self._session.get(url, params={"aggregate": 1, "limit": limit},
                                     headers=headers) as resp:
            if resp.status == 429:
                raise RateLimited(network)
            resp.raise_for_status()
            data = await resp.json(content_type=None)
            return ((data.get("data") or {}).get("attributes") or {}).get("ohlcv_list") or []
