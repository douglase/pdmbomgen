# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 E Douglas, University of Arizona and contributors
"""Tests for the spend timeline (D17): Due/Issue columns, the cumulative
cost-vs-time rollup and chart, and the GitLab issue-date sync script."""
import csv
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))
import bomgen  # noqa: E402
import sync_issue_dates  # noqa: E402

BOM = ("Level,Qty,Number,Name\n"
       "1,1,NCC-FA010.SLDASM,Weldment\n"
       "2,3,NCC-FP030.SLDPRT,Bracket\n"
       "3,1,NCC-FP031.SLDPRT,Shim\n")
SPECS = ("File,Spec\n"
         "NCC-FA010.SLDASM,SPEC-WELD-001\n"
         "NCC-FP030.SLDPRT,SPEC-MACH-002\n"
         "NCC-FP031.SLDPRT,SPEC-HDWE-003\n")


def _build(tmp_path, costs, argv_extra=()):
    (tmp_path / "bom.csv").write_text(BOM, encoding="utf-8")
    (tmp_path / "specs.csv").write_text(SPECS, encoding="utf-8")
    (tmp_path / "costs.csv").write_text(costs, encoding="utf-8")
    cfgf = tmp_path / "cfg.toml"
    cfgf.write_text('[columns]\nspecs = "Specs"\n[budget]\n'
                    'specs_file = "specs.csv"\ncosts_file = "costs.csv"\n',
                    encoding="utf-8")
    rc = bomgen.main([str(tmp_path / "bom.csv"), "-c", str(cfgf),
                      "--dashboard", str(tmp_path / "dash.html"),
                      "--budget", str(tmp_path / "budget.xlsx"),
                      "--quiet", *argv_extra])
    assert rc == 0
    return (tmp_path / "dash.html").read_text(encoding="utf-8")


def _data(page):
    start = page.index("const DATA = ") + len("const DATA = ")
    return json.loads(page[start:page.index(";\n", start)])


# ------------------------------------------------------------- date parser

@pytest.mark.parametrize("cell,expect", [
    ("1971-06-15", "1971-06-15"),
    ("6/15/1971", "1971-06-15"),      # US Excel default
    ("06/15/71", "1971-06-15"),
    (" 2026-12-01 ", "2026-12-01"),
    ("15.6.1971", None),
    ("June 15", None),
    ("tbd", None),
])
def test_parse_due_forms(cell, expect):
    assert bomgen._parse_due(cell) == expect


# ----------------------------------------------------------------- rollup

TL_COSTS = ("Spec,WAG,Issue,Due\n"
            "SPEC-WELD-001,20000,https://gitlab.example.edu/g/p/-/issues/1,"
            "2026-03-01\n"
            "SPEC-MACH-002,5000,https://gitlab.example.edu/g/p/-/issues/2,"
            "2026-01-15\n"
            "SPEC-HDWE-003,1000,,\n")


def test_timeline_rollup_order_and_cumsum(tmp_path):
    page = _build(tmp_path, TL_COSTS)
    tl = _data(page)["timeline"]
    assert [p["spec"] for p in tl["points"]] == \
        ["SPEC-MACH-002", "SPEC-WELD-001"]   # due-date order, not name order
    assert [p["cum"] for p in tl["points"]] == [5000.0, 25000.0]
    assert tl["points"][0]["issue"].endswith("/issues/2")
    assert tl["undatedBest"] == 1000.0
    assert tl["undatedSpecs"] == ["SPEC-HDWE-003"]
    # section, table and chart land on the page; bundle inlined without --mc
    assert "tlsec" in page and "vegaEmbed" in page
    assert tl.get("chart") is not None


def test_bad_due_date_warns_v22(tmp_path):
    costs = ("Spec,WAG,Due\n"
             "SPEC-WELD-001,20000,sometime in spring\n"
             "SPEC-MACH-002,5000,2026-01-15\n")
    page = _build(tmp_path, costs)
    from tests.test_mc import _warnbox
    wb_ = _warnbox(page)
    assert "V22:" in wb_ and "sometime in spring" in wb_
    tl = _data(page)["timeline"]
    assert [p["spec"] for p in tl["points"]] == ["SPEC-MACH-002"]
    assert "SPEC-WELD-001" in tl["undatedSpecs"]


