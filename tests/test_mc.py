# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 E Douglas, University of Arizona and contributors
"""Tests for the Monte Carlo cost-risk rollup (bomgen.mc, design D15/D16).

numpy-dependent tests use ``pytest.importorskip`` so the core suite still
runs without the [mc] extra installed.
"""
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
import bomgen  # noqa: E402
from bomgen import mc  # noqa: E402  (stdlib-only import; numpy is lazy)

SPECLESS_CSV = ("Level,Qty,Number,Name\n"
                "1,1,NCC-FA010.SLDASM,Weldment\n"
                "1.1,4,NCC-FP020.SLDPRT,Plate\n"
                "2,3,NCC-FP030.SLDPRT,Bracket\n")

SPECS_TABLE = ("File,Spec\n"
               "NCC-FA010.SLDASM,SPEC-WELD-001\n"
               "NCC-FP030.SLDPRT,SPEC-MACH-002\n")


def _mc_build(tmp_path, costs, argv_extra=(), config_extra=""):
    (tmp_path / "bom.csv").write_text(SPECLESS_CSV, encoding="utf-8")
    (tmp_path / "specs.csv").write_text(SPECS_TABLE, encoding="utf-8")
    (tmp_path / "costs.csv").write_text(costs, encoding="utf-8")
    cfgf = tmp_path / "cfg.toml"
    cfgf.write_text('[columns]\nspecs = "Specs"\n[budget]\n'
                    'specs_file = "specs.csv"\ncosts_file = "costs.csv"\n'
                    + config_extra, encoding="utf-8")
    rc = bomgen.main([str(tmp_path / "bom.csv"), "-c", str(cfgf),
                      "--dashboard", str(tmp_path / "dash.html"),
                      "--budget", str(tmp_path / "budget.xlsx"),
                      "--quiet", *argv_extra])
    assert rc == 0
    return (tmp_path / "dash.html").read_text(encoding="utf-8")


def _dash_data(page):
    start = page.index("const DATA = ") + len("const DATA = ")
    return json.loads(page[start:page.index(";\n", start)])


def _warnbox(page):
    """The warning banner's HTML. Assertions about Vnn codes must look
    here, not at the whole page: the inlined minified vega bundle happens
    to contain identifiers like ``V18(`` and ``O17``."""
    i = page.find('id="warnbox"')
    return page[i:page.index("</div>", i)] if i >= 0 else ""


# ------------------------------------------------------------------ parser

@pytest.mark.parametrize("cell,best,expect", [
    ("20%", 1000, (200, 200)),
    ("±20%", 1000, (200, 200)),
    ("+/-20%", 1000, (200, 200)),
    ("+-20%", 1000, (200, 200)),
    ("$15,000", 100000, (15000, 15000)),
    ("+/-15000", 100000, (15000, 15000)),
    ("+30%/-10%", 1000, (100, 300)),
    ("+30/-10%", 1000, (100, 300)),      # % on either side: both relative
    ("+30%/-10", 1000, (100, 300)),
    ("+ 30 % - 10 %", 1000, (100, 300)),  # whitespace anywhere; "/" optional
    ("+60,000 / -20,000", 1e6, (20000, 60000)),
    ("+$2,000/-$500", 10000, (500, 2000)),
    ("0%", 12345, (0, 0)),
    (" 0 % ", 12345, (0, 0)),
])
def test_parse_uncertainty_grammar(cell, best, expect):
    assert mc.parse_uncertainty(cell, best) == expect


@pytest.mark.parametrize("cell", ["TBD", "20K", "~20%", "-20%", "+30%",
                                  "abc%", "+30%/", "++20%"])
def test_parse_uncertainty_errors(cell):
    with pytest.raises(mc.UncertaintyError):
        mc.parse_uncertainty(cell, 1000)


