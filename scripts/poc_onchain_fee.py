"""One-off: capture a real eth_call fee return for one univ3 and one algebra pool,
print the decoded percent, and dump the raw returns to a fixture. Verify the
algebra value against camelot's UI before trusting the config."""
import asyncio
import json
from pathlib import Path

from sources.onchain.client import OnchainClient
from sources.onchain.parse import decode_fee
from config.config import load_dex_fee_abi, load_gas_config

# Real pool addresses verified by the controller:
#   univ3:   Uniswap V3 USDC/WETH 0.05% tier on Ethereum
#   algebra: Camelot V3 USDC/WETH on Arbitrum (dynamic fee, ~0.01% per GeckoTerminal)
POOLS = [
    {
        "label": "univ3",
        "chain": "Ethereum",
        "address": "0x88e6A0c2dDD26FEEb64F039a2c41296FcB3f5640",
        "fam": "univ3",
    },
    {
        "label": "algebra-camelot",
        "chain": "Arbitrum",
        "address": "0xb1026b8e7276e7ac75410f1fcbbe21796e8f7526",
        "fam": "algebra",
    },
]


async def main():
    abi = load_dex_fee_abi()
    rpcs = load_gas_config()["rpcs"]
    fixture: dict[str, str] = {}

    async with OnchainClient() as c:
        for p in POOLS:
            fam = abi["families"][p["fam"]]
            urls = rpcs[p["chain"]]
            last_err = None
            ret = None
            for url in urls:
                try:
                    ret = await c._eth_call(url, p["address"], fam["selector"])
                    break
                except Exception as e:
                    last_err = e
                    print(f"  [{p['label']}] RPC {url} failed: {e}, trying next...")

            fee = decode_fee(fam, ret) if ret else None
            print(f"{p['label']:20s}  raw: {ret!r:80}  -> fee%: {fee}")
            if ret:
                fixture[p["fam"]] = ret

    out = Path("tests/fixtures/onchain_fee_returns.json")
    out.write_text(json.dumps(fixture, indent=2))
    print(f"\nFixture written to {out}")

    # Sanity assertions
    univ3_fee = decode_fee(abi["families"]["univ3"], fixture.get("univ3", ""))
    algebra_fee = decode_fee(abi["families"]["algebra"], fixture.get("algebra", ""))
    if univ3_fee != 0.05:
        raise SystemExit(
            f"ERROR: univ3 decoded to {univ3_fee!r}, expected exactly 0.05 — "
            "selector or denom wrong; STOP."
        )
    if algebra_fee is None or not (0 < algebra_fee <= 10):
        raise SystemExit(
            f"ERROR: algebra decoded to {algebra_fee!r}, expected 0 < f <= 10 — "
            "selector/fee_word/denom wrong; investigate config/dex_fee_abi.json."
        )
    print(f"\nAll assertions passed: univ3={univ3_fee}%  algebra={algebra_fee}%")


asyncio.run(main())