def test_no_dates_no_timeline(tmp_path):
    costs = "Spec,WAG\nSPEC-WELD-001,20000\n"
    page = _build(tmp_path, costs)
    assert _data(page)["timeline"] is None
    assert "tlsec" not in page


def test_timeline_chart_file_written(tmp_path):
    pytest.importorskip("altair")
    pytest.importorskip("vl_convert")
    _build(tmp_path, TL_COSTS)
    f = tmp_path / "mc_charts" / "timeline.vl.json"
    assert f.exists()
    spec = json.loads(f.read_text(encoding="utf-8"))
    marks = [(l.get("mark") or {}).get("type") if isinstance(l.get("mark"), dict)
             else l.get("mark") for l in spec["layer"]]
    assert "line" in marks and "point" in marks
    assert (tmp_path / "mc_charts" / "timeline.png").stat().st_size > 0


def test_issue_link_hyperlinked_in_workbook(tmp_path):
    _build(tmp_path, TL_COSTS)
    import openpyxl
    bs = openpyxl.load_workbook(tmp_path / "budget.xlsx")["Budget"]
    headers = [c.value for c in bs[6]]
    icol = headers.index("Issue") + 1
    cells = [bs.cell(row=r, column=icol) for r in range(7, 10)]
    linked = [c for c in cells if c.hyperlink]
    assert linked and linked[0].hyperlink.target.startswith(
        "https://gitlab.example.edu/")


# -------------------------------------------------------------- sync script

@pytest.mark.parametrize("link,expect", [
    ("https://gitlab.example.edu/group/proj/-/issues/42",
     "https://gitlab.example.edu/api/v4/projects/group%2Fproj/issues/42"),
    ("https://gitlab.example.edu/g/sub/proj/-/issues/7/",
     "https://gitlab.example.edu/api/v4/projects/g%2Fsub%2Fproj/issues/7"),
    ("https://github.com/owner/repo/issues/5", None),
    ("not a url", None),
])
def test_issue_api_url(link, expect):
    assert sync_issue_dates.issue_api_url(link) == expect