def test_parse_uncertainty_suspicious_hint():
    """Absolute sigma under 1% of Best: rejected with a 'did you mean %?'
    hint (the caller then substitutes the default, V17)."""
    with pytest.raises(mc.UncertaintyError) as e:
        mc.parse_uncertainty("0.2", 1000)
    assert "did you mean 0.2%?" in e.value.hint
    with pytest.raises(mc.UncertaintyError) as e:
        mc.parse_uncertainty("+2/-1", 1000)
    assert "%" in e.value.hint
    # blank is a ValueError (caller decision), not an UncertaintyError
    with pytest.raises(ValueError):
        mc.parse_uncertainty("   ", 1000)


# ------------------------------------------------------------------ model

def test_split_normal_percentiles():
    """Median = Best; the 1-sigma points sit at the Phi(-1)=15.866th and
    Phi(1)=84.134th percentiles of the samples, within 3 Monte Carlo
    standard errors (SE of an empirical quantile q is
    sqrt(q(1-q)/n) / f(x_q); the split-normal density at Best -/+ sigma
    is phi(1)/sigma_side with phi(1) = 0.24197, and at the median
    phi(0)/sigma_side with phi(0) = 0.39894). The REPORTED p16/p84 use
    round percentiles (the spec's convention), which differ from
    Best -/+ sigma by sigma*(1 - 0.99446): asserted with that allowance."""
    np = pytest.importorskip("numpy")
    n, best, sm, sp = 2_000_000, 1000.0, 100.0, 300.0
    r = mc.simulate([{"spec": "A", "best": best,
                      "sigma_minus": sm, "sigma_plus": sp}],
                    n=n, rho=0.0, rng=12345)
    t, samples = r["total"], r["total_samples"]
    PHI_M1 = 0.1586552539  # Phi(-1)
    se16 = (PHI_M1 * (1 - PHI_M1) / n) ** 0.5 / (0.24197 / sm)
    se84 = (PHI_M1 * (1 - PHI_M1) / n) ** 0.5 / (0.24197 / sp)
    se50 = (0.25 / n) ** 0.5 / (0.39894 / max(sm, sp))
    q = np.percentile(samples, [100 * PHI_M1, 50, 100 * (1 - PHI_M1)],
                      method="linear")
    np.testing.assert_allclose(q[0], best - sm, atol=3 * se16)
    np.testing.assert_allclose(q[1], best, atol=3 * se50)
    np.testing.assert_allclose(q[2], best + sp, atol=3 * se84)
    # reported round-percentile stats: ideal-convention gap + sampling
    GAP = 1 - 0.9944578832  # |Phi^-1(0.16)| = 0.99446
    np.testing.assert_allclose(t["p16"], best - sm, atol=sm * GAP + 3 * se16)
    np.testing.assert_allclose(t["p84"], best + sp, atol=sp * GAP + 3 * se84)


def test_analytic_sums():
    np = pytest.importorskip("numpy")
    sig = [100.0, 200.0, 300.0, 150.0, 250.0]
    items = [{"spec": f"S{i}", "best": 10000.0,
              "sigma_minus": s, "sigma_plus": s} for i, s in enumerate(sig)]
    n = 200_000
    # rho = 0: var(total) = sum sigma^2. Relative SE of a sample std is
    # about 1/sqrt(2n) = 0.16%; 3 SE ~ 0.5%.
    r0 = mc.simulate(items, n=n, rho=0.0, rng=1)["total"]
    np.testing.assert_allclose(r0["std"], np.sqrt(np.sum(np.square(sig))),
                               rtol=5e-3)
    # rho -> 0.99: std -> sqrt(rho (sum sigma)^2 + (1-rho) sum sigma^2)
    r99 = mc.simulate(items, n=n, rho=0.99, rng=1)["total"]
    exp = np.sqrt(0.99 * np.sum(sig) ** 2 + 0.01 * np.sum(np.square(sig)))
    np.testing.assert_allclose(r99["std"], exp, rtol=1e-2)
    # symmetric total: mean = sum Best (clipping negligible here)
    np.testing.assert_allclose(r0["mean"], 50000.0, rtol=1e-3)


