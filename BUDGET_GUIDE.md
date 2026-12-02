# Build a budget by specification
_How to group a BOM into procurement categories, attach dollars and export-control facts, and publish the result._

This guide covers the spec and budget features of [pdmbomgen](README.md).
For the design rationale, see [`BOMGEN_DESIGN.md`](BOMGEN_DESIGN.md) §5.4 and decision D14.
Maintaining the sheets in Excel without any developer tools?
Start with the step-by-step [`BUDGET_TUTORIAL.md`](BUDGET_TUTORIAL.md) instead.

> [!Important]
> The two CSV tables below are the cost model of record.
> Numbers typed into a downloaded workbook persist only when copied back into `costs.csv` —
> every build regenerates the workbook.

## Quick start
_Two tables in, a dashboard and a workbook out._

```sh
# specs.csv : which category each CAD file belongs to
# costs.csv : what each category costs, plus anything else you track per category
bomgen vault/export.csv --dashboard --budget \
    --specs-csv specs.csv --costs-csv costs.csv
# -> <stem>_Dashboard.html + <stem>_Budget.xlsx
```

To avoid typing the flags every time, configure the paths once in `bomgen.toml`:

```toml
[budget]
specs_file = "specs.csv"   # paths are relative to this toml file
costs_file = "costs.csv"
```

In CI, setting `BUILD_DASHBOARD=1` makes `scripts/build_pages.sh` publish the dashboard
(as `dashboard.html`) and the workbook next to the BOM page.

-------

## Step 1: Assign specs in specs.csv
_Each row maps one CAD file to a category; the PDM export itself needs no specs column._

```text
File,Spec,Note
NCC-FA004.SLDASM,RFQ-WELD-001,injector mount weldment — one quote covers the subtree
NCC-FP005.SLDPRT,RFQ-MACH-001,
NCC-FP006.SLDPRT,RFQ-MACH-001,
92423A461_Screw.SLDPRT,RFQ-HDWE-001,COTS fastener buy
```

How assignment works:

- **An assembly's spec covers its whole subtree.**
  Assign a weldment assembly one row and every piece part under it is covered —
  you don't list them individually.
  A few rows can cover hundreds of parts:
  start with the big quoted assemblies and watch the dashboard's *unassigned* count drop.
- **Matching is by filename** against the export's `Number` column,
  ignoring case and extra whitespace.
  Ex.) `NCC-FA004.SLDASM`.
- **Parts that nothing covers** appear in the *(unassigned)* group (warning V10) —
  a visible budget gap, never a silent one.
- **Several rows for one file** make it multi-spec;
  the first row listed is the budget category (warning V11).
  A spec'd item inside another spec'd subtree is allowed but flagged
  (warning V12 — a possible double-counted cost).
- **Rows naming files that left the BOM** warn (V13), so the table can't silently go stale.
  If the export also has a specs column, the table wins on any conflict (warning V14).

**NOTE:** if you'd rather not keep a table,
put the reference in a column of the export itself and map it with `[columns] specs = "YourHeader"`
(several references per cell split on `[budget].spec_separator`; the first wins).
The demo site uses both at once:
its `Material Specification` column plus [`examples/NCC-1701_specs.csv`](examples/NCC-1701_specs.csv).

## Step 2: Cost specs in costs.csv
_Each row costs one spec; costing is per category, not per part._

A category gets one WAG/ROM/Quote set
(wild guess, rough order of magnitude, vendor quote).

```text
Spec,WAG,ROM,Quote,Note,Hardware,Technology,Software,Intent to Publish Research Product Design,Existing Publication,Rationale,Vendor
RFQ-WELD-001,25000,18500,,ROM from vendor letter 2026-06,EAR99,EAR99,,Yes,,structural weldment; no controlled technology,Starfleet Fabrication
RFQ-MACH-001,12000,,,WAG pending drawing release,EAR99,,,Yes,,machined from public drawings,TBD
RFQ-HDWE-001,,,1840.50,McMaster cart quote,EAR99,,,,doi:10.5555/ncc1701,catalog COTS fasteners,McMaster-Carr
```

How costing works:

- **Best = Quote, else ROM, else WAG.**
  Fill in whatever maturity you have.
  Ex.) the weldment above reports $18,500 — its ROM beats its WAG — until a quote lands.
- Values like `$12,000` parse;
  values that don't parse (such as `TBD`) warn (V15) and read as blank.
  Duplicate spec rows warn; the first wins.
- A spec with no row here warns (V16) and shows **uncosted** on the dashboard,
  so the *Budget (Best)* total is never quietly incomplete.
  A row naming a spec that no longer has parts also warns (V16).
