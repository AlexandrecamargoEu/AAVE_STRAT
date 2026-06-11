# Codee Deposit Capacity (@ −1pp APY) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Per passive pool, compute how much new deposit fits before the effective APY drops 1 percentage point (Paul's metric), surface it as a `Cap −1%` column + panel lines (with `Deposited`), and rename the ambiguous `Liquidity` header to `Avail.`.

**Architecture:** Spec `docs/superpowers/specs/2026-06-11-codee-deposit-capacity-design.md`. One new pure module `capacity.py` (analyzer/costs twin — no I/O): organic `s₀·y²` curve calibrated through the observed point + exact reward dilution `r₀·y`, solved as a quadratic in `y = S/(S+X)`; above-kink pools report the distance-to-kink upper bound. Two confidence tiers via new config `ir_models.json` (Aave-family clean / generic conservative kink 0.80 + `~`). Zero new ingestion — all inputs already in `pools_snapshot`. Additive API fields on `PassiveRoute`; frontend column + panel additions.

**Tech Stack:** Python 3.13, pytest (offline, `asyncio_mode=auto`), pydantic v2, vanilla JS in `web/index.html`.

**Where:** Primary in `F:/codefee/Volume_tracker` (paths `codee/...`, imports `codee.`), branch `codee-capacity` from `main`. Mirror backend+tests to `F:/codefee/AAVE_STRAT` (no `codee/` prefix), branch from `master`. Test cmd (Bash, VT root): `PYTHONIOENCODING=utf-8 .venv/Scripts/pytest codee/tests/ -q`.

**Hand-computed anchors used throughout (from the spec, live data 10-jun):**
- USDtb-shaped (below kink): S=135.6e6, B=99.68e6, s₀=2.16, e₀=5.56 (r₀=3.40), Δ=1 →
  `y* = (−3.4+√(11.56+4·2.16·4.56))/(2·2.16) = 0.865398` → X = 135.6e6×(1−y*)/y* ≈ **$21.09M**.
- GHO-shaped (above kink .90): S=1.721e6, B=1.567e6 (u₀=0.9105) → upper bound `B/0.9 − S ≈ **$20,111**`.

---

### Task 1: Config — `ir_models.json` + loader

**Files:**
- Create: `codee/config/ir_models.json`
- Modify: `codee/config/config.py` (loader next to `load_gas_config`)
- Test: `codee/tests/test_config.py`

- [ ] **Step 1: Write the failing test** — append to `codee/tests/test_config.py`:

```python
def test_load_ir_models_shape():
    from codee.config.config import load_ir_models
    cfg = load_ir_models()
    assert "aave-v3" in cfg["aave_family"]
    assert set(cfg["kink"]) == {"tier1_stable", "tier1_volatile", "tier2"}
    # tier2 kink must be the most conservative (lowest or equal)
    assert cfg["kink"]["tier2"] <= cfg["kink"]["tier1_volatile"] <= cfg["kink"]["tier1_stable"]
```

- [ ] **Step 2: Run to verify failure**

Run: `cd F:/codefee/Volume_tracker && PYTHONIOENCODING=utf-8 .venv/Scripts/pytest codee/tests/test_config.py -q`
Expected: FAIL — `ImportError: cannot import name 'load_ir_models'`

- [ ] **Step 3: Create `codee/config/ir_models.json`:**

```json
{
  "aave_family": ["aave-v3", "aave-v4", "spark", "kinza-finance", "lendle",
                  "zerolend", "seamless-protocol", "avalon-finance"],
  "kink": { "tier1_stable": 0.90, "tier1_volatile": 0.80, "tier2": 0.80 }
}
```

- [ ] **Step 4: Add loader to `codee/config/config.py`** — after `load_gas_config()`:

```python
@lru_cache(maxsize=1)
def load_ir_models() -> dict:
    return _load_json("ir_models.json")
```

(`lru_cache` is already imported; static config read per API request, same rationale as `load_gas_config`.)

