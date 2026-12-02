# Carruthers FUVC mockup budget
_A complete, self-contained demo of the budget pipeline, themed on the first telescope ever operated on another world._

George Carruthers of the Naval Research Laboratory built the
**Far Ultraviolet Camera/Spectrograph**: an electrographic Schmidt
camera and objective-grating spectrograph that Apollo 16 carried to the
Moon in April 1972 and operated from the surface — the first
astronomical observatory on another world. Its potassium bromide
photocathode saw far-ultraviolet light invisible from the ground,
imaging Earth's geocorona and recording ultraviolet spectra.

> [!Important]
> The structure is inspired by the real instrument; **every dollar
> figure, mass, and part number here is illustrative, not historical.**
> Use this folder as a worked example of the budget pipeline, not as a
> reference about the instrument.

## The pieces

| File | Demonstrates |
|---|---|
| [`fuvc_pdmout.csv`](fuvc_pdmout.csv) | A PDM-style BOM export — note it has **no specs column** |
| [`specs.csv`](specs.csv) | Table-driven category assignment, subtree coverage, and one planned-ahead part (`FUVC-DC001`) that isn't in the CAD yet |
| [`costs.csv`](costs.csv) | WAG/ROM/Quote maturity, the main uncertainty forms (symmetric and asymmetric, percent and absolute), WBS grouping, ECCN classification, GitLab issue links with due dates, and the export-control passthrough columns |
| [`bomgen.toml`](bomgen.toml) | A complete project configuration with the Monte Carlo on |

## Build it

```sh
pip install "pdmbomgen[mc] @ git+https://github.com/douglase/pdmbomgen.git@main"
cd examples/carruthers
bomgen fuvc_pdmout.csv --both --budget --dashboard -o site
# open site/fuvc_pdmout_Dashboard.html
```

What to look for on the dashboard: the median-±1σ headline with P70 in
its summary line, the S-curve with its P70 guide, the variance drivers
(the electrographic detector's +75%/−40% WAG carries 81% of the total
variance — exactly the insight the chart exists to surface), the
baseline→2σ Sankey by WBS element, the spend timeline with its ±1σ
envelope stepped at each GitLab-issue due date, the "spec doc ↗" links,
and the blue box reporting the planned dust cover that hasn't reached
the CAD export yet. On the BOM page, the ECCN column marks the detector
subtree `6A002.a`, each value linked to its Commerce Control List
entry.