- **Every column beyond `Spec,WAG,ROM,Quote,Note` passes through**
  to the workbook's Budget sheet, in file order.
  The templates ship the export-control review set —
  *Hardware*, *Technology*, *Software*, *Intent to Publish Research Product Design*,
  *Existing Publication*, *Rationale*, *Vendor* —
  but any column works:
  add `Lead Time` to the CSV and a Lead Time column appears, with no configuration change.
- **An `ECCN` column classifies the compiled BOM itself** (rename it with
  `[budget].eccn_column`). Each spec's ECCN stamps every BOM row the spec
  covers — a quoted assembly's pieces inherit the assembly's ECCN — and the
  BOM page and BOM workbook gain an ECCN column, searchable like any other.
  Rows with no covering spec, or whose spec has a blank cell, stay blank;
  the build log counts what was classified
  (`info: eccn: 17/18 BOM row(s) classified …`).
  Each ECCN links to its definition on the Commerce Control List —
  by default the eCFR's 15 CFR 774 Supplement No. 1
  (`https://www.ecfr.gov/current/title-15/…/part-774/appendix-…`,
  with a text fragment that scrolls to the entry) —
  on the BOM page, in the BOM workbook, and in the Budget sheet.
  Point `[links].eccn_url_template` (`{eccn}` placeholder) somewhere else,
  such as `https://www.bis.gov/regulations/ear/774`, or set it empty for
  plain text. NOTE: EAR99 designates items *not* on the CCL, so its link
  lands on the list without a matching entry.

-------

## Step 2b: Add uncertainties (optional)
_One more costs.csv column turns the budget into a cost-risk model._

Add an `Uncertainty` column to `costs.csv`
(install the extra once: `pip install "pdmbomgen[mc]"`,
then build with `--mc` or set `mc = true` under `[budget]`).

The convention, in plain words:
**Best is your median** — the 50/50 point, half the time it costs more.
**The uncertainty is 1σ**, the 16th and 84th percentiles:
`Best − σ₋` to `Best + σ₊` spans the middle two-thirds of outcomes.
These are standard uncertainties, not worst cases.
**If in doubt, write `20%`.**

| You write | Meaning (Best = $1,000) |
|---|---|
| `20%` or `±20%` or `+/-20%` | σ₋ = σ₊ = $200 |
| `$150` or `+/-150` | σ₋ = σ₊ = $150 (absolute dollars) |
| `+30%/-10%` | σ₊ = $300, σ₋ = $100 (costs skew high) |
| `+300/-100` | same, in dollars |
| `0%` | exact (a signed quote) |
| *(blank)* | `[budget].default_uncertainty`, or exact if none (warning V18) |

A `%` on either side of an asymmetric value makes both sides relative:
`+30/-10%` means `+30%/-10%`.
Dollar signs, commas, and spaces are fine; `TBD` or `~20%` are not —
unusable cells fall back to the default with warning V17,
and an absolute value under 1% of Best gets a "did you mean %?" hint.

## Step 2c: Schedule the spend (optional)
_Two more columns turn the budget into a cumulative cost-vs-time projection._

Add an `Issue` column linking each cost row to its GitLab procurement
issue, and a `Due` column with the date the spend lands:

```text
Spec,WAG,Issue,Due
RFQ-OPTICS-001,85000,https://gitlab.example.mil/nrl/fuvc/-/issues/1,1971-06-15
```

You don't maintain `Due` by hand when issues are linked:
`scripts/sync_issue_dates.py` polls each linked issue's **due date**
through the GitLab API and writes it into the column — the budget-repo
template runs it in CI before every build, so moving a date on the
issue board moves it on the dashboard at the next build. bomgen itself
never touches the network (the script is the only thing that does).
Rows without an issue link keep whatever date you type; dates parse as
`YYYY-MM-DD` (what the sync writes) or `M/D/YYYY` (what US Excel
saves), and anything else warns (V22) and leaves the spec undated.
For private projects, set a `GITLAB_ISSUE_TOKEN` CI/CD variable
(a project or group access token with `read_api`).

The dashboard then gains a **Spend timeline** section: a step chart of
cumulative Best in due-date order, a table with each spec's date,
amount, running total and issue link, and an "undated but costed" note
so unscheduled money can't hide. The chart also lands in
`mc_charts/timeline.{vl.json,svg,png}`.

