#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 E Douglas, University of Arizona and contributors
# Assemble the docsify guide into OUTDIR/guide/: the docsify shell and its
# vendored assets (no CDN — see docsify/index.html), plus a copy of the
# repository's Markdown documentation and its figures, which stay the
# canonical sources. Called by both CI configs after the BOM site build.
#
# Usage: scripts/build_docsify.sh OUTDIR
set -euo pipefail

outdir=${1:?"usage: build_docsify.sh OUTDIR"}
guide="$outdir/guide"

# A fresh guide/ each time: without this, re-running copies vendor/
# into the existing guide/vendor/ instead of over it.
rm -rf "$guide"
mkdir -p "$guide/docs"
cp docsify/index.html docsify/home.md docsify/_sidebar.md "$guide/"
cp -r docsify/vendor "$guide/vendor"
cp README.md BUDGET_GUIDE.md BUDGET_TUTORIAL.md PAGES_SETUP.md \
   BUDGET_PLAN.md MATERIALS_DB_PLAN.md BOMGEN_DESIGN.md \
   LICENSE-NOTES.md LICENSE "$guide/"
cp -r docs/images "$guide/docs/images"
echo "docsify guide assembled in $guide/"
