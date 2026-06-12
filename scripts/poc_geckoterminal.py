"""PoC: GeckoTerminal as 2nd DEX source — adaptive pagination + dedup viability.

Mechanics under test (per network):
  - paginate /networks/{net}/pools (sorted by 24h volume desc), throttled
  - EARLY-STOP when a whole page has h24 volume < $10k (or hard cap pages)
  - row filter: reserve_in_usd >= $10k (anti-wash; volume is fakeable, liquidity isn't)
  - dedup: drop pools whose GT dex id maps to a DefiLlama-covered project

Run: .venv\\Scripts\\python scripts\\poc_geckoterminal.py
"""
import json
import time
import urllib.request
from collections import Counter

NETWORKS = ["solana", "tron", "near", "sui", "base"]
PAGE_CAP = 8          # PoC cap (design: 25)
VOL_STOP = 10_000      # early-stop: whole page below this h24 volume
LIQ_FLOOR = 10_000     # row filter: reserve_in_usd
THROTTLE_S = 2.5

# GT dex-id -> covered DefiLlama project (the dedup map, PoC subset)
COVERED = {
    "orca", "raydium", "raydium-clmm", "raydium-cp", "uniswap-v2", "uniswap-v3",
    "uniswap-v4", "uniswap_v3", "pancakeswap-v3-solana", "pancakeswap-v3",
    "pancakeswap-v2", "pancakeswap_v3", "curve", "aerodrome", "aerodrome-slipstream",
    "fluid", "fluid-dex", "cetus", "sushiswap-v3", "camelot-v3", "quickswap",
    "sunpump",  # ? keep out — actually sunpump is launchpad; leave in COVERED? no
}
COVERED.discard("sunpump")


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "codee-poc/1.0",
                                               "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def main():
    grand_calls = 0
    for net in NETWORKS:
        kept, dropped_liq, dropped_dup = [], 0, 0
        pages_used = 0
        for page in range(1, PAGE_CAP + 1):
            d = None
            for attempt in (1, 2):
                try:
                    d = get(f"https://api.geckoterminal.com/api/v2/networks/{net}/pools?page={page}")
                    break
                except Exception as e:
                    if "429" in str(e) and attempt == 1:
                        print(f"  [{net}] 429 — backing off 65s")
                        time.sleep(65)
                    else:
                        print(f"  [{net}] page {page} FAIL {type(e).__name__}: {e} — stop network")
            if d is None:
                break
            grand_calls += 1
            pages_used = page
            pools = d.get("data") or []
            if not pools:
                break
            vols = []
            for p in pools:
                a = p["attributes"]
                vol = float(a.get("volume_usd", {}).get("h24") or 0)
                liq = float(a.get("reserve_in_usd") or 0)
                dex = p["relationships"]["dex"]["data"]["id"]
                vols.append(vol)
                if liq < LIQ_FLOOR:
                    dropped_liq += 1
                    continue
                if dex in COVERED:
                    dropped_dup += 1
                    continue
                kept.append((dex, a.get("name"), vol, liq))
            if max(vols) < VOL_STOP:      # whole page below the volume floor -> tail is dead
                break
            time.sleep(THROTTLE_S)
        by_dex = Counter(k[0] for k in kept)
        print(f"\n=== {net.upper()} — pages {pages_used}, kept {len(kept)}, "
              f"junk(liq<10k) {dropped_liq}, dupes(covered) {dropped_dup}")
        for dex, n in by_dex.most_common(8):
            ex = next(k for k in kept if k[0] == dex)
            print(f"    {dex:<28} {n:>3} pools   eg {ex[1]:<24} vol ${ex[2]:>12,.0f}  liq ${ex[3]:>11,.0f}")
    print(f"\nTOTAL API calls: {grand_calls} (budget/tick ~1800; design cap would be ~{25*15})")


if __name__ == "__main__":
    main()