def test_equicorrelation_recovered():
    """Infer rho from the total variance of two symmetric specs:
    var(T) = sigma^2 (2 + 2 rho) for equal sigmas, so
    rho_hat = var(T)/(2 sigma^2) - 1."""
    np = pytest.importorskip("numpy")
    items = [{"spec": "A", "best": 1e6, "sigma_minus": 100.0,
              "sigma_plus": 100.0},
             {"spec": "B", "best": 1e6, "sigma_minus": 100.0,
              "sigma_plus": 100.0}]
    r = mc.simulate(items, n=400_000, rho=0.3, rng=2)["total"]
    rho_hat = r["std"] ** 2 / (2 * 100.0 ** 2) - 1
    np.testing.assert_allclose(rho_hat, 0.3, atol=0.01)


def test_reproducibility_and_rng_normalization():
    np = pytest.importorskip("numpy")
    items = [{"spec": "A", "best": 1000.0, "sigma_minus": 100.0,
              "sigma_plus": 300.0}]
    a = mc.simulate(items, n=10_000, rho=0.3, rng=7)["total_samples"]
    b = mc.simulate(items, n=10_000, rho=0.3, rng=7)["total_samples"]
    np.testing.assert_array_equal(a, b)
    c = mc.simulate(items, n=10_000, rho=0.3, rng=8)["total_samples"]
    assert not np.array_equal(a, c)
    # SPEC 7: an int seed and a Generator built from it are equivalent
    g = mc.simulate(items, n=10_000, rho=0.3,
                    rng=np.random.default_rng(7))["total_samples"]
    np.testing.assert_array_equal(a, g)


def test_golden_against_vendored_reference():
    """Bit-for-bit agreement with the vendored oracle on a mixed fixture
    (symmetric %, asymmetric %, absolute, exact)."""
    np = pytest.importorskip("numpy")
    from tests import reference_uncertainty_mc as ref
    fixture = [  # (best, uncertainty cell)
        (18500.0, "+30%/-10%"),
        (12000.0, "20%"),
        (100000.0, "+/-15000"),
        (3000.0, "+2,000/-500"),
        (1840.5, "0%"),
    ]
    items, triples = [], []
    for i, (best, cell) in enumerate(fixture):
        sm, sp = mc.parse_uncertainty(cell, best)
        items.append({"spec": f"S{i}", "best": best,
                      "sigma_minus": sm, "sigma_plus": sp})
        triples.append((best, sm, sp))
    ours = mc.simulate(items, n=50_000, rho=0.3, rng=0)["total_samples"]
    theirs, _, _ = ref.simulate(triples, n=50_000, rho=0.3, seed=0)
    np.testing.assert_array_equal(ours, theirs)


def test_truncation_clips_and_counts():
    pytest.importorskip("numpy")
    r = mc.simulate([{"spec": "A", "best": 1000.0, "sigma_minus": 500.0,
                      "sigma_plus": 500.0}], n=100_000, rho=0.0, rng=0)
    # P(x<0) = Phi(-2) = 2.28%: above the 1% V19 threshold
    assert r["specs"][0]["clipped"] > 0.01
    assert float(r["total_samples"].min()) >= 0.0


def test_variance_shares_sum_to_one():
    np = pytest.importorskip("numpy")
    items = [{"spec": f"S{i}", "best": 1000.0 * (i + 1),
              "sigma_minus": 50.0 * (i + 1), "sigma_plus": 120.0 * (i + 1)}
             for i in range(6)]
    r = mc.simulate(items, n=50_000, rho=0.3, rng=3)
    np.testing.assert_allclose(sum(s["share"] for s in r["specs"]), 1.0,
                               rtol=1e-9)


def test_rho_validation():
    pytest.importorskip("numpy")
    items = [{"spec": "A", "best": 1.0, "sigma_minus": 0.1,
              "sigma_plus": 0.1}]
    for bad in (-0.1, 1.0, 1.5):
        with pytest.raises(ValueError):
            mc.simulate(items, n=10, rho=bad, rng=0)


# ------------------------------------------------------------- integration