- [ ] **Step 5: Run — pass**, then commit:

```bash
git add codee/config/ir_models.json codee/config/config.py codee/tests/test_config.py
git commit -m "cap-1: ir_models config — Aave-family list + kink assumptions per tier"
```

---

### Task 2: Pure capacity engine — `codee/services/routes/capacity.py`

**Files:**
- Create: `codee/services/routes/capacity.py`
- Test: `codee/tests/test_capacity.py` (new)

- [ ] **Step 1: Write the failing tests** — create `codee/tests/test_capacity.py`:

```python
import pytest
from codee.services.routes.capacity import deposit_capacity, CapacityResult

FAMILY = {"aave-v3", "spark"}
KINKS = {"tier1_stable": 0.90, "tier1_volatile": 0.80, "tier2": 0.80}
STABLE = lambda s: s in {"USDC", "USDT", "GHO", "USDTB", "DAI"}


def _cap(project="aave-v3", symbol="USDC", S=135.6e6, B=99.68e6, base=2.16, eff=5.56):
    pool = {"project": project, "symbol": symbol,
            "totalSupplyUsd": S, "totalBorrowUsd": B, "apyBase": base}
    return deposit_capacity(pool, eff, aave_family=FAMILY, kinks=KINKS, stable_fn=STABLE)


def test_below_kink_modeled_hand_computed():
    # USDtb anchor: y* = (−3.4+sqrt(3.4²+4·2.16·4.56))/(2·2.16) = 0.865398 → X ≈ $21.09M
    r = _cap()
    assert r.mode == "modeled" and r.estimated is False
    assert r.capacity_usd == pytest.approx(21.09e6, rel=2e-3)


def test_above_kink_upper_bound_hand_computed():
    # GHO anchor: u0 = 1.567/1.721 = 0.9105 > 0.90 → bound = B/0.9 − S ≈ $20,111
    r = _cap(symbol="GHO", S=1.721e6, B=1.567e6, base=8.02, eff=8.02)
    assert r.mode == "upper_bound" and r.estimated is False
    assert r.capacity_usd == pytest.approx(20_111, rel=2e-3)


def test_pure_reward_pool_linear_dilution():
    # s0=0, e0=r0=5, target 4 → y=0.8 → X = S(1−y)/y = 0.25·S
    r = _cap(S=1e6, B=0.5e6, base=0.0, eff=5.0)
    assert r.mode == "modeled"
    assert r.capacity_usd == pytest.approx(250_000)


def test_tier2_estimated_and_conservative_kink():
    # u0=0.85: below tier-1 stable kink (0.90 → modeled) but ABOVE tier-2 kink (0.80
    # → upper_bound). Conservatism lives in the MODE, not the value.
    t1 = _cap(project="aave-v3", S=1e6, B=0.85e6, base=10.0, eff=10.0)
    t2 = _cap(project="silo-v2", S=1e6, B=0.85e6, base=10.0, eff=10.0)
    assert t1.mode == "modeled" and t1.estimated is False
    assert t2.mode == "upper_bound" and t2.estimated is True
    assert t2.capacity_usd == pytest.approx(0.85e6 / 0.80 - 1e6)  # $62.5k


def test_tier1_volatile_kink_for_eth_class():
    # WETH not in STABLE → tier1_volatile kink 0.80; u0=0.85 > 0.80 → upper bound
    r = _cap(symbol="WETH", S=1e6, B=0.85e6, base=3.0, eff=3.0)
    assert r.mode == "upper_bound"


def test_null_paths():
    assert _cap(S=None) is None                          # missing supplied
    assert _cap(B=None) is None                          # missing borrowed
    assert _cap(B=0.0) is None                           # zero utilization
    assert _cap(base=0.5, eff=0.9) is None               # e0 <= 1pp -> meaningless
```

- [ ] **Step 2: Run to verify failure**

