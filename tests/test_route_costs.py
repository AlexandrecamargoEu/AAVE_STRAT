import pytest
from services.routes.costs import multihop_route_cost, passive_route_cost, RouteCost

# Hand-computable tables. usd_per_gas chosen so every tx is a round number:
# 1e-7 $/gas -> approve $0.0055, supply $0.016, borrow $0.03, repay $0.03,
#               withdraw $0.016, transfer $0.0065
UNITS = {"approve": 55_000, "supply": 160_000, "borrow": 300_000,
         "repay": 300_000, "withdraw": 160_000, "transfer": 65_000}
GAS = {"ChainA": {"usd_per_gas": 1e-7, "flat_usd": 0.01, "stale": False},
       "ChainB": {"usd_per_gas": 1e-7, "flat_usd": 0.01, "stale": False}}
FEES = {"USDC": {"ChainA": 0.5}, "ETH": {"ChainA": 0.0001, "ChainB": 0.0001}}
MINS = {"USDC": {"ChainA": 5.0}, "ETH": {"ChainA": 0.001, "ChainB": 0.001}}
CLASS_USD = {"USDC": 1.0, "USDT": 1.0, "ETH": 2000.0, "BTC": 65000.0}
ACLS = {"USDC": "USDC", "WETH": "ETH"}.get

NODES = (("ChainA", "aave-v3", "USDC"), ("ChainB", "lendle", "WETH"))
BORROWS = (("WETH", 2.0),)
FRACS = (0.75,)


def _rc(**over):
    kw = dict(nodes=NODES, borrows=BORROWS, fractions=FRACS, entry_class="USDC",
              units=UNITS, gas_table=GAS, fees=FEES, mins=MINS,
              class_usd=CLASS_USD, asset_class_fn=ACLS)
    kw.update(over)
    return multihop_route_cost(**kw)


def test_two_hop_cross_chain_hand_computed():
    rc = _rc()
    # ENTRY: fee USDC->A 0.5 | approve+supply A 0.0215 | borrow A 0.03
    #        transfer A 0.0065 | fee ETH->B 0.0001*2000=0.2 | approve+supply B 0.0215
    assert rc.entry_usd == pytest.approx(0.5 + 0.0215 + 0.03 + 0.0065 + 0.2 + 0.0215)
    # EXIT: withdraw B 0.016 | transfer B 0.0065 | fee ETH->A 0.2 |
    #       approve+repay A 0.0355 | withdraw A 0.016 | transfer A 0.0065
    assert rc.exit_usd == pytest.approx(0.016 + 0.0065 + 0.2 + 0.0355 + 0.016 + 0.0065)
    assert rc.cycle_usd == pytest.approx(rc.entry_usd + rc.exit_usd)
    # min capital: entry USDC->A 5/1.0=5 ; ETH bridges 0.001*2000/0.75 = 2.667 (x2)
    assert rc.min_capital_usd == pytest.approx(5.0)
    assert rc.stale is False
    kinds = [l.kind for l in rc.legs]
    assert kinds == ["bridge", "supply", "borrow", "transfer", "bridge", "supply",
                     "withdraw", "transfer", "bridge", "repay", "withdraw", "transfer"]


def test_same_chain_edge_is_gas_only():
    nodes = (("ChainA", "aave-v3", "USDC"), ("ChainA", "morpho", "WETH"))
    rc = _rc(nodes=nodes)
    # entry: fee USDC->A 0.5 + approve+supply 0.0215 + borrow 0.03 + approve+supply 0.0215
    assert rc.entry_usd == pytest.approx(0.5 + 0.0215 + 0.03 + 0.0215)
    # no ETH bridge legs at all; min capital = entry bridge only
    assert rc.min_capital_usd == pytest.approx(5.0)
    assert all(l.kind != "transfer" or l.detail.endswith("back to Binance")
               for l in rc.legs if l.kind == "transfer")
    assert sum(1 for l in rc.legs if l.kind == "bridge") == 1


def test_single_hop_passive_shape():
    rc = passive_route_cost("ChainA", "aave-v3", "USDC", units=UNITS, gas_table=GAS,
                            fees=FEES, mins=MINS, class_usd=CLASS_USD)
    assert rc.entry_usd == pytest.approx(0.5 + 0.0215)          # fee + approve+supply
    assert rc.exit_usd == pytest.approx(0.016 + 0.0065)          # withdraw + transfer back
    assert rc.min_capital_usd == pytest.approx(5.0)


def test_missing_fee_yields_none_totals_but_legs_remain():
    rc = _rc(fees={"USDC": {"ChainA": 0.5}},                     # no ETH fee anywhere
             mins={"USDC": {"ChainA": 5.0}})                     # no ETH min either
    assert rc.entry_usd is None and rc.cycle_usd is None
    assert rc.min_capital_usd is None                            # an unknown min -> honest None
    assert len(rc.legs) == 12                                    # breakdown still emitted


def test_missing_fee_with_known_mins_still_yields_min_capital():
    rc = _rc(fees={"USDC": {"ChainA": 0.5}})                     # fee gone, MINS complete
    assert rc.cycle_usd is None
    assert rc.min_capital_usd == pytest.approx(5.0)              # mins are independent of fees


def test_missing_gas_falls_back_to_flat_and_flags_stale():
    gas = {"ChainA": {"usd_per_gas": 1e-7, "flat_usd": 0.01, "stale": False},
           "ChainB": {"usd_per_gas": None, "flat_usd": 0.02, "stale": True}}
    rc = _rc(gas_table=gas)
    assert rc.stale is True
    # ChainB approve+supply = 2 ops * flat 0.02 = 0.04
    supply_b = [l for l in rc.legs if l.kind == "supply" and l.chain == "ChainB"][0]
    assert supply_b.usd == pytest.approx(0.04)


def test_stale_gas_entry_flags_route():
    gas = {k: dict(v, stale=True) for k, v in GAS.items()}
    assert _rc(gas_table=gas).stale is True