COSTS_MC = ("Spec,WAG,ROM,Quote,Uncertainty,Note\n"
            "SPEC-WELD-001,25000,18500,,+30%/-10%,vendor letter\n"
            "SPEC-MACH-002,12000,,,20%,\n")


def test_end_to_end_outputs(tmp_path):
    pytest.importorskip("numpy")
    pytest.importorskip("altair")
    pytest.importorskip("vl_convert")
    page = _mc_build(tmp_path, COSTS_MC, argv_extra=["--mc"])
    data = _dash_data(page)
    mcd = data["mc"]
    assert mcd["settings"] == {
        "n": 100000, "seed": 0, "rho": 0.3,
        "numpy": pytest.importorskip("numpy").__version__,
        "distribution": "split-normal"}
    assert len(mcd["total"]["scurve"]) == 99
    costs = [r["cost"] for r in mcd["total"]["scurve"]]
    assert costs == sorted(costs)  # monotonic S-curve
    # self-contained: no external scripts/styles, vega-embed inlined
    assert '<script src="http' not in page and '<link href="http' not in page
    assert "vegaEmbed" in page
    # chart files
    for name in ("scurve", "drivers"):
        for ext in (".vl.json", ".svg", ".png"):
            f = tmp_path / "mc_charts" / f"{name}{ext}"
            assert f.exists() and f.stat().st_size > 0
        ET.fromstring((tmp_path / "mc_charts" / f"{name}.svg")
                      .read_text(encoding="utf-8"))  # SVG parses as XML
    # workbook Monte Carlo sheet
    import openpyxl
    wb = openpyxl.load_workbook(tmp_path / "budget.xlsx")
    assert "Monte Carlo" in wb.sheetnames
    ms = wb["Monte Carlo"]
    assert [c.value for c in ms[5]] == ["Spec", "Best", "Uncertainty", "σ−",
                                        "σ+", "P50", "P70", "P84",
                                        "Variance share", "Clipped %"]
    rows = {ms.cell(row=r, column=1).value: r for r in range(6, 10)}
    tr = rows["TOTAL"]
    assert ms.cell(row=tr, column=6).value == pytest.approx(
        mcd["total"]["p50"])


def test_cli_overrides_and_config(tmp_path):
    pytest.importorskip("numpy")
    p1 = _mc_build(tmp_path, COSTS_MC, config_extra="mc = true\n")
    d1 = _dash_data(p1)["mc"]
    p2 = _mc_build(tmp_path, COSTS_MC,
                   argv_extra=["--mc", "--mc-seed", "9",
                               "--mc-samples", "20000",
                               "--mc-correlation", "0.5"])
    d2 = _dash_data(p2)["mc"]
    assert d1["settings"]["seed"] == 0 and d2["settings"]["seed"] == 9
    assert d2["settings"]["n"] == 20000 and d2["settings"]["rho"] == 0.5
    assert d1["total"]["p50"] != d2["total"]["p50"]


def test_v18_and_v19_warnings(tmp_path):
    pytest.importorskip("numpy")
    costs = ("Spec,WAG,Uncertainty\n"
             "SPEC-WELD-001,10000,+/-5000\n"   # sigma- = Best/2: clipped >1%
             "SPEC-MACH-002,9000,\n")          # blank, no default: exact
    page = _mc_build(tmp_path, costs, argv_extra=["--mc"])
    wb_ = _warnbox(page)
    assert "V18:" in wb_ and "SPEC-MACH-002" in wb_
    assert "V19:" in wb_ and "SPEC-WELD-001" in wb_


def test_v17_unparseable_and_default(tmp_path):
    pytest.importorskip("numpy")
    costs = ("Spec,WAG,Uncertainty\n"
             "SPEC-WELD-001,10000,TBD\n"
             "SPEC-MACH-002,9000,0.2\n")       # suspicious: hint
    page = _mc_build(tmp_path, costs, argv_extra=["--mc"],
                     config_extra='default_uncertainty = "20%"\n')
    wb_ = _warnbox(page)
    assert "V17:" in wb_ and "TBD" in wb_ and "did you mean" in wb_
    # with a default set, no V18
    assert "V18:" not in wb_