Run: `PYTHONIOENCODING=utf-8 .venv/Scripts/pytest codee/tests/test_capacity.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'codee.services.routes.capacity'`

- [ ] **Step 3: Implement `codee/services/routes/capacity.py`:**

```python
"""Pure deposit-capacity math. NO I/O. NO state. analyzer/costs twin.

Paul's metric (spec 2026-06-11): how much new deposit a pool absorbs before its
effective APY drops 1 percentage point. Depositing X leaves borrows B unchanged
and grows supply S; with y = S/(S+X):

  organic(X) = s0*y^2   -- kinked-utilization model below the kink, zero base
                           rate, calibrated through the observed point (absorbs
                           slope1/reserve-factor/kink jointly)
  reward(X)  = r0*y     -- fixed-budget emissions diluted: exact for ANY protocol

Solve s0*y^2 + r0*y = e0 - delta (quadratic in y) -> X = S*(1-y)/y.

Above the assumed kink the current point sits on the unobservable slope2 branch:
report the distance-to-kink upper bound (B/k - S), mode 'upper_bound' — the true
-1pp capacity is smaller (slope2 is typically 10-60x slope1).

Tiers: projects in aave_family use kink 0.90 (stables) / 0.80 (ETH/BTC class);
everything else uses the conservative 0.80 and is flagged estimated=True (the
'~' marker in the UI). A lower assumed kink only ever flips pools into
upper_bound mode earlier — it never overstates capacity mode-wise.
"""
import math
from dataclasses import dataclass

DELTA_PP = 1.0   # Paul's threshold: -1 percentage point on the total effective APY


@dataclass(frozen=True)
class CapacityResult:
    capacity_usd: float
    mode: str            # 'modeled' | 'upper_bound'
    estimated: bool      # True = tier-2 (interest-rate curve not verified)


def deposit_capacity(pool: dict, effective_apy: float, *,
                     aave_family: set, kinks: dict, stable_fn) -> CapacityResult | None:
    """pool needs totalSupplyUsd, totalBorrowUsd, apyBase, project, symbol.
    effective_apy = the APY the board shows (organic + LAV-discounted reward).
    Returns None when not computable (missing legs data, zero utilization, or
    e0 <= delta — render '—', never guess)."""
    S = pool.get("totalSupplyUsd")
    B = pool.get("totalBorrowUsd")
    if not S or not B or S <= 0 or B <= 0:
        return None
    e0 = float(effective_apy)
    if e0 <= DELTA_PP:
        return None
    s0 = max(0.0, float(pool.get("apyBase") or 0.0))
    r0 = max(0.0, e0 - s0)
    u0 = B / S

    tier1 = pool.get("project") in aave_family
    if tier1:
        k = kinks["tier1_stable"] if stable_fn(pool.get("symbol")) else kinks["tier1_volatile"]
    else:
        k = kinks["tier2"]
    estimated = not tier1

    if u0 > k:
        return CapacityResult(B / k - S, "upper_bound", estimated)

    target = e0 - DELTA_PP
    if s0 <= 1e-12:
        y = target / r0 if r0 > 0 else None
    else:
        y = (-r0 + math.sqrt(r0 * r0 + 4.0 * s0 * target)) / (2.0 * s0)
    if y is None or y <= 0.0 or y >= 1.0:
        return None
    return CapacityResult(S * (1.0 - y) / y, "modeled", estimated)
```

- [ ] **Step 4: Run — ALL PASS** (if an anchor fails, re-derive the arithmetic before touching the implementation; the tests encode the spec). Then full suite.

- [ ] **Step 5: Commit**

```bash
git add codee/services/routes/capacity.py codee/tests/test_capacity.py
git commit -m "cap-2: pure deposit-capacity engine — quadratic dilution model + above-kink upper bound"
```

---

### Task 3: API — capacity fields on `PassiveRoute`

**Files:**
- Modify: `codee/services/api/models.py` (PassiveRoute)
- Modify: `codee/services/api/router.py` (routes_passive)
- Test: `codee/tests/test_api.py`

