#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 E Douglas, University of Arizona and contributors
"""Populate the costs table's Due column from linked GitLab issues (D17).

Runs in the budget repository's CI before bomgen (see the template's
.gitlab-ci.yml), keeping bomgen itself network-free: this script does the
one GitLab API call per linked issue and rewrites costs.csv in the build
workspace, so the dashboard's spend timeline always reflects the issues'
current due dates. Run it locally and commit the result whenever you want
the dates pinned in git as well.

Usage:
    python scripts/sync_issue_dates.py costs.csv [--issue-column Issue]
        [--due-column Due] [--strict]

Authentication (for private projects): set GITLAB_ISSUE_TOKEN to a token
with read_api scope (a project or group access token works); sent as
PRIVATE-TOKEN. Public projects need none. Rows whose Issue cell is empty
or not a GitLab issue URL are left untouched; an issue with no due date
leaves the Due cell as it was (so a hand-entered date survives).
Individual lookup failures warn and continue; --strict exits non-zero on
any failure instead. Standard library only.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import urllib.error
import urllib.request
from urllib.parse import quote

ISSUE_RE = re.compile(
    r"^(?P<base>https?://[^/]+)/(?P<project>.+?)/-/issues/(?P<iid>\d+)/?$")


def issue_api_url(link: str) -> str | None:
    """Map a GitLab issue web URL to its REST API endpoint, or None when
    the link is not a GitLab issue URL."""
    m = ISSUE_RE.match(link.strip())
    if not m:
        return None
    return (f"{m.group('base')}/api/v4/projects/"
            f"{quote(m.group('project'), safe='')}/issues/{m.group('iid')}")


def fetch_due_date(link: str, token: str = "") -> str | None:
    """The issue's due date (ISO YYYY-MM-DD) or None when it has none.
    Raises urllib.error.URLError/HTTPError on lookup failure."""
    api = issue_api_url(link)
    if api is None:
        raise ValueError(f"not a GitLab issue URL: {link!r}")
    req = urllib.request.Request(api)
    if token:
        req.add_header("PRIVATE-TOKEN", token)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp).get("due_date")


def sync(path: str, issue_col: str = "Issue", due_col: str = "Due",
         token: str = "", strict: bool = False) -> int:
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
        if not rows:
            print(f"{path}: no rows; nothing to do")
            return 0
        header = list(rows[0].keys())

    def col(name):
        key = name.strip().casefold()
        return next((h for h in header if h.strip().casefold() == key), None)

    icol = col(issue_col)
    if icol is None:
        print(f"{path}: no '{issue_col}' column; nothing to sync")
        return 0
    dcol = col(due_col)
    if dcol is None:  # first sync adds the Due column
        dcol = due_col
        header.append(dcol)
        for r in rows:
            r[dcol] = ""

    updated = failures = 0
    for r in rows:
        link = (r.get(icol) or "").strip()
        if not link:
            continue
        try:
            due = fetch_due_date(link, token)
        except (urllib.error.URLError, ValueError, OSError) as err:
            print(f"warning: {r.get('Spec', '?')}: {link}: {err}",
                  file=sys.stderr)
            failures += 1
            continue
        if due and due != (r.get(dcol) or "").strip():
            print(f"{r.get('Spec', '?')}: {due_col} "
                  f"{(r.get(dcol) or '(blank)').strip() or '(blank)'} "
                  f"-> {due}")
            r[dcol] = due
            updated += 1

    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=header)
        w.writeheader()
        w.writerows(rows)
    print(f"{path}: {updated} due date(s) updated, {failures} lookup "
          f"failure(s)")
    return 1 if (strict and failures) else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("costs", help="path to costs.csv")
    ap.add_argument("--issue-column", default="Issue")
    ap.add_argument("--due-column", default="Due")
    ap.add_argument("--strict", action="store_true",
                    help="exit non-zero if any issue lookup fails")
    a = ap.parse_args(argv)
    return sync(a.costs, a.issue_column, a.due_column,
                os.environ.get("GITLAB_ISSUE_TOKEN", ""), a.strict)


if __name__ == "__main__":
    sys.exit(main())