def test_feature_off_no_mc_artifacts(tmp_path):
    """Rule 3: without --mc (and mc=false), outputs carry no MC trace —
    no DATA.mc, no vega bundle, no Monte Carlo sheet. (Cell-level identity
    with the pre-change generator was verified against a pre-change
    worktree during development; this guards the invariant.)"""
    page = _mc_build(tmp_path, COSTS_MC)
    assert "mc" not in _dash_data(page)
    assert "vegaEmbed" not in page and "__MC__" not in page
    import openpyxl
    wb = openpyxl.load_workbook(tmp_path / "budget.xlsx")
    assert "Monte Carlo" not in wb.sheetnames
    # the Uncertainty column still passes through to the Budget sheet
    assert "Uncertainty" in [c.value for c in wb["Budget"][6]]


def test_numpy_missing_degrades_to_v20(tmp_path, monkeypatch):
    def boom():
        raise ImportError("no numpy")
    monkeypatch.setattr(mc, "_import_numpy", boom)
    page = _mc_build(tmp_path, COSTS_MC, argv_extra=["--mc"])
    wb_ = _warnbox(page)
    assert "V20:" in wb_ and 'pdmbomgen[mc]' in wb_
    assert "mc" not in _dash_data(page)


def test_bad_rho_degrades_to_v20(tmp_path):
    pytest.importorskip("numpy")
    page = _mc_build(tmp_path, COSTS_MC,
                     argv_extra=["--mc", "--mc-correlation", "1.5"])
    assert "V20:" in _warnbox(page) and "mc" not in _dash_data(page)


def test_charts_missing_degrades_to_v21(tmp_path, monkeypatch):
    pytest.importorskip("numpy")
    monkeypatch.setitem(sys.modules, "altair", None)  # import raises
    page = _mc_build(tmp_path, COSTS_MC, argv_extra=["--mc"])
    assert "V21:" in _warnbox(page)
    data = _dash_data(page)
    assert "mc" in data and "charts" not in data["mc"]  # tables, no charts
    assert len(page) < 300_000  # the ~0.9 MB vega bundle is not inlined
    import openpyxl
    wb = openpyxl.load_workbook(tmp_path / "budget.xlsx")
    assert "Monte Carlo" in wb.sheetnames  # MC tables still written


def test_mc_requires_budget_output(tmp_path):
    (tmp_path / "bom.csv").write_text(SPECLESS_CSV, encoding="utf-8")
    with pytest.raises(SystemExit):
        bomgen.main([str(tmp_path / "bom.csv"), "--html",
                     str(tmp_path / "o.html"), "--mc"])


# ------------------------------------------------------------------ charts

def test_chart_functions():
    pytest.importorskip("numpy")
    pytest.importorskip("altair")
    from bomgen import mc_plots
    items = [{"spec": f"S{i}", "best": 1000.0 * (i + 1),
              "sigma_minus": 100.0, "sigma_plus": 200.0} for i in range(3)]
    res = mc.simulate(items, n=20_000, rho=0.3, rng=0)
    block = {"settings": {"n": 20000, "seed": 0, "rho": 0.3,
                          "numpy": "x", "distribution": "split-normal"},
             "pointEstimate": 6000.0, "total": res["total"],
             "specs": res["specs"]}

    def marks(spec):
        out = []
        for layer in spec.get("layer", [spec]):
            m = layer.get("mark")
            out.append(m["type"] if isinstance(m, dict) else m)
        return out

    sc = mc_plots.scurve_chart(block).to_dict()
    assert "line" in marks(sc) and "rule" in marks(sc) and "text" in marks(sc)
    line = next(l for l in sc["layer"]
                if (l.get("mark") or {}).get("type") == "line")
    assert line["mark"]["strokeWidth"] == 2
    assert any((l.get("mark") or {}).get("strokeDash") for l in sc["layer"])
    dr = mc_plots.drivers_chart(block).to_dict()
    assert "bar" in marks(dr) and "text" in marks(dr)
    bar = next(l for l in dr["layer"]
               if (l.get("mark") or {}).get("type") == "bar")
    assert bar["mark"]["cornerRadiusEnd"] == 4