- [ ] **Step 1: Write the failing test** — append to `codee/tests/test_api.py`, reusing the file's existing `app` fixture pattern (READ the existing passive tests first and mirror their seeding; the seeded pools must include `totalSupplyUsd`/`totalBorrowUsd` — check `_load_pools`' SELECT already returns them; if the seeding helper doesn't set them, extend the seeded rows for this test):

```python
async def test_passive_routes_carry_capacity_fields(app, tmp_path, monkeypatch):
    """deposited + capacity fields are additive; computable pool gets a number,
    pool without borrow data gets None (fail-open, route still listed)."""
    # seed two pools following the file's existing seeding pattern:
    #  p1: aave-v3 USDC, total_supply_usd=135.6e6, total_borrow_usd=99.68e6,
    #      supply_apy_base=2.16, supply_apy_reward=3.40  -> capacity ~= 21.09e6
    #  p2: supply-only pool (total_borrow_usd NULL)      -> capacity None
    app_, db = app
    # Seed EXACTLY like the existing test_passive_routes_carry_cost_fields in this
    # file does (same INSERT/helper), but with two rows and these field values:
    #   row1: chain=Ethereum project=aave-v3 symbol=USDTB tvl_usd=35.9e6
    #         supply_apy_base=2.16 supply_apy_reward=3.40
    #         total_supply_usd=135.6e6 total_borrow_usd=99.68e6 status=active
    #   row2: chain=Sui project=ember-protocol symbol=USDC tvl_usd=5e6
    #         supply_apy_base=14.0 supply_apy_reward=0
    #         total_supply_usd=NULL total_borrow_usd=NULL status=active
    from httpx import AsyncClient, ASGITransport
    async with AsyncClient(transport=ASGITransport(app=app_), base_url="http://t") as c:
        resp = await c.get("/api/codee/routes/passive")
    assert resp.status_code == 200
    routes = {(r["chain"], r["project"], r["symbol"]): r for r in resp.json()}
    r1 = routes[("Ethereum", "aave-v3", "USDTB")]
    assert r1["deposited_usd"] == pytest.approx(135.6e6)
    assert r1["deposit_capacity_usd"] == pytest.approx(21.09e6, rel=2e-3)
    assert r1["capacity_mode"] == "modeled"
    assert r1["capacity_estimated"] is False
    r2 = next(r for r in resp.json() if r["deposit_capacity_usd"] is None)
    assert r2["capacity_mode"] is None          # not computable, still listed
```

