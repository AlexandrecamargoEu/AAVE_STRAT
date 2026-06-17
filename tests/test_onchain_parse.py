from sources.onchain.parse import fee_calldata, decode_fee

UNIV3 = {"selector": "0xddca3f43", "ret": "uint", "denom": 10000}
ALGEBRA = {"selector": "0xe76c01e4", "ret": "tuple", "fee_word": 2, "denom": 10000}


def _word(n):  # a 32-byte ABI word as 64 hex chars
    return f"{n:064x}"


def test_calldata_is_selector():
    assert fee_calldata(UNIV3) == "0xddca3f43"


def test_decode_uint_fee_tier():
    # uniswap-v3 0.05% tier -> raw 500 -> 500/10000 = 0.05
    assert decode_fee(UNIV3, "0x" + _word(500)) == 0.05
    # 0.3% tier -> raw 3000
    assert decode_fee(UNIV3, "0x" + _word(3000)) == 0.3


def test_decode_tuple_picks_fee_word():
    # globalState() returns 7 words; fee is word index 2. Set word2 = 100 -> 0.01%
    words = [_word(99), _word(1), _word(100)] + [_word(0)] * 4
    assert decode_fee(ALGEBRA, "0x" + "".join(words)) == 0.01


def test_decode_empty_or_revert_is_none():
    assert decode_fee(UNIV3, "0x") is None
    assert decode_fee(UNIV3, "") is None
    assert decode_fee(UNIV3, None) is None
    # too short for the requested word -> None, never a crash
    assert decode_fee(ALGEBRA, "0x" + _word(1)) is None