# ------------------------------------------------------------ example pin

def test_example_data_pinned_stats():
    """Seeded P50/P70 of the shipped example costs (n=100000, rho=0.3,
    seed=0). These values change only when the model, the sampling order
    or the example data change — all deliberate events."""
    np = pytest.importorskip("numpy")
    items = [
        {"spec": "ASTM B753", "best": 3000.0,
         "sigma_minus": 500.0, "sigma_plus": 2000.0},
        {"spec": "RFQ-HDWE-001", "best": 1840.50,
         "sigma_minus": 0.0, "sigma_plus": 0.0},
        {"spec": "RFQ-MACH-001", "best": 12000.0,
         "sigma_minus": 6000.0, "sigma_plus": 6000.0},
        {"spec": "RFQ-WELD-001", "best": 18500.0,
         "sigma_minus": 1850.0, "sigma_plus": 5550.0},
    ]
    t = mc.simulate(items, n=100_000, rho=0.3, rng=0)["total"]
    np.testing.assert_allclose(t["p50"], 36933.42, atol=0.01)
    np.testing.assert_allclose(t["p70"], 41548.94, atol=0.01)


# ------------------------------------------------------ WBS Sankey (D19)

def test_sankey_per_spec_lanes_without_wbs_column(tmp_path):
    """No WBS column -> one lane per costed spec, baselines are the Best
    values, and each lane's 2-sigma sits above its Best."""
    pytest.importorskip("numpy")
    page = _mc_build(tmp_path, COSTS_MC, argv_extra=("--mc",))
    sk = _dash_data(page)["mc"]["sankey"]
    assert sk["grouped"] is False
    assert [r["wbs"] for r in sk["lanes"]] == \
        ["SPEC-WELD-001", "SPEC-MACH-002"]   # descending Best
    assert [r["best"] for r in sk["lanes"]] == [18500.0, 12000.0]  # Best = ROM
    for r in sk["lanes"]:
        assert r["p977"] > r["best"]
    assert sk["totalBest"] == 30500.0
    assert sk["lanesP977"] == pytest.approx(sum(r["p977"]
                                                for r in sk["lanes"]))
    # marginal quantiles don't add: the stacked 2-sigma column exceeds
    # the correlated total's 97.7th percentile under rho < 1
    assert sk["lanesP977"] > sk["totalP977"]


def test_sankey_wbs_column_groups_lanes(tmp_path):
    """A WBS column merges specs into one lane whose draws are summed
    before taking the percentile — within-lane correlation is exact, so
    the group 2-sigma is below the sum of its members' 2-sigmas."""
    pytest.importorskip("numpy")
    costs = ("Spec,WAG,Uncertainty,WBS\n"
             "SPEC-WELD-001,25000,+30%/-10%,1.0 Structure\n"
             "SPEC-MACH-002,12000,20%,1.0 Structure\n")
    page = _mc_build(tmp_path, costs, argv_extra=("--mc",))
    d = _dash_data(page)
    sk = d["mc"]["sankey"]
    assert sk["grouped"] is True
    assert len(sk["lanes"]) == 1
    lane = sk["lanes"][0]
    assert lane["wbs"] == "1.0 Structure" and lane["specs"] == 2
    assert lane["best"] == 37000.0   # WAG-only table: Best = WAG
    # one lane holding every spec: its sum IS the total
    assert lane["p977"] == pytest.approx(sk["totalP977"], rel=1e-9)
    # blank WBS cells fall back to per-spec lanes
    costs2 = costs.replace(",1.0 Structure\n", ",\n", 1)
    page2 = _mc_build(tmp_path, costs2, argv_extra=("--mc",))
    lanes2 = _dash_data(page2)["mc"]["sankey"]["lanes"]
    assert sorted(r["wbs"] for r in lanes2) == \
        ["1.0 Structure", "SPEC-WELD-001"]


