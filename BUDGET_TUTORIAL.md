# Updating the budget and spec sheets
_A step-by-step tutorial for budget administrators. Excel and a web
browser are all you need — no programming tools._

**Who this is for:** the person who maintains the project's hardware
budget — assigning parts to purchase categories, entering cost
estimates, and keeping the export-control columns current.

**Time:** about 10 minutes the first time, about 2 minutes after that.

---

## The big picture

You maintain **two small spreadsheets** in the project's budget
repository on GitLab:

| File | What it holds | One row means |
|---|---|---|
| `specs.csv` | Which purchase category each part belongs to | "this CAD file is bought under this category" |
| `costs.csv` | What each category costs | "this category costs about this much" |

Every time you save a change, the website — the budget dashboard, the
downloadable Excel workbook, and the charts — **rebuilds itself
automatically** from these two files within a few minutes.

> [!Important]
> These two files are the budget of record. The Excel workbook you can
> download from the dashboard is a *report generated from them* — numbers
> typed into that workbook are not saved anywhere. Make your edits in
> `costs.csv` and `specs.csv`, nowhere else.

---

## What you need

1. A GitLab account with access to the budget repository
   (ask the project lead for the link — bookmark it).
2. Microsoft Excel (or LibreOffice, or Google Sheets — anything that
   opens CSV files).
3. The dashboard link (also worth bookmarking) — this is where you'll
   see your changes appear.

---

## Step 1: Download the sheet

