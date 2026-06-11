"""Pure parsing of Binance capital/config into a {class: {chain}} withdrawable map.
No I/O — the signed fetch lives in client.py; this is testable offline."""


def build_coin_set(coin_list: list[dict]) -> list[str]:
    """Sorted list of EVERY Binance coin symbol (~871) — feeds the DEX pair
    CEX-pairability flag (full/partial/none)."""
    return sorted({c["coin"] for c in coin_list if c.get("coin")})


def build_withdrawable_chains(coin_list: list[dict], network_map: dict, classes: list[str]) -> dict[str, set]:
    """coin_list: raw /sapi/v1/capital/config/getall entries.
    network_map: Binance network code -> DefiLlama chain name.
    classes: the starting-capital classes (Binance base-coin symbols USDC/USDT/ETH/BTC).
    Returns {class: set(withdrawable DefiLlama chains)}; unmapped codes & withdraw-disabled
    networks are skipped; coins not in `classes` are ignored."""
    out: dict[str, set] = {c: set() for c in classes}
    wanted = set(classes)
    for c in coin_list:
        coin = c.get("coin")
        if coin not in wanted:
            continue
        for net in (c.get("networkList") or []):
            if not net.get("withdrawEnable"):
                continue
            chain = network_map.get(net.get("network"))
            if chain:
                out[coin].add(chain)
    return out


def build_deposit_chains(coin_list: list[dict], network_map: dict, classes: list[str]) -> dict[str, set]:
    """{class: set(chains where Binance ACCEPTS DEPOSITS of that coin)}. Mirrors
    build_withdrawable_chains but keys on depositEnable (needed for the multi-hop
    bridge gate: deposit on the source chain, withdraw on the destination)."""
    out: dict[str, set] = {c: set() for c in classes}
    wanted = set(classes)
    for c in coin_list:
        coin = c.get("coin")
        if coin not in wanted:
            continue
        for net in (c.get("networkList") or []):
            if not net.get("depositEnable"):
                continue
            chain = network_map.get(net.get("network"))
            if chain:
                out[coin].add(chain)
    return out


def _build_withdraw_field(coin_list: list[dict], network_map: dict, classes: list[str],
                          field: str) -> dict[str, dict[str, float]]:
    """{class: {DefiLlama chain: float(field)}} for withdraw-ENABLED networks only.
    Values stay in COIN units (USD conversion happens at read time via class price).
    Missing/unparseable field -> network skipped (fail-open, never guess a cost)."""
    out: dict[str, dict[str, float]] = {c: {} for c in classes}
    wanted = set(classes)
    for c in coin_list:
        coin = c.get("coin")
        if coin not in wanted:
            continue
        for net in (c.get("networkList") or []):
            if not net.get("withdrawEnable"):
                continue
            chain = network_map.get(net.get("network"))
            if not chain or net.get(field) is None:
                continue
            try:
                out[coin][chain] = float(net[field])
            except (TypeError, ValueError):
                continue
    return out


def build_withdraw_fees(coin_list: list[dict], network_map: dict, classes: list[str]) -> dict[str, dict[str, float]]:
    """Binance withdrawFee per (class, chain), in coin units — the dominant route cost."""
    return _build_withdraw_field(coin_list, network_map, classes, "withdrawFee")


def build_withdraw_mins(coin_list: list[dict], network_map: dict, classes: list[str]) -> dict[str, dict[str, float]]:
    """Binance withdrawMin per (class, chain), in coin units — floors min executable capital."""
    return _build_withdraw_field(coin_list, network_map, classes, "withdrawMin")