def test_sankey_chart_and_exports(tmp_path):
    """The sankey chart joins the chart set: ribbons as an area layer
    with per-lane detail, direct labels, and the mc_charts exports."""
    pytest.importorskip("numpy")
    pytest.importorskip("altair")
    pytest.importorskip("vl_convert")
    page = _mc_build(tmp_path, COSTS_MC, argv_extra=("--mc",))
    spec = _dash_data(page)["mc"]["charts"]["sankey"]
    marks = [(l.get("mark") or {}).get("type") for l in spec["layer"]]
    assert marks.count("area") == 1 and marks.count("text") == 4
    assert "mc-sankey" in page
    for ext in ("vl.json", "svg", "png"):
        assert (tmp_path / "mc_charts" / f"sankey.{ext}").exists()


def test_no_mc_no_sankey(tmp_path):
    """Feature off -> no sankey block anywhere (the mc block itself is
    absent; this documents that the sankey rides inside it)."""
    page = _mc_build(tmp_path, COSTS_MC)
    assert "mc" not in _dash_data(page)


# ------------------------------------------- dashboard Uncertainty column

def test_uncertainty_column_resolved_for_dashboard(tmp_path):
    """The rollup names the resolved uncertainty column so the dashboard
    can show a per-spec Uncertainty column — with --mc (sigma dollars
    from mc.specs) and without (the raw cell)."""
    pytest.importorskip("numpy")
    page = _mc_build(tmp_path, COSTS_MC, argv_extra=("--mc",))
    d = _dash_data(page)
    assert d["uncertaintyCol"] == "Uncertainty"
    assert {s["spec"]: s["uncertainty"] for s in d["mc"]["specs"]} == \
        {"SPEC-WELD-001": "+30%/-10%", "SPEC-MACH-002": "20%"}
    # plain build: column name still resolved, raw cells reachable
    page2 = _mc_build(tmp_path, COSTS_MC)
    d2 = _dash_data(page2)
    assert d2["uncertaintyCol"] == "Uncertainty" and "mc" not in d2
    extras = {s["name"]: (s.get("cost") or {}).get("extra", {})
              for s in d2["specs"]}
    assert extras["SPEC-WELD-001"]["Uncertainty"] == "+30%/-10%"


def test_uncertainty_column_absent_without_source(tmp_path):
    """No Uncertainty column in the costs table and no MC -> the page
    carries an empty column name (the header removes itself client-side)."""
    page = _mc_build(tmp_path, "Spec,WAG\nSPEC-WELD-001,25000\n")
    assert _dash_data(page)["uncertaintyCol"] == ""


def test_uncertainty_tooltip_sigma_dollars_match_the_cells(tmp_path):
    """The hover calculation behind the Uncertainty column: the serialized
    per-spec sigmas are parse_uncertainty(cell, Best) in dollars —
    +30%/-10% of Best $18,500 (its ROM beats its WAG) gives
    sigma_plus 5,550 / sigma_minus 1,850, and 20% of $12,000 gives
    ±2,400 — and the raw cell the column displays rides along."""
    pytest.importorskip("numpy")
    page = _mc_build(tmp_path, COSTS_MC, argv_extra=("--mc",))
    s = {x["spec"]: x for x in _dash_data(page)["mc"]["specs"]}
    weld, mach = s["SPEC-WELD-001"], s["SPEC-MACH-002"]
    assert weld["best"] == 18500.0
    assert weld["sigmaPlus"] == pytest.approx(0.30 * 18500.0)   # 5,550
    assert weld["sigmaMinus"] == pytest.approx(0.10 * 18500.0)  # 1,850
    assert weld["uncertainty"] == "+30%/-10%"
    assert mach["best"] == 12000.0
    assert mach["sigmaPlus"] == mach["sigmaMinus"] == \
        pytest.approx(0.20 * 12000.0)                           # ±2,400
    # cross-check against the parser itself, same contract the page shows
    from bomgen import mc as mc_mod
    assert mc_mod.parse_uncertainty("+30%/-10%", 18500.0) == \
        (pytest.approx(1850.0), pytest.approx(5550.0))
