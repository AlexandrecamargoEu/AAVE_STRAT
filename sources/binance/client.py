"""Binance signed client for /sapi/v1/capital/config/getall (withdraw networks per coin).
Credentials come from BI_API_KEY / BI_API_SECRET in the environment — the SAME vars
Volume_tracker uses. Codee does not import VT code; it only reads the shared env. With no
creds, fetch_capital_config() returns [] so the gate degrades gracefully."""
import hashlib
import hmac
import logging
import os
import time
from urllib.parse import urlencode

import aiohttp

log = logging.getLogger("codee.binance")

BASE_URL = "https://api.binance.com"
CONFIG_PATH = "/sapi/v1/capital/config/getall"
PUBLIC_URL = "https://www.binance.com/bapi/capital/v1/public/capital/getNetworkCoinAll"
SPOT_EXCHANGE_INFO_URL = "https://api.binance.com/api/v3/exchangeInfo"
FUTURES_EXCHANGE_INFO_URL = "https://fapi.binance.com/fapi/v1/exchangeInfo"
DEFAULT_TIMEOUT = aiohttp.ClientTimeout(total=20)


class BinanceClient:
    def __init__(self, api_key: str | None = None, api_secret: str | None = None,
                 session: aiohttp.ClientSession | None = None,
                 public_fallback: bool | None = None):
        self.api_key = os.getenv("BI_API_KEY", "") if api_key is None else api_key
        self.api_secret = os.getenv("BI_API_SECRET", "") if api_secret is None else api_secret
        self.public_fallback = (os.getenv("CODEE_BINANCE_PUBLIC_FALLBACK", "") == "1"
                                if public_fallback is None else public_fallback)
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

    def _sign(self, params: dict) -> str:
        qs = urlencode(params)
        sig = hmac.new(self.api_secret.encode(), qs.encode(), hashlib.sha256).hexdigest()
        return f"{qs}&signature={sig}"

    async def fetch_capital_config(self) -> list[dict]:
        """Raw coin list from capital/config/getall; [] if no creds or on error shape."""
        if not self.api_key or not self.api_secret:
            if self.public_fallback:
                # only consulted when creds are absent; the signed path always takes priority
                return await self._fetch_public()
            return []
        assert self._session is not None, "use as async context manager"
        query = self._sign({"timestamp": int(time.time() * 1000), "recvWindow": 5000})
        url = f"{BASE_URL}{CONFIG_PATH}?{query}"
        async with self._session.get(url, headers={"X-MBX-APIKEY": self.api_key}) as resp:
            resp.raise_for_status()
            data = await resp.json()
            return data if isinstance(data, list) else []

    async def _get_json(self, url: str):
        assert self._session is not None, "use as async context manager"
        async with self._session.get(url) as resp:
            resp.raise_for_status()
            return await resp.json(content_type=None)

    async def fetch_spot_assets(self) -> list[str]:
        """Assets tradable on Binance SPOT (public exchangeInfo, no key): sorted
        union of base+quote assets across symbols in TRADING status. [] on any
        failure — the caller keeps last-known-good."""
        try:
            data = await self._get_json(SPOT_EXCHANGE_INFO_URL)
            out = set()
            for s in data.get("symbols") or []:
                if s.get("status") == "TRADING":
                    out.update(a for a in (s.get("baseAsset"), s.get("quoteAsset")) if a)
            return sorted(out)
        except Exception as e:
            log.warning("[BinanceClient] spot exchangeInfo failed (%s: %s) — returning []",
                        type(e).__name__, e)
            return []

    async def fetch_futures_assets(self) -> list[str]:
        """Underlyings with a TRADING PERPETUAL on Binance USD-M futures (public, no
        key). 1000-multiplier tickers also yield the plain asset (1000PEPE -> PEPE)
        so DEX pool legs match. [] on any failure."""
        try:
            data = await self._get_json(FUTURES_EXCHANGE_INFO_URL)
            out = set()
            for s in data.get("symbols") or []:
                base = s.get("baseAsset")
                if base and s.get("status") == "TRADING" and s.get("contractType") == "PERPETUAL":
                    out.add(base)
                    if base.startswith("1000"):
                        out.add(base[4:])
            return sorted(out)
        except Exception as e:
            log.warning("[BinanceClient] futures exchangeInfo failed (%s: %s) — returning []",
                        type(e).__name__, e)
            return []

    async def _fetch_public(self) -> list[dict]:
        """UNOFFICIAL public mirror of capital/config (no key). Keyless-dev fallback
        only — env CODEE_BINANCE_PUBLIC_FALLBACK=1 or public_fallback=True opts in."""
        assert self._session is not None, "use as async context manager"
        try:
            async with self._session.get(PUBLIC_URL,
                                         headers={"User-Agent": "Mozilla/5.0"}) as resp:
                resp.raise_for_status()
                data = await resp.json(content_type=None)
            out = data.get("data")
            return out if isinstance(out, list) else []
        except Exception as e:
            log.warning("[BinanceClient] public fallback failed (%s: %s) — returning []",
                        type(e).__name__, e)
            return []
