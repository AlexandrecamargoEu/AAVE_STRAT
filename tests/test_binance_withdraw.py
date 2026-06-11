from sources.binance.withdraw import build_withdrawable_chains, build_deposit_chains

NETMAP = {"ETH": "Ethereum", "ARBITRUM": "Arbitrum", "BSC": "BSC"}
CLASSES = ["USDC", "USDT", "ETH", "BTC"]

def _coin(coin, nets):
    return {"coin": coin, "networkList": [{"network": n, "withdrawEnable": en} for n, en in nets]}

def test_build_maps_withdrawable_networks_to_chains():
    raw = [
        _coin("USDC", [("ETH", True), ("ARBITRUM", True), ("BSC", False)]),
        _coin("ETH",  [("ETH", True), ("ARBITRUM", True)]),
        _coin("DOGE", [("BSC", True)]),          # not a class -> ignored
    ]
    out = build_withdrawable_chains(raw, NETMAP, CLASSES)
    assert out["USDC"] == {"Ethereum", "Arbitrum"}   # BSC excluded (withdrawEnable False)
    assert out["ETH"] == {"Ethereum", "Arbitrum"}
    assert out["USDT"] == set() and out["BTC"] == set()

def test_build_ignores_unmapped_network_codes():
    raw = [_coin("USDC", [("ETH", True), ("FANTOM", True)])]   # FANTOM not in NETMAP
    out = build_withdrawable_chains(raw, NETMAP, CLASSES)
    assert out["USDC"] == {"Ethereum"}

def test_build_empty_on_empty_input():
    assert build_withdrawable_chains([], NETMAP, CLASSES) == {"USDC": set(), "USDT": set(), "ETH": set(), "BTC": set()}


def test_build_deposit_chains_keys_on_deposit_enable():
    raw = [{"coin": "ETH", "networkList": [
        {"network": "ETH", "withdrawEnable": False, "depositEnable": True},
        {"network": "ARBITRUM", "withdrawEnable": True, "depositEnable": False},
    ]}]
    out = build_deposit_chains(raw, NETMAP, CLASSES)
    assert out["ETH"] == {"Ethereum"}          # deposit-enabled only


from sources.binance.withdraw import build_withdraw_fees, build_withdraw_mins

def _coin_fees(coin, nets):
    """nets: [(network, withdrawEnable, withdrawFee, withdrawMin)]"""
    return {"coin": coin, "networkList": [
        {"network": n, "withdrawEnable": en, "withdrawFee": str(f), "withdrawMin": str(m)}
        for n, en, f, m in nets]}

def test_build_fees_maps_enabled_networks_in_coin_units():
    raw = [
        _coin_fees("USDT", [("ETH", True, 0.4, 5), ("ARBITRUM", True, 0.1, 5), ("BSC", False, 0.01, 5)]),
        _coin_fees("ETH",  [("ARBITRUM", True, 0.00002, 0.0003)]),
        _coin_fees("DOGE", [("BSC", True, 1, 10)]),            # not a class -> ignored
    ]
    fees = build_withdraw_fees(raw, NETMAP, CLASSES)
    assert fees["USDT"] == {"Ethereum": 0.4, "Arbitrum": 0.1}   # BSC dropped (withdraw disabled)
    assert fees["ETH"] == {"Arbitrum": 0.00002}
    assert fees["USDC"] == {} and fees["BTC"] == {}

def test_build_mins_same_shape():
    raw = [_coin_fees("USDT", [("ETH", True, 0.4, 5), ("FANTOM", True, 1, 1)])]  # FANTOM unmapped
    mins = build_withdraw_mins(raw, NETMAP, CLASSES)
    assert mins["USDT"] == {"Ethereum": 5.0}

def test_fees_tolerate_missing_fields():
    raw = [{"coin": "USDT", "networkList": [{"network": "ETH", "withdrawEnable": True}]}]
    assert build_withdraw_fees(raw, NETMAP, CLASSES)["USDT"] == {}   # no fee field -> skipped
    assert build_withdraw_mins(raw, NETMAP, CLASSES)["USDT"] == {}


from sources.binance.withdraw import build_coin_set

def test_build_coin_set_collects_all_symbols():
    raw = [{"coin": "BTC"}, {"coin": "PEPE"}, {"coin": None}, {}]
    assert build_coin_set(raw) == ["BTC", "PEPE"]   # sorted, falsy skipped