When the Monte Carlo runs (`mc = true`), the step line gains a shaded
**±1σ envelope**: at each due date, the 16th–84th percentile of the
simulated running total, with P16/P84 columns in the table. The band
reuses the simulation's own correlated draws, so where every costed
spec is dated, the final step's percentiles match the total S-curve's
exactly. Two things to read correctly:

- The Best line can sit off-center in the band. The line sums per-spec
  medians, and with asymmetric uncertainties the median of a sum is not
  the sum of medians — the offset is accumulated skew, not an error.
- The band is **cost risk on a fixed schedule**. Due dates are treated
  as certain: it answers "what will the planned scope have cost by this
  date," not "when might the money actually go out."

![Cumulative cost versus time for the FUVC mockup budget](docs/images/mc_timeline.png)

## Step 2d: Group by WBS (optional)
_One column turns per-spec lanes into WBS elements._

Add a **WBS** column to costs.csv (rename it with
`[budget].wbs_column`) and give each spec its WBS element:

```text
Spec,WBS,WAG,Uncertainty
RFQ-OPTICS-001,1.1 Sensor,85000,+40%/-15%
RFQ-DETECTOR-001,1.1 Sensor,120000,+75%/-40%
RFQ-MECH-001,1.2 Structures & Mechanisms,18500,10%
```

With the Monte Carlo on, the dashboard adds a **cost-growth Sankey**:
each lane is one WBS element, its left edge the baseline (Best) cost
and its right edge its own 2σ (97.7th-percentile) cost, so risk growth
reads as the lane widening. A lane's 2σ comes from the percentile of
its specs' **summed draws** — within-lane correlation and $0 clipping
are exact, not added in quadrature. Blank WBS cells (or no column at
all) leave those specs as their own lanes.

NOTE: the right-hand column totals *more* than the correlated total's
2σ (the subtitle prints both). That's not a bug: holding every element
at its own 97.7th percentile is more conservative than holding the
total at its 97.7th percentile, because quantiles don't add.

![Baseline to 2-sigma cost growth by WBS element for the FUVC mockup budget](docs/images/mc_sankey.png)

## Read the Monte Carlo
_What the simulation adds to the dashboard and workbook._

bomgen draws correlated samples of every costed spec: your Best is the
median, your sigmas set each spec's spread, and the specs move together
rather than independently (which would understate total risk).
Negative draws clip at $0 (warning V19 when that distorts a spec), and
the seed is fixed, so CI builds reproduce exactly.
The statistical model and its citations — split-normal marginals, the
Gaussian copula with ρ = 0.3 — are specified once, in
[`BOMGEN_DESIGN.md`](BOMGEN_DESIGN.md) §5.4 and decision D15.

- **P50** — the median total; a budget at P50 overruns half the time.
- **P70** — NASA's budgeting confidence level; first in the summary line
  under the headline.
- **P84 / P16** — the ±1σ band, quoted astronomy-style:
  `$249,322 +$97,359/−$64,867`.
- **The S-curve** — cost vs confidence, P1 through P99; the dashed guide
  marks P70 and the vertical rule marks the point estimate (Σ Best).
- **Variance drivers** — each spec's share of the total variance
  (they sum to 100%): where reducing uncertainty buys the most.
