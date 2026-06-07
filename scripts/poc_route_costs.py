"""PoC: validate the route-cost data sources live.

1. eth_gasPrice via public RPCs for every chain in chains.json (EVM ones)
2. Native token prices via DefiLlama coins API
3. EMPIRICAL gas cost: sample recent Aave V3 Supply/Borrow txs on Base /
   Arbitrum / BSC / Ethereum, fetch receipts, compute real USD cost per tx
   (including OP-stack l1Fee where present).

Run: .venv\\Scripts\\python scripts\\poc_route_costs.py
"""
import json
import urllib.request

RPCS = {
    "Ethereum":  "https://ethereum-rpc.publicnode.com",
    "Base":      "https://mainnet.base.org",
    "Arbitrum":  "https://arb1.arbitrum.io/rpc",
    "OP Mainnet":"https://mainnet.optimism.io",
    "BSC":       "https://bsc-rpc.publicnode.com",
    "Polygon":   "https://polygon-bor-rpc.publicnode.com",
    "Avalanche": "https://api.avax.network/ext/bc/C/rpc",
    "Mantle":    "https://rpc.mantle.xyz",
    "Linea":     "https://rpc.linea.build",
    "Scroll":    "https://rpc.scroll.io",
    "Sonic":     "https://rpc.soniclabs.com",
}

NATIVE_GECKO = {
    "Ethereum": "ethereum", "Base": "ethereum", "Arbitrum": "ethereum",
    "OP Mainnet": "ethereum", "Linea": "ethereum", "Scroll": "ethereum",
    "BSC": "binancecoin", "Polygon": "polygon-ecosystem-token", "Avalanche": "avalanche-2",
    "Mantle": "mantle", "Sonic": "sonic-3",
}

# Aave V3 Pool addresses
AAVE_POOL = {
    "Ethereum": "0x87870Bca3F3fD6335C3F4ce8392D69350B4fA4E2",
    "Base":     "0xA238Dd80C259a72e81d7e4664a9801593F98d1c5",
    "Arbitrum": "0x794a61358D6845594F94dc1DB02A252b5b4814aD",
    "BSC":      "0x6807dc923806fE8Fd134338EABCA509979a7e0cB",
}
TOPIC_SUPPLY = "0x2b627736bca15cd5381dcf80b0bf11fd197d01a037c52b927a881a10fb73ba61"
TOPIC_BORROW = "0xb3d084820fb1a9decffb176436bd02558d15fac9b0ddfed8c465bc7359d7dce0"


def rpc(url, method, params, timeout=15):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json",
                                                          "User-Agent": "codee-poc/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        out = json.loads(r.read())
    if "error" in out:
        raise RuntimeError(out["error"])
    return out["result"]


def get_prices():
    ids = sorted(set(NATIVE_GECKO.values()))
    coins = ",".join(f"coingecko:{i}" for i in ids)
    url = f"https://coins.llama.fi/prices/current/{coins}"
    req = urllib.request.Request(url, headers={"User-Agent": "codee-poc/1.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        data = json.loads(r.read())["coins"]
    return {i: data.get(f"coingecko:{i}", {}).get("price") for i in ids}


def main():
    print("=" * 70)
    print("1) NATIVE PRICES (coins.llama.fi)")
    prices = get_prices()
    for k, v in prices.items():
        print(f"   {k:<16} ${v}")

    print("=" * 70)
    print("2) GAS PRICE per chain (public RPC eth_gasPrice)")
    gas_gwei = {}
    for chain, url in RPCS.items():
        try:
            wei = int(rpc(url, "eth_gasPrice", []), 16)
            gas_gwei[chain] = wei / 1e9
            px = prices.get(NATIVE_GECKO.get(chain)) or 0
            # cost of a 250k-gas supply at this price
            cost = 250_000 * wei / 1e18 * px
            print(f"   {chain:<12} {wei/1e9:>12.4f} gwei   -> 250k-gas tx = ${cost:.4f}")
        except Exception as e:
            print(f"   {chain:<12} FAIL: {type(e).__name__} {e}")

    print("=" * 70)
    print("3) EMPIRICAL: real Aave V3 txs (gasUsed x effectiveGasPrice + l1Fee)")
    for chain, pool in AAVE_POOL.items():
        url = RPCS[chain]
        px = prices.get(NATIVE_GECKO[chain]) or 0
        try:
            head = int(rpc(url, "eth_blockNumber", []), 16)
            span = {"Ethereum": 2_000, "Base": 2_000, "BSC": 900}.get(chain, 30_000)
            for label, topic in (("Supply", TOPIC_SUPPLY), ("Borrow", TOPIC_BORROW)):
                try:
                    logs = rpc(url, "eth_getLogs", [{
                        "address": pool, "fromBlock": hex(head - span), "toBlock": hex(head),
                        "topics": [topic]}])
                except Exception as e:
                    print(f"   {chain:<10} {label}: getLogs FAIL {e}")
                    continue
                txs = list(dict.fromkeys(l["transactionHash"] for l in logs))[-4:]
                if not txs:
                    print(f"   {chain:<10} {label}: no events in last {span} blocks")
                    continue
                for tx in txs:
                    rec = rpc(url, "eth_getTransactionReceipt", [tx])
                    gu = int(rec["gasUsed"], 16)
                    egp = int(rec.get("effectiveGasPrice", "0x0"), 16)
                    l1 = int(rec.get("l1Fee", "0x0") or "0x0", 16)
                    l2usd = gu * egp / 1e18 * px
                    l1usd = l1 / 1e18 * px
                    print(f"   {chain:<10} {label}: gasUsed={gu:>9,}  L2=${l2usd:.4f}  "
                          f"L1fee=${l1usd:.4f}  TOTAL=${l2usd + l1usd:.4f}  {tx[:14]}..")
        except Exception as e:
            print(f"   {chain:<10} FAIL: {type(e).__name__} {e}")


if __name__ == "__main__":
    main()
