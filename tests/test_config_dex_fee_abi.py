from config.config import load_dex_fee_abi


def test_dex_fee_abi_shape():
    cfg = load_dex_fee_abi()
    assert set(cfg) >= {"families", "family_by_project", "dynamic_families"}
    # univ3 fee() getter is the canonical, well-known selector
    assert cfg["families"]["univ3"]["selector"] == "0xddca3f43"
    assert cfg["families"]["univ3"]["denom"] == 10000
    # camelot is Algebra and Algebra is a dynamic-fee family
    assert cfg["family_by_project"]["camelot-v3"] == "algebra"
    assert "algebra" in cfg["dynamic_families"]
    # every project maps to a defined family
    for fam in cfg["family_by_project"].values():
        assert fam in cfg["families"]