1. Open the budget repository page in your browser.
2. Click the file you want to change — `costs.csv` or `specs.csv`.
3. Click the **Download** button (the arrow icon near the top right of
   the file view). GitLab's reference for working with repository
   files: [File management](https://docs.gitlab.com/user/project/repository/files/).
4. The file lands in your Downloads folder.

**NOTE:** for a one-cell fix you can skip Excel entirely: click
**Edit → Edit single file** instead, change the text right in the
browser, and jump to Step 5
(GitLab docs: [Web editor](https://docs.gitlab.com/user/project/repository/web_editor/)).

---

## Step 2: Open it in Excel

Double-click the downloaded file; it opens in Excel like any
spreadsheet.

A `.csv` file is just a spreadsheet saved as plain text — one row per
line, commas between columns. Excel reads and writes it happily. The
only thing to remember comes in Step 4: **save it back as CSV, not as
an Excel workbook.**

---

## Step 3a: Editing specs.csv — assigning parts to categories

Each row maps one CAD file name to one purchase category ("spec"):

| File | Spec | Note |
|---|---|---|
| NCC-FA004.SLDASM | RFQ-WELD-001 | injector mount weldment |
| NCC-FP005.SLDPRT | RFQ-MACH-001 | |

- **To assign a part:** add a row with the exact file name (copy it
  from the BOM page to avoid typos) and the category name.
- **Assemblies cover everything inside them.** Assign one weldment
  assembly and all of its piece parts are covered — you do not list
  them individually. A few rows can cover hundreds of parts.
- **It's fine to plan ahead.** You may list a part that isn't in the
  CAD export yet; the website will show it in a blue
  "not in this BOM yet" box until the part appears.

---

## Step 3b: Editing costs.csv — the money

Each row prices one category. Three estimate columns, in order of
increasing confidence:

| Column | Business meaning |
|---|---|
| **WAG** | A first guess, before any quotes ("wild guess") |
| **ROM** | A rough order of magnitude — a budgetary quote or informed estimate |
| **Quote** | A real vendor quote in hand |

Fill in whichever you have; leave the rest blank. The reports always
use the **best available number: Quote if present, else ROM, else
WAG** — so as estimates mature, just fill in the next column. Dollar
signs and commas are fine (`$12,000` works).

The **Note** and **Vendor** columns are yours for context ("ROM from
vendor letter June 2026"). The export-control columns (Hardware,
Technology, Software, …) pass straight through to the budget workbook
for the review — plain text, write what the reviewer needs.
Two of the optional columns do extra work:
**WBS** groups categories into budget lines for the cost-growth chart,
and **ECCN** stamps the export classification onto every part the
category covers, linked to its official definition.

**NOTE:** if your project uses the **Issue** column, paste each
category's GitLab issue link there and leave **Due** alone — the
pipeline fills in the date from the issue's due date automatically,
and the dashboard draws a cumulative cost-over-time chart from it.

---

## Step 3c: The Uncertainty column — how sure are you?

This column powers the risk analysis (the S-curve and the P50/P70
numbers on the dashboard). Plain-language convention: your Best number
is the **middle of the road** — half the time the real cost comes in
higher. The uncertainty says how wide the road is.

| You type | It means |
|---|---|
| `20%` | could land about 20% above or below |
| `+30%/-10%` | more room above than below (costs usually skew high) |
| `+/-5000` | plus or minus $5,000 |
| `0%` | exact — a signed quote |
| *(blank)* | treated as exact, and the site will nag you (warning V18) |

**If in doubt, type `20%`.** Do **NOT** type words like `TBD` — the
site can't read them and will fall back to a default with a warning.

---

## Step 4: Save it the right way

1. **File → Save As.**
2. In the file-type dropdown choose **CSV UTF-8 (Comma delimited)
   (*.csv)**.
3. Keep the same file name (`costs.csv` or `specs.csv`).
4. Excel may warn that "some features might be lost" — that's fine,
   click **Use CSV**.

Do **NOT**:

- save as an Excel Workbook (`.xlsx`) — the website cannot read it;
- rename or delete the header row (row 1);
- rearrange it into a different layout — add or remove *rows* freely,
  and add new *columns* on the right if you need them.

---

## Step 5: Upload it back

1. Back on the repository page, open the same file and click
   **Replace** (on GitLab: the file view's **⋮ / Replace** button —
   GitLab docs: [File management](https://docs.gitlab.com/user/project/repository/files/)).
2. Choose your saved file.
3. In the **Commit message** box, write a one-line note about what you
   changed — this is the budget's audit trail, e.g.
   `ROM for RFQ-WELD-001 from Acme letter 11/28`.
4. Click **Replace file** / **Commit changes**.

That one note is gold later: the history page shows who changed which
number, when, and why — something a shared spreadsheet never tells you.

---

## Step 6: Watch it publish

- The site rebuilds automatically; under **Build → Pipelines** you can
  watch it run (a few minutes — GitLab docs:
  [CI/CD pipelines](https://docs.gitlab.com/ci/pipelines/)).
- When the pipeline shows a green check, refresh the dashboard — your
  numbers are live, and the Excel workbook download now contains them.
- Nothing happened after ~10 minutes? Ask whoever set up the
  repository to check the pipeline — you cannot break anything by
  uploading a spreadsheet; the worst case is a warning on the page.

---

## Step 7: Check your work on the dashboard

Three places tell you whether the budget is healthy:

- **The headline number** at the top is the budget total;
  *3/4 specs costed* in the line under it means one category
  still has no cost row.
- **The yellow warning box** lists anything the site couldn't use —
  each message names the row and what to do
  (e.g. "V16: spec has no entry in the costs file").
- **The blue "not in this BOM yet" box** lists rows that point at
  parts not in the CAD export yet — expected for early planning, worth
  pruning if the part is truly gone.

---

## Common mistakes (and their fixes)

| Symptom | Cause | Fix |
|---|---|---|
| Numbers didn't change on the site | Saved as `.xlsx`, or forgot Step 5 | Re-save as CSV UTF-8 and upload again |
| A category vanished from the budget | Header row edited or a `Spec` cell cleared | Restore the header / the cell |
| "V17: uncertainty cell unusable" | Typed `TBD`, `~20%`, or a stray word | Use a form from Step 3c |
| "V16: … no entry in the costs file" | New spec assigned but never priced | Add its row to `costs.csv`, even just a WAG |
| Part shows as "(unassigned)" | No spec covers it | Add a `specs.csv` row for it (or its parent assembly) |

---

## Where to learn more

- [`BUDGET_GUIDE.md`](BUDGET_GUIDE.md) — the full reference: every
  column, every warning code, and how the Monte Carlo works.
- The repository's README — how the whole pipeline fits together.
- Your project lead — for repository access and category naming
  conventions.

*You never need the command line, and you cannot break the published
site: every change is reviewable, attributable, and reversible.*