def _costs_file(tmp_path, rows):
    p = tmp_path / "costs.csv"
    with open(p, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    return p


def test_sync_updates_and_preserves(tmp_path, monkeypatch):
    p = _costs_file(tmp_path, [
        {"Spec": "A", "WAG": "1", "Issue":
         "https://gitlab.example.edu/g/p/-/issues/1", "Due": ""},
        {"Spec": "B", "WAG": "2", "Issue":
         "https://gitlab.example.edu/g/p/-/issues/2", "Due": "2026-01-01"},
        {"Spec": "C", "WAG": "3", "Issue": "", "Due": "2026-06-01"},
    ])
    due = {"1": "2026-03-15", "2": None}  # issue 2 has no due date set

    def fake(link, token=""):
        return due[link.rstrip("/").rsplit("/", 1)[-1]]
    monkeypatch.setattr(sync_issue_dates, "fetch_due_date", fake)
    assert sync_issue_dates.sync(str(p)) == 0
    rows = list(csv.DictReader(open(p, encoding="utf-8")))
    assert rows[0]["Due"] == "2026-03-15"   # polled from the issue
    assert rows[1]["Due"] == "2026-01-01"   # no issue due date: hand value kept
    assert rows[2]["Due"] == "2026-06-01"   # no issue link: untouched


def test_sync_adds_due_column_and_strict(tmp_path, monkeypatch):
    p = _costs_file(tmp_path, [
        {"Spec": "A", "WAG": "1", "Issue":
         "https://gitlab.example.edu/g/p/-/issues/1"},
    ])

    def boom(link, token=""):
        raise OSError("connection refused")
    monkeypatch.setattr(sync_issue_dates, "fetch_due_date", boom)
    assert sync_issue_dates.sync(str(p)) == 0            # resilient default
    assert sync_issue_dates.sync(str(p), strict=True) == 1
    monkeypatch.setattr(sync_issue_dates, "fetch_due_date",
                        lambda link, token="": "2026-02-02")
    assert sync_issue_dates.sync(str(p)) == 0
    rows = list(csv.DictReader(open(p, encoding="utf-8")))
    assert rows[0]["Due"] == "2026-02-02"   # Due column added on first sync


def test_sync_without_issue_column_is_noop(tmp_path):
    p = _costs_file(tmp_path, [{"Spec": "A", "WAG": "1"}])
    before = p.read_text(encoding="utf-8")
    assert sync_issue_dates.sync(str(p)) == 0
    assert p.read_text(encoding="utf-8") == before


# --------------------------------------------- MC uncertainty envelope (D18)

ENV_COSTS = ("Spec,WAG,Uncertainty,Due\n"
             "SPEC-WELD-001,20000,20%,2026-03-01\n"
             "SPEC-MACH-002,5000,+30%/-10%,2026-01-15\n"
             "SPEC-HDWE-003,1000,10%,2026-05-01\n")


def test_envelope_matches_total_when_all_dated(tmp_path):
    """Every costed spec dated -> the last step's percentiles equal the
    total S-curve's (same correlated draws, only the summation order can
    differ in float rounding)."""
    pytest.importorskip("numpy")
    page = _build(tmp_path, ENV_COSTS, argv_extra=("--mc",))
    d = _data(page)
    pts = d["timeline"]["points"]
    assert [sorted(k for k in p if k.startswith("p")) for p in pts] == \
        [["p16", "p50", "p84"]] * 3
    for key in ("p16", "p50", "p84"):
        assert pts[-1][key] == pytest.approx(d["mc"]["total"][key], rel=1e-9)
    # the band is monotone step to step (costs are nonnegative)
    assert pts[0]["p84"] <= pts[1]["p84"] <= pts[2]["p84"]


def test_envelope_excludes_undated(tmp_path):
    """An undated-but-costed spec stays outside the band, exactly as it
    is outside the Best step line."""
    pytest.importorskip("numpy")
    costs = ("Spec,WAG,Uncertainty,Due\n"
             "SPEC-WELD-001,20000,20%,2026-03-01\n"
             "SPEC-MACH-002,5000,+30%/-10%,2026-01-15\n"
             "SPEC-HDWE-003,1000,10%,\n")
    page = _build(tmp_path, costs, argv_extra=("--mc",))
    d = _data(page)
    pts = d["timeline"]["points"]
    assert len(pts) == 2 and all("p16" in p for p in pts)
    assert pts[-1]["p84"] < d["mc"]["total"]["p84"]


def test_envelope_zero_width_for_exact_specs(tmp_path):
    """No uncertainty anywhere -> every spec is exact (sigma 0), so the
    band collapses onto the Best step line."""
    pytest.importorskip("numpy")
    page = _build(tmp_path, TL_COSTS, argv_extra=("--mc",))
    pts = _data(page)["timeline"]["points"]
    for p in pts:
        assert p["p16"] == p["p50"] == p["p84"] == pytest.approx(p["cum"])


def test_no_mc_no_envelope(tmp_path):
    """Without --mc the timeline is unchanged: no percentile fields on
    the points (the dashboard script keys the envelope columns off
    them), and no band layer in the chart."""
    page = _build(tmp_path, ENV_COSTS)
    tl = _data(page)["timeline"]
    assert all("p16" not in p for p in tl["points"])
    if tl.get("chart"):
        assert not any((l.get("mark") or {}).get("type") == "area"
                       for l in tl["chart"]["layer"]
                       if isinstance(l.get("mark"), dict))


def test_envelope_band_in_chart_spec(tmp_path):
    """With the envelope the chart gains a step-after area layer and the
    subtitle names the band."""
    pytest.importorskip("numpy")
    pytest.importorskip("altair")
    pytest.importorskip("vl_convert")
    page = _build(tmp_path, ENV_COSTS, argv_extra=("--mc",))
    spec = _data(page)["timeline"]["chart"]
    marks = [(l.get("mark") or {}).get("type") if isinstance(l.get("mark"), dict)
             else l.get("mark") for l in spec["layer"]]
    assert "area" in marks and "line" in marks
    area = spec["layer"][marks.index("area")]
    assert area["mark"]["interpolate"] == "step-after"
    assert any("band: ±1σ" in s for s in spec["title"]["subtitle"]) \
        if isinstance(spec["title"]["subtitle"], list) \
        else "band: ±1σ" in spec["title"]["subtitle"]
