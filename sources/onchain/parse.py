"""Pure decode of eth_call returns for pool fee getters. NO I/O.

Only the trivial no-arg getters (fee(), globalState()) are handled — the call
data is just the 4-byte selector, the return is 32-byte ABI words. fee() returns
one uint; globalState() returns a tuple whose `fee_word`-th word holds the fee.
Raw fee -> percent via the per-family `denom`. Anything malformed -> None."""


def fee_calldata(fam: dict) -> str:
    """The eth_call `data` for this family's getter (selector only, no args)."""
    return fam["selector"]


def _word(return_hex: str, index: int) -> int | None:
    h = (return_hex or "").removeprefix("0x")
    start, end = index * 64, index * 64 + 64
    if len(h) < end:
        return None
    try:
        return int(h[start:end], 16)
    except ValueError:
        return None


def decode_fee(fam: dict, return_hex: str | None) -> float | None:
    """Percent fee from an eth_call return, or None if empty/malformed."""
    # fee_word is only meaningful for tuple returns (e.g. globalState()); for
    # plain uint returns the fee is always the first (and only) word.
    idx = fam.get("fee_word", 0) if fam.get("ret") == "tuple" else 0
    raw = _word(return_hex, idx)
    if raw is None:
        return None
    d = fam.get("denom")
    if not d:
        return None
    return raw / d
