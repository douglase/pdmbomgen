# Plan: spec-level financial budget — rollout and follow-ups
_What remains to do around the (implemented) decoupled cost model._

**Status: implemented in pdmbomgen** (decision D14; §5.4 and the §1.1
data-flow diagrams in `BOMGEN_DESIGN.md` record the architecture and
the owner decisions — spec-level costing, decoupled tables, a separate
GitLab budget repository as the primary cost model). This file tracks
only the rollout — standing up the budget repository and migrating real
data — and the deferred follow-ups.

## Rollout checklist (user side)

Repository setup (steps 1–2 and 5–6 of the list below) is specified
once, in `template-budget-repo/README.md` §"Set it up" — follow it
there; the steps here are the rollout-specific work around it:

1. Create the budget repository on GitLab from `template-budget-repo/`
   and work through its README's setup section (vault URL, tokens,
   weekly schedule, the `BUDGET_REPO_PROJECT` push trigger).
2. Populate `specs.csv` from the current assembly (start with the big
   quoted weldments/assemblies — a spec'd assembly covers its subtree,
   so a few rows cover many parts; the V10 unassigned count on the
   dashboard shows what's left).
3. Fill `costs.csv` with the current WAG/ROM/Quote state; the V16
   warnings and the dashboard's specs-costed count track coverage.
4. Retire per-part costing habits: numbers typed into a downloaded
   workbook persist only when copied back into `costs.csv`.

## Follow-ups (not yet built)

- **`--extract-costs filled.xlsx`** — read a hand-edited budget workbook
  and write the numbers back into `costs.csv`, closing the round trip if
  editing CSVs by hand proves tedious.
- **History for the budget repo** — `BUILD_HISTORY` is off there because a
  tag of the budget repo pins the cost model but not the vault clone;
  pinning the vault revision per tag (for example, a committed `vault.lock` with
  the SHA to clone) would make tagged budget snapshots fully reproducible.
- **Smartsheet handoff** — if copying Best totals by hand gets old, a tiny
  exporter (per-spec `Spec,Best` CSV already derivable from the rollup)
  could feed whatever import Smartsheet offers. Deliberately out of scope
  until the manual step actually hurts.