- **The WBS Sankey** — baseline → 2σ cost per WBS element
  (see [Step 2d](#step-2d-group-by-wbs-optional)).

![Total cost S-curve for the FUVC mockup budget](docs/images/mc_scurve.png)
![Cost-risk drivers for the FUVC mockup budget](docs/images/mc_drivers.png)

The figures come from the complete worked example in
[`examples/carruthers/`](examples/carruthers/) — a mockup budget themed
on the Apollo 16 Far Ultraviolet Camera (its README has the history);
illustrative numbers, real pipeline: BOM export, specs table, costs
table exercising the main uncertainty forms, and configuration.

The dashboard's headline becomes the median with its +σ/−σ distances
stacked beside it, physics-result style, with P70 in the summary line
underneath; it also gains both charts
(rendered offline — the page stays self-contained, about 0.9 MB larger),
and the same numbers as an accessible table;
the workbook gains a static **Monte Carlo** sheet
(per-spec σ, percentiles, variance share, clipped %, and the S-curve
table); `mc_charts/` holds each chart as `.vl.json`, `.svg`, and `.png`
for reports and papers. In a notebook:

```python
from bomgen.mc_plots import scurve_chart
scurve_chart(rollup["mc"])   # displays inline in Jupyter
```



## What bomgen produces
_One interactive page for reading, one workbook for costing._

**Dashboard** (`--dashboard`, published as `dashboard.html`):

- A single headline figure — **Budget (Best)**, or the Monte Carlo
  median ±1σ when `mc` is on (total part quantity when no costs table
  is configured) — over a one-line summary:
  specs, RFQ line items, total part quantity, unassigned parts,
  specs costed n/m, and — on diffed builds — changed vs previous.
- One collapsible group per spec, with Cost (Best) on the row and an
  **Uncertainty** column beside it showing the cell as typed in the
  costs file (`+30%/-10%`); once the Monte Carlo ran, hovering a value
  shows the computed dollars (`1σ: +$90,000 / −$48,000 on Best
  $120,000`). Absent when there is neither a column nor an MC run.
  WAG/ROM/Quote, the note, and the passthrough fields appear in the hover tooltip.
  When `[links].spec_url_template` is set, each group links its controlled document ("spec doc ↗");
  `{spec}` in the template is URL-encoded.
  Ex.) `spec_url_template = "https://docs.example.edu/{spec}"`.
- A download button for the budget workbook, and a link back to the BOM page.

**Budget workbook** (`--budget`, `<stem>_Budget.xlsx`):

- The *Budget* sheet is the cost model:
  one row per spec with
  `Spec | Line Items | Total Qty | WAG | ROM | Quote | Best | Note | <your passthrough columns> | Spec Document`.
  The WAG/ROM/Quote cells are shaded and prefilled from `costs.csv`;
  Best and the TOTAL row are live formulas,
  so what-if numbers typed in Excel roll up immediately.
- The *Parts* sheet lists what each spec covers
  (spec, part number, name, configuration, COTS flag, rolled-up quantity, use count).
  Rows changed since the previous version are highlighted green.

## Read the warnings
_Every warning appears in the yellow banner at the top of every output and in the build log._

| ID | Meaning | What to do |
|---|---|---|
| V10 | Parts covered by no spec, or the specs column is missing | Add specs.csv rows (or map the column) |
| V11 | A file lists several specs | Nothing — the first listed is the budget category |
| V12 | A spec'd item sits inside another spec'd subtree | Check for double-counted cost |
| V13 | A specs.csv row matches no BOM file (planned ahead of CAD, or stale), or the specs file is missing | Nothing if the part is coming; otherwise delete the row (or fix the path) |
| V14 | specs.csv overrides the export's specs column | Nothing — the table is authoritative |
| V15 | A costs.csv row is a duplicate or holds an unparseable value | Fix the row |
| V16 | A spec is uncosted, a cost row matches no spec in the BOM yet, or the costs file is missing | Add or prune costs.csv rows |
| V17 | An Uncertainty cell is unusable, or an absolute σ is under 1% of Best | Fix the cell; the message shows the raw text, the default used, and a "did you mean %?" hint |
| V18 | A costed spec has no uncertainty and no default (treated as exact) | Add a cell, or set `[budget].default_uncertainty` |
| V19 | A spec's lower tail clips at $0 for more than 1% of draws | σ₋ is large relative to Best; check that uncertainty |
| V20 | Monte Carlo requested but numpy is missing, or ρ is outside [0, 1) | `pip install "pdmbomgen[mc]"`, or fix `mc_correlation` |
| V21 | Monte Carlo ran but the charts were skipped | `pip install "pdmbomgen[mc]"`; the tables are complete |
| V22 | A Due date is unreadable | Use `YYYY-MM-DD` or `M/D/YYYY`; the spec shows as undated until fixed |

**NOTE:** the build log also prints `info:` lines with the effective `spec_url_template`,
how many groups got linked, and the costed totals.
When something doesn't show up on the dashboard, read those lines first.

Rows that match no PDM element get more than a count:
the BOM page and the dashboard show a dedicated
**"Listed in the budget tables but not in this BOM"** box
naming every such spec assignment and costed spec —
your early-planning rows stay visible until the parts reach the PDM export.
The check runs whenever the tables are configured,
even on builds that produce only the BOM page.

## Choose where the files live
_In the vault repository for simplicity, or in a budget repository for separation._

- **Everything in the vault repository.**
  Commit `specs.csv` and `costs.csv` next to the export and point `[budget]` at them.
  This is the simplest layout;
  costs are visible to everyone with vault access.
- **A separate budget repository** (the primary-cost-model pattern).
  The tables, `bomgen.toml`, and CI live in their own GitLab repository,
  whose CI clones the vault repository for the BOM.
  Start from [`template-budget-repo/`](template-budget-repo/) —
  its README §"Set it up" is the single home for the setup mechanics
  (vault URL, tokens, schedules, the push trigger);
  the rollout checklist around it is in [`BUDGET_PLAN.md`](BUDGET_PLAN.md).