(The `...seed...` is filled by copying the file's existing snapshot-seeding code — exact SQL columns visible in the neighboring passive tests. The assertions above are the contract.)

NOTE: this test needs `supply_apy_reward=3.40` to flow into `effective_apy` WITHOUT a LAV discount distorting the anchor — aave-v3's reward token (AAVE) is LAV bucket A = 0% discount, so effective = 2.16+3.40 = 5.56 exactly. Keep project `aave-v3`.

- [ ] **Step 2: Run to verify failure** (missing fields).

- [ ] **Step 3: Models** — in `codee/services/api/models.py`, append to `PassiveRoute` after `cost_breakdown`:

```python
    deposited_usd: float | None = None        # total supplied (market size, what protocol UIs show)
    deposit_capacity_usd: float | None = None # deposit that moves effective APY by -1pp; None = not computable
    capacity_mode: str | None = None          # 'modeled' | 'upper_bound' (above kink: true value is lower)
    capacity_estimated: bool = False          # tier-2: interest-rate curve not verified ("~" in UI)
```

- [ ] **Step 4: Router** — in `codee/services/api/router.py`:

Imports: add `load_ir_models, load_stable_symbols` to the config import; add:

```python
from codee.services.routes.capacity import deposit_capacity
```

In `routes_passive`, before the loop:

```python
    irm = load_ir_models()
    fam = set(irm["aave_family"])
    stables = load_stable_symbols()
    stable_fn = lambda s: normalize_symbol(s) in stables
```

Inside the loop (after `cf = _cost_fields(rc)` block), compute and pass:

```python
        cap = deposit_capacity(p, r.effective_apy, aave_family=fam,
                               kinks=irm["kink"], stable_fn=stable_fn) if p else None
        deposited = (p.get("totalSupplyUsd") if p else None) or r.min_tvl_usd
```

and extend the `PassiveRoute(...)` constructor:

```python
            deposited_usd=deposited,
            deposit_capacity_usd=cap.capacity_usd if cap else None,
            capacity_mode=cap.mode if cap else None,
            capacity_estimated=cap.estimated if cap else False,
```

(`normalize_symbol` is already imported in the router.)

- [ ] **Step 5: Run API tests + full suite — ALL PASS** (existing tests unaffected: fields additive with defaults; golden untouched).

- [ ] **Step 6: Commit**

```bash
git add codee/services/api/models.py codee/services/api/router.py codee/tests/test_api.py
git commit -m "cap-3: passive API ships deposited + deposit-capacity (-1pp) facts"
```

---

### Task 4: VT frontend — `Avail.` rename, `Cap −1%` column, panel lines, capital warning

**Files (ONLY):** `F:/codefee/Volume_tracker/web/index.html` — frontend-only.

Current state markers (verify by reading; line numbers drift): passive view config at `passive: {` (~line 7985) with `cols: ['Chain', 'Project', 'Symbol', 'Eff APY', 'Liquidity', 'Flag', 'Cost $']`, `ralign: [3, 4, 6]`; `codeeCostPanel` VIABILITY block (~line 7952); `codeeRecalcViability` (~line 7964); codee CSS block has `.ccp-*` rules.

- [ ] **Step 1: Passive view config** — change to:

```js
      cols: ['Chain', 'Project', 'Symbol', 'Eff APY', 'Avail.', 'Cap −1%', 'Flag', 'Cost $'],
      ralign: [3, 4, 5, 7],
```

and in its `row(d)`, after the liquidity cell `<td class="r">${codeeFmtTvl(d.tvl_usd)}</td>` insert:

```js
        <td class="r">${codeeFmtCap(d)}</td>
```

- [ ] **Step 2: Formatter** — add next to `codeeFmtCost`:

```js
  function codeeFmtCap(d) {
    if (d.deposit_capacity_usd == null) return '—';
    const v = codeeFmtTvl(d.deposit_capacity_usd);
    if (d.capacity_mode === 'upper_bound') {
      const tip = 'above the rate-curve kink — true capacity is lower'
        + (d.capacity_estimated ? ' (estimate: interest-rate curve not verified)' : '');
      return `<span class="codee-cap-ub" title="${tip}">&lt;${v}</span>`;
    }
    if (d.capacity_estimated) {
      return `<span title="estimate — interest-rate curve not verified">~${v}</span>`;
    }
    return v;
  }
```

- [ ] **Step 3: Panel lines** — in `codeeCostPanel`'s VIABILITY block, insert BEFORE the `Min viable capital` line (guarded — multihop routes lack these fields):

```js
      ${d.deposited_usd != null ? `<div class="ccp-kv"><span>Deposited (market size)</span><b>${codeeFmtTvl(d.deposited_usd)}</b></div>` : ''}
      ${d.deposit_capacity_usd != null ? `<div class="ccp-kv"><span>Deposit capacity (−1pp APY)</span><b>${codeeFmtCap(d)}</b></div>` : ''}
```

and AFTER the Capital input line add the hidden warning hint:

```js
        <div class="ccp-kv codee-capw" style="display:none"><span></span><b class="ccp-warn">rate impact &gt; 1%</b></div>
```

- [ ] **Step 4: Capital warning** — in `codeeRecalcViability`, after computing `cap`, add (before the early-return guard so it also fires when cost is null):

```js
    const capw = row.querySelector('.codee-capw');
    if (capw) {
      const over = d.deposit_capacity_usd != null && cap > d.deposit_capacity_usd;
      capw.style.display = over ? '' : 'none';
      row.querySelector('.codee-cap-input').classList.toggle('ccp-warn-input', over);
    }
```

- [ ] **Step 5: CSS** — add to the codee styles block:

```css
  .codee-cap-ub { color: #F0B90B; }
  .ccp-warn-input { border-color: #F6465D !important; color: #F6465D; }
```

- [ ] **Step 6: Visual check** — load `file:///F:/codefee/Volume_tracker/web/index.html` via Playwright; inject a fake passive row (`codeeViewRows=[{...passive fields incl. deposited_usd: 135.6e6, deposit_capacity_usd: 21.09e6, capacity_mode:'modeled', net/effective fields...}]`) + table row, call `codeeToggleCost`, verify: Deposited + capacity lines render; typing capital 30000000 (> 21.09M) shows the red hint + red input border; 1000 hides it. Verify a `capacity_mode:'upper_bound'` object renders `<$20.1K` in amber via `codeeFmtCap`.

- [ ] **Step 7: Commit**

```bash
git add web/index.html
git commit -m "cap-4: Avail. header, Cap -1% column, Deposited+capacity panel lines, over-capacity warning"
```

---

### Task 5: Mirror backend to AAVE_STRAT + full suites

**Files:** Tasks 1–3 files mirrored into `F:/codefee/AAVE_STRAT` (same paths minus `codee/` prefix, imports `codee.x` → `x`). Frontend NOT mirrored (established pattern). AAVE_STRAT has uncommitted local changes in `.gitignore`/`web/index.html`/`imagem.md` — do NOT stage them.

- [ ] **Step 1:** Mirror: `config/ir_models.json` (verbatim), `config/config.py` (loader diff), `services/routes/capacity.py` (verbatim — pure, only stdlib imports), `services/api/models.py` + `services/api/router.py` (diffs), tests `test_config.py`/`test_capacity.py`/`test_api.py` (strip `codee.` prefix; adapt test_api to that repo's fixture names — read it first).
- [ ] **Step 2:** Run: `cd F:/codefee/AAVE_STRAT && PYTHONIOENCODING=utf-8 .venv/Scripts/pytest -q` — ALL PASS (count rises ~9).
- [ ] **Step 3:** Commit (only the mirrored files):

```bash
git add config/ir_models.json config/config.py services/routes/capacity.py services/api/models.py services/api/router.py tests/test_config.py tests/test_capacity.py tests/test_api.py
git commit -m "Deposit capacity (mirror): -1pp APY engine + passive API fields"
```

- [ ] **Step 4:** Re-run the VT suite one last time — green.

---

### Task 6: Merge + deploy + live verify

- [ ] **Step 1:** Merge `codee-capacity` → VT `main` and AAVE_STRAT `master` (stash local edits in AAVE_STRAT around the merge). Full suites green post-merge.
- [ ] **Step 2:** Deploy via `scripts/_deploy.py` (bundle path already Windows-safe). Backend changed → restart happens in the script.
- [ ] **Step 3: Live verify (server, port 8000):**
  - `GET /api/codee/routes/passive?limit=200` → entries carry the 4 new fields.
  - GHO@Avalanche row (if still listed): `capacity_mode == "upper_bound"`, capacity ≈ $20k order.
  - A big aave-v3 mainnet stable: `modeled` with capacity in the millions.
  - A non-Aave top row (silo/euler/fluid): `capacity_estimated == true`.
  - Dashboard: Passive shows `Avail.` + `Cap −1%` columns; panel shows Deposited + capacity; capital input warns over capacity. (Hard-refresh needed.)
- [ ] **Step 4:** Update `docs/codee-backlog.md` (both repos) + memory: capacity feature DONE + deployed, server HEAD.
