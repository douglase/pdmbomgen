#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 E Douglas, University of Arizona and contributors
"""bomgen — SolidWorks PDM Professional CSV BOM -> human-readable Excel + HTML.

See BOMGEN_DESIGN.md. Single-module by design; deps: openpyxl (+ stdlib
tomllib). Installable (pyproject.toml at repo root) so downstream "vault"
repos can `pip install` it straight from this repo instead of vendoring
the file — see template-repo/ for the pattern (design decision D7).
"""
from __future__ import annotations

import argparse
import csv
import html
import json
import platform
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover (py<3.11)
    tomllib = None

__version__ = "0.1.0"

# --------------------------------------------------------------------------- config

DEFAULT_CONFIG = {
    "project": {
        "title_line": "BOM DRAFT",
        "project_box": "PROJECT NAME AND TITLE BOX",
        "system_name": "",
        "assembly_number": "TOP-LEVEL-00",
        "assembly_name": "Top Level Assembly",
        "assembly_description": "",
        "contact_name": "",
        "contact_info": "",
    },
    "columns": {
        "level": "Level",
        "qty": "Qty",
        "number": "Number",
        "name": "Name",
        "config": "Config",
        "rev": "Rev",
        "description": "Description",
        "found_in": "Found In",
        "cots": "COTS",
        "material": "Material",
        "specs": "Specs",
        "passthrough": [],
    },
    "rules": {
        "part_number_pattern": r"^([A-Za-z]+-[A-Za-z]{2}\d+)",
        "dash_source": "rev",  # reserved for O1
        "min_marker_columns": 5,
        "state_from_found_in": True,
    },
    "output": {"excel_font": "Aptos Narrow"},
    "links": {
        # URL template for linking each filename to a PDM web viewer.
        # Placeholders (either/both), URL-encoded on substitution:
        #   "{found_in}" -> the Found In vault path, local prefix stripped
        #                   (see found_in_strip) and backslashes -> "/".
        #   "{file}"     -> the SolidWorks filename, e.g. NCC-FA001.SLDASM.
        # Empty -> filenames are not linked.
        "file_url_template": "",
        # Local prefix removed from Found In before substituting {found_in},
        # e.g. "D:\\NRL_PDM" so the web URL base can supply the vault
        # root. A leading drive letter is dropped automatically regardless.
        "found_in_strip": "",
        # URL template for linking a spec document on the budget dashboard;
        # "{spec}" -> the (URL-encoded) spec reference. Empty -> no links.
        "spec_url_template": "",
        # URL template for linking each ECCN (D20) to its definition;
        # "{eccn}" -> the (URL-encoded) classification. The default is the
        # Commerce Control List (15 CFR 774 Supp. 1) on the eCFR, with a
        # text fragment that scrolls to the ECCN's entry in browsers that
        # support it. BIS's EAR page works too:
        #   https://www.bis.gov/regulations/ear/774
        # NOTE: EAR99 is a designation for items NOT on the CCL, so its
        # link lands on the list without a matching entry. Empty -> ECCNs
        # render as plain text.
        "eccn_url_template": (
            "https://www.ecfr.gov/current/title-15/subtitle-B/chapter-VII/"
            "subchapter-C/part-774/appendix-Supplement%20No.%201%20to%20"
            "Part%20774#:~:text={eccn}"),
    },
    "materials": {
        # Enrich rows with properties from a committed materials-database
        # export (the raw /export/raw-json dump: a JSON array of material
        # documents). Local file only — bomgen never touches the network.
        "enabled": False,
        "cache_file": "",              # path to the raw-json dump
        "properties": [],              # DB property keys to show as columns
        "show_units": True,            # "2700 kg/m3" vs bare "2700"
        "labels": {},                  # property_key -> column header override
    },
    "diff": {
        # Change-highlighting vs a previous version of the export
        # (--diff-against). Only columns that flow into the report are
        # compared (mapped + passthrough), so PDM churn like "Checked Out
        # By" never lights a row green; list report columns here to exclude
        # them from the comparison too.
        "ignore_columns": [],
    },
    "budget": {
        # Spec/RFQ budget rollup (--budget / --dashboard outputs). Parts are
        # flagged into procurement categories by the spec-document reference
        # in the column mapped by columns.specs; a cell may list several
        # separated by spec_separator (the first is the category used for
        # cost rollup). A spec'd node covers its whole subtree; leaf parts
        # under no spec are reported as unassigned.
        "spec_separator": ";",
        # Decoupled spec/cost tables (D14): committed CSVs joined to the BOM
        # at build time, so the PDM export never has to carry specs and the
        # cost model is version-controlled (typically in its own repo).
        # specs_file: "File,Spec[,Note]" — assigns specs by filename; several
        #   rows for one file = multi-spec (first listed wins, V11). Where a
        #   row conflicts with a spec carried in the export's specs column,
        #   the table wins (V14 warning).
        "specs_file": "",
        # costs_file: "Spec,WAG,ROM,Quote[,Note]" — spec-level dollars; any
        #   subset of the three estimates may be filled. Best = Quote, else
        #   ROM, else WAG. Prefills the budget workbook and puts totals on
        #   the dashboard.
        "costs_file": "",
        # Monte Carlo cost-risk rollup (D15; needs the optional [mc] extra:
        # pip install "pdmbomgen[mc]"). Best is the MEDIAN; the costs file's
        # uncertainty column holds 1-sigma (16th/84th-percentile)
        # uncertainties: "20%", "+/-15000", "+30%/-10%" (a % on either side
        # makes both relative to Best). Marginals are split-normal; specs
        # are coupled by a Gaussian copula with equicorrelation
        # mc_correlation — default 0.3, not 0, because ignoring correlation
        # understates total risk (Book's 20% default; Smart's 63% "robust
        # default", ICEAA 2014). mc_seed is fixed so CI builds reproduce.
        "mc": False,
        "mc_samples": 100_000,
        "mc_seed": 0,
        "mc_correlation": 0.3,
        "uncertainty_column": "Uncertainty",
        # default uncertainty for costed specs with a blank cell; "" means
        # no default (blank = exact, warned once as V18). E.g. "20%".
        "default_uncertainty": "",
        # Spend timeline (D17): a costs-table Issue column links each row to
        # its GitLab procurement issue, and a Due column (populated by
        # scripts/sync_issue_dates.py from each issue's due date, or by
        # hand) dates the spend. Dated rows feed the dashboard's cumulative
        # cost-vs-time chart; dates parse as YYYY-MM-DD or M/D/YYYY (V22 on
        # anything else). bomgen itself never polls GitLab — the sync script
        # runs in CI before the build, keeping the generator network-free.
        "issue_column": "Issue",
        "due_column": "Due",
        # WBS Sankey (D19): an optional costs-table column grouping specs
        # into WBS elements for the baseline -> 2-sigma Sankey diagram
        # rendered when the Monte Carlo runs. Specs with a blank cell (or
        # no such column) each form their own lane.
        "wbs_column": "WBS",
        # Export control (D20): an optional costs-table column holding each
        # spec's ECCN. When present, every BOM row covered by a spec
        # inherits its ECCN, and the compiled BOM page and BOM workbook
        # gain an ECCN column (subtree coverage, same rule as costing).
        "eccn_column": "ECCN",
    },
}


def load_config(path: Path | None) -> dict:
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))  # deep copy
    candidate = path or Path("bomgen.toml")
    if candidate.exists():
        if tomllib is None:
            sys.exit("bomgen: python >=3.11 required for TOML config")
        with open(candidate, "rb") as f:
            user = tomllib.load(f)
        for section, vals in user.items():
            cfg.setdefault(section, {}).update(vals)
        cfg["_config_path"] = str(candidate)
    elif path is not None:
        sys.exit(f"bomgen: config not found: {path}")
    return cfg


# --------------------------------------------------------------------------- model

@dataclass
class BomNode:
    path: str
    depth: int
    qty: int
    filename: str
    raw: dict
    parent: "BomNode | None" = None
    children: list = field(default_factory=list)
    qty_total: int = 1
    part_number: str = ""
    display_name: str = ""
    is_assembly: bool = False
    cots: str = ""
    state: str = ""
    file_url: str = ""
    material_props: dict = field(default_factory=dict)
    specs: list = field(default_factory=list)  # spec refs listed on this row
    spec: str = ""                             # primary (first) spec ref
    eccn: str = ""                             # from the covering spec (D20)
    diff: str = ""                             # ""|"changed"|"added" vs prev


class ValidationError(Exception):
    pass


def read_csv(path: Path) -> tuple[list[str], list[dict]]:
    last_err = None
    for enc in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            with open(path, encoding=enc, newline="") as f:
                rows = list(csv.DictReader(f))
            if not rows:
                sys.exit(f"bomgen: no data rows in {path}")
            return list(rows[0].keys()), rows
        except (UnicodeDecodeError, UnicodeError) as e:
            last_err = e
    sys.exit(f"bomgen: cannot decode {path}: {last_err}")


def read_xml(path: Path, cfg: dict, warnings: list[str]) -> tuple[list[str], list[dict]]:
    """Ingest a PDM Professional XML export (export-rule / ERP channel).

    Schema-tolerant (see design §2.5 / open item O2): PDM XML wraps data in
    <transactions><transaction><document><configuration><attribute name=.. value=../>.
    Hierarchy may arrive as (a) nested <document> elements under <references>,
    or (b) a dotted-level attribute matching columns.level. Output is
    normalized to CSV-shaped row dicts so build_tree() is shared unchanged.
    """
    import xml.etree.ElementTree as ET  # trusted-vault input; see README note
    col = cfg["columns"]
    try:
        xroot = ET.parse(path).getroot()
    except ET.ParseError as e:
        sys.exit(f"bomgen: XML parse error in {path}: {e}")

    def attrs_of(doc) -> dict:
        d = {}
        for conf in doc.findall("configuration"):
            if conf.get("name") and col["config"] not in d:
                d[col["config"]] = conf.get("name")
            for a in conf.findall("attribute"):
                d[a.get("name", "")] = a.get("value", "")
        # document-level id doubles as filename/number when no explicit attr
        d.setdefault(col["number"], doc.get("id", ""))
        return d

    rows: list[dict] = []
    transactions = xroot.findall(".//transaction") or [xroot]
    top_docs = [d for t in transactions for d in t.findall("document")]
    nested = any(d.find(".//references/document") is not None for d in top_docs)

    if nested:
        counters: dict[str, int] = {}

        def walk(doc, parent_path: str):
            counters[parent_path] = counters.get(parent_path, 0) + 1
            p = (f"{parent_path}.{counters[parent_path]}"
                 if parent_path else str(counters[parent_path]))
            row = attrs_of(doc)
            row[col["level"]] = p
            row.setdefault(col["qty"], doc.get("quantity", "1"))
            rows.append(row)
            refs = doc.find("references")
            if refs is not None:
                for child in refs.findall("document"):
                    # per-reference quantity may sit on the child element
                    walk(child, p)

        for d in top_docs:
            walk(d, "")
        warnings.append("XML: hierarchy from nested <references>; item numbers "
                        "synthesized in document order (O2: verify vs vault export)")
    else:
        for d in top_docs:
            row = attrs_of(d)
            row.setdefault(col["qty"], d.get("quantity", "1"))
            rows.append(row)
        if rows and col["level"] not in rows[0]:
            for i, r in enumerate(rows, 1):
                r[col["level"]] = str(i)
            warnings.append("XML: no level attribute found; treating as flat "
                            "single-level BOM (O2)")

    if not rows:
        sys.exit(f"bomgen: no <document> elements found in {path}")
    header = sorted({k for r in rows for k in r})
    return header, rows


# unresolved SolidWorks property expression, e.g. 'SW-Mass@.SLDPRT': the
# data-card variable is linked to a model property but the evaluated value
# was never cached (file not rebuilt/saved) — the cell is not a number.
SW_PROP_RE = re.compile(r"^SW-\w+@")


def scan_unresolved_props(rows: list[dict], warnings: list[str]) -> None:
    """V7: flag cells that export the raw SW property expression instead of
    its evaluated value. Grouped per column so the banner stays short."""
    hits: dict[str, tuple[int, str]] = {}
    for r in rows:
        for k, v in r.items():
            v = (v or "").strip() if isinstance(v, str) else ""
            if SW_PROP_RE.match(v):
                n, ex = hits.get(k, (0, v))
                hits[k] = (n + 1, ex)
    for k, (n, ex) in sorted(hits.items()):
        warnings.append(
            f"V7: column '{k}': {n} row(s) hold an unresolved SolidWorks "
            f"property expression (e.g. '{ex}'), not a value — rebuild and "
            "save those files in CAD so PDM exports the evaluated number")


def build_tree(header: list[str], rows: list[dict], cfg: dict,
               warnings: list[str]) -> BomNode:
    col = cfg["columns"]
    errors: list[str] = []
    scan_unresolved_props(rows, warnings)

    # V5 required columns
    for key in ("level", "qty", "number"):
        if col[key] not in header:
            errors.append(f"V5: required column '{col[key]}' missing from input")
    if col["cots"] not in header:
        warnings.append(
            f"V5: COTS column '{col['cots']}' not in input; COTS will be blank "
            "(per design D1 — add the variable in PDM or edit the CSV)")
    if errors:
        raise ValidationError("\n".join(errors))

    p = cfg["project"]
    root = BomNode(path="0", depth=0, qty=1, filename="", raw={},
                   is_assembly=True)
    root.part_number = p["assembly_number"]
    root.display_name = p["assembly_name"]
    root.raw = {"Description": p["assembly_description"]}
    index: dict[str, BomNode] = {"0": root}

    prev_depth = 0
    for i, row in enumerate(rows, start=2):  # 1-based incl. header
        path = (row.get(col["level"]) or "").strip()
        if not path:
            warnings.append(f"row {i}: empty Level; row skipped")
            continue
        if path in index:
            # V2/R1: Excel round-trips float-mangle dotted levels ("2.10"->"2.1").
            # Repair iff appending zeros to the last segment yields exactly the
            # next expected sibling number under the same parent.
            repaired = None
            head, _, last = path.rpartition(".")
            pp = head or "0"
            if head and pp in index and last.isdigit():
                expected = len(index[pp].children) + 1
                cand = last
                while len(cand) < 6:
                    cand += "0"
                    if int(cand) == expected:
                        repaired = f"{head}.{cand}"
                        break
                    if int(cand) > expected:
                        break
            if repaired and repaired not in index:
                warnings.append(
                    f"R1: row {i}: duplicate path '{path}' reinterpreted as "
                    f"'{repaired}' (Excel float-mangling; export direct from PDM to avoid)")
                path = repaired
            else:
                errors.append(f"V2: duplicate path '{path}' at row {i}")
                continue
        depth = path.count(".") + 1
        raw_number = row.get(col["number"]) or ""
        filename = raw_number.strip()

        # V3 indent cross-check
        lead = len(raw_number) - len(raw_number.lstrip(" "))
        if raw_number and lead and lead // 2 != depth - 1:
            warnings.append(
                f"V3: row {i} ('{path}'): indent {lead} spaces disagrees with depth {depth}")
        # V6 depth jump
        if depth > prev_depth + 1:
            warnings.append(f"V6: row {i} ('{path}'): depth jumps {prev_depth}->{depth}")
        prev_depth = depth

        # V4 qty
        qty_raw = (row.get(col["qty"]) or "").strip()
        try:
            qty = int(float(qty_raw))
            if qty <= 0:
                raise ValueError
        except ValueError:
            warnings.append(f"V4: row {i} ('{path}'): qty '{qty_raw}' invalid; using 1")
            qty = 1

        parent_path = path.rsplit(".", 1)[0] if "." in path else "0"
        parent = index.get(parent_path)
        if parent is None:
            errors.append(f"V1: row {i} ('{path}'): parent '{parent_path}' not found")
            continue

        node = BomNode(path=path, depth=depth, qty=qty, filename=filename,
                       raw=row, parent=parent)
        parent.children.append(node)
        index[path] = node

    if errors:
        raise ValidationError("\n".join(errors))
    return root


def _found_in_rest(found_in: str, strip: str) -> str:
    """Found In vault path -> URL path tail (backslashes -> "/", each segment
    URL-encoded). The leading drive letter is always dropped. Then:

    - `strip` set: remove that literal prefix (itself drive-tolerant), e.g.
      "D:\\Vault" or just "Vault".
    - `strip` empty (default): also drop the first folder — the vault root —
      matching any `<drive>:\\<Vault>\\…` path, since the URL base already
      ends in the vault name. E.g. "E:\\Obs_PDM\\STP\\ESC\\Flight" ->
      "STP/ESC/Flight".
    """
    def drop_drive(p: str) -> str:
        return re.sub(r"^[A-Za-z]:", "", p.strip().replace("\\", "/")).strip("/")

    fi = drop_drive(found_in or "")
    s = drop_drive(strip or "")
    if s:
        if fi.lower().startswith(s.lower()):
            fi = fi[len(s):].lstrip("/")
    else:
        # no explicit prefix -> drop the vault-root folder automatically
        parts = fi.split("/", 1)
        fi = parts[1] if len(parts) > 1 else ""
    return "/".join(quote(seg, safe="") for seg in fi.split("/") if seg)


def _build_file_url(template: str, found_in: str, strip: str,
                    filename: str) -> str:
    """Substitute {found_in}/{file} in the PDM URL template. Returns "" when
    a placeholder the template uses has no source value (so no dead link)."""
    if not template:
        return ""
    url = template
    if "{found_in}" in url:
        rest = _found_in_rest(found_in, strip)
        if not rest:
            return ""
        url = url.replace("{found_in}", rest)
    if "{file}" in url:
        if not filename:
            return ""
        url = url.replace("{file}", quote(filename, safe=""))
    return url


def derive(root: BomNode, cfg: dict) -> None:
    col, rules = cfg["columns"], cfg["rules"]
    pn_re = re.compile(rules["part_number_pattern"])
    links = cfg.get("links", {})
    url_tmpl = links.get("file_url_template", "")
    found_in_strip = links.get("found_in_strip", "")
    spec_sep = cfg.get("budget", {}).get("spec_separator", ";")

    def visit(n: BomNode):
        if n.parent is not None:
            n.qty_total = n.qty * n.parent.qty_total
            stem = re.sub(r"\.(sldasm|sldprt|slddrw)$", "", n.filename, flags=re.I)
            n.is_assembly = bool(n.children) or n.filename.lower().endswith(".sldasm")
            m = pn_re.match(stem)
            if m:
                rev = (n.raw.get(col["rev"]) or "").strip()
                dash = rev.zfill(2) if rev.isdigit() else (rev or "00")  # O1
                n.part_number = f"{m.group(1)}-{dash}"
            else:
                n.part_number = stem
            name = (n.raw.get(col["name"]) or "").strip()
            desc = (n.raw.get(col["description"]) or "").strip()
            base = name or desc or stem.replace("_", " ")
            n.display_name = f"{base} ({n.filename})" if n.filename else base
            # PDM viewer link built from the configured template, using the
            # Found In vault path and/or the filename (URL-encoded).
            if url_tmpl:
                n.file_url = _build_file_url(
                    url_tmpl, n.raw.get(col["found_in"]), found_in_strip,
                    n.filename)
            n.cots = (n.raw.get(col["cots"]) or "").strip()
            raw_specs = (n.raw.get(col["specs"]) or "").strip()
            if raw_specs:
                n.specs = [s.strip() for s in raw_specs.split(spec_sep)
                           if s.strip()]
                n.spec = n.specs[0] if n.specs else ""
            if rules["state_from_found_in"]:
                fi = (n.raw.get(col["found_in"]) or "").replace("/", "\\")
                parts = [s for s in fi.split("\\") if s]
                n.state = "\\".join(parts[-2:]) if parts else ""
        for c in n.children:
            visit(c)

    visit(root)


def preorder(root: BomNode) -> list[BomNode]:
    out: list[BomNode] = []

    def walk(n: BomNode):
        out.append(n)
        for c in n.children:
            walk(c)

    walk(root)
    return out


# --------------------------------------------------------------------------- materials

def material_cache_key(name: str) -> str:
    """Normalize a material name for matching (whitespace-collapsed, casefold).

    The shared contract between a materials-database export and this reader:
    a BOM row's Material text matches a DB record iff their keys are equal.
    """
    return re.sub(r"\s+", " ", (name or "").strip()).casefold()


def _material_index(docs: list) -> dict[str, dict]:
    """Index a raw materials-database export (the /export/raw-json dump: a
    list of material documents) by normalized name, each synonym aliased to
    the same Properties map. Later duplicates lose to earlier ones."""
    index: dict[str, dict] = {}
    for d in docs:
        if not isinstance(d, dict) or d.get("is_deleted"):
            continue
        name = d.get("Material")
        if not name:
            continue
        props = d.get("Properties") if isinstance(d.get("Properties"), dict) else {}
        for alias in [name, *(d.get("Material_Synonyms") or [])]:
            key = material_cache_key(alias)
            if key and key not in index:
                index[key] = props
    return index


def enrich_materials(root: BomNode, cfg: dict, warnings: list[str]) -> None:
    """Populate each node's material_props from a committed materials-database
    export (config `[materials]`). Local-file only; no network. Purely
    additive and a no-op unless `[materials].enabled`. Cache miss = blank
    properties + a grouped warning, never an abort (cf. COTS / D1)."""
    mat = cfg.get("materials", {})
    if not mat.get("enabled"):
        return
    wanted = list(mat.get("properties", []))
    show_units = mat.get("show_units", True)
    col = cfg["columns"]
    cache_file = mat.get("cache_file", "")
    path = Path(cache_file) if cache_file else None

    index: dict[str, dict] = {}
    if path is None or not path.exists():
        warnings.append(
            f"V8: materials enrichment enabled but cache file "
            f"'{cache_file}' not found; material properties left blank")
    else:
        try:
            docs = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(docs, dict):  # tolerate {"materials": [...]} wrappers
                docs = docs.get("materials") or docs.get("data") or [docs]
            index = _material_index(docs)
        except (json.JSONDecodeError, OSError) as e:
            warnings.append(
                f"V8: materials cache '{path}' unreadable ({e}); "
                "material properties left blank")

    misses: dict[str, int] = {}
    for n in preorder(root):
        if n.parent is None:
            continue
        raw_name = (n.raw.get(col["material"]) or "").strip()
        if not raw_name:
            continue
        entry = index.get(material_cache_key(raw_name)) if index else None
        if entry is None:
            n.material_props = {p: "" for p in wanted}
            if index:  # only a "miss" if we actually have a database to miss in
                misses[raw_name] = misses.get(raw_name, 0) + 1
            continue
        rendered = {}
        for p in wanted:
            prop = entry.get(p)
            if isinstance(prop, dict) and prop.get("value") is not None:
                unit = prop.get("unit") or ""
                rendered[p] = (f"{prop['value']} {unit}".strip()
                               if show_units and unit else str(prop["value"]))
            else:
                rendered[p] = ""
        n.material_props = rendered

    if misses:
        total = sum(misses.values())
        examples = ", ".join(sorted(misses)[:3])
        warnings.append(
            f"V9: {total} row(s) reference {len(misses)} material(s) not found "
            f"in the materials database (e.g. {examples}); properties left blank "
            "— re-export the materials JSON or check the Material names")


# --------------------------------------------------------------------------- diff

def _row_signature(n: BomNode, cfg: dict) -> dict:
    """The comparable content of a row: only columns that flow into the
    report (mapped + passthrough), minus [diff].ignore_columns — so PDM
    churn in unmapped metadata never counts as a change. Level/position is
    deliberately excluded: a move is not a content change."""
    col = cfg["columns"]
    ignore = set(cfg.get("diff", {}).get("ignore_columns", []))
    keys = [col[k] for k in ("qty", "name", "config", "rev", "description",
                              "found_in", "cots", "material", "specs")
            if col.get(k)]
    keys += list(col.get("passthrough", []))
    return {k: (n.raw.get(k) or "").strip() for k in keys if k not in ignore}


def _diff_index(root: BomNode) -> dict:
    """(parent filename, filename, occurrence#) -> node, for identity
    matching that survives item renumbering (never keyed on Level path)."""
    idx: dict = {}
    counts: dict = {}
    def walk(n: BomNode):
        for c in n.children:
            base = (n.filename, c.filename)
            occ = counts.get(base, 0)
            counts[base] = occ + 1
            idx[(n.filename, c.filename, occ)] = c
            walk(c)
    walk(root)
    return idx


def apply_diff(root: BomNode, prev_path: Path, cfg: dict,
               warnings: list[str]) -> None:
    """Mark each node changed/added vs a previous version of the export
    (n.diff), and summarize removals in the warning banner. The previous
    file is parsed with a throwaway warnings list — its own parse issues
    belong to its own build, not this one. Unreadable/invalid previous
    file -> DIFF warning and no highlighting, never an abort."""
    try:
        throwaway: list[str] = []
        if prev_path.suffix.lower() == ".xml":
            p_header, p_rows = read_xml(prev_path, cfg, throwaway)
        else:
            p_header, p_rows = read_csv(prev_path)
        prev_root = build_tree(p_header, p_rows, cfg, throwaway)
        derive(prev_root, cfg)
    except (SystemExit, ValidationError, OSError) as e:
        warnings.append(f"DIFF: previous version '{prev_path}' could not be "
                        f"parsed ({e}); change highlighting skipped")
        return

    prev_idx = _diff_index(prev_root)
    consumed: set = set()
    changed = added = 0

    # fallback pool for moved parts: filename -> [keys] not yet matched
    by_file: dict = {}
    for k in prev_idx:
        by_file.setdefault(k[1], []).append(k)

    def match(key):
        if key in prev_idx and key not in consumed:
            consumed.add(key)
            return prev_idx[key]
        # moved: same filename under a different parent / occurrence
        for k in by_file.get(key[1], []):
            if k not in consumed:
                consumed.add(k)
                return prev_idx[k]
        return None

    cur_idx = _diff_index(root)
    for key, n in cur_idx.items():
        prev_n = match(key)
        if prev_n is None:
            n.diff = "added"
            added += 1
        elif _row_signature(n, cfg) != _row_signature(prev_n, cfg):
            n.diff = "changed"
            changed += 1

    cur_files = {n.filename for n in preorder(root) if n.filename}
    removed = sorted({k[1] for k in prev_idx
                      if k not in consumed and k[1] not in cur_files})
    if changed or added or removed:
        msg = (f"DIFF: vs previous version: {changed} row(s) changed, "
               f"{added} added (highlighted green)")
        if removed:
            msg += (f"; {len(removed)} part(s) removed "
                    f"(e.g. {', '.join(removed[:3])})")
        warnings.append(msg)


# --------------------------------------------------------------------------- budget

UNASSIGNED = "(unassigned)"


def _spec_key(s: str) -> str:
    """Normalized match key for filenames and spec names in the external
    tables: whitespace-collapsed, case-insensitive (PDM filenames are).
    The same normalization as material-name matching, by design."""
    return material_cache_key(s)


def _read_table(path: Path,
                required: tuple[str, ...]) -> tuple[list[str], list[dict]]:
    """Small-CSV reader for the committed specs/costs tables: headers are
    matched case/whitespace-insensitively and rows are returned keyed by
    canonical (lowercased) header names. Also returns the header list as
    written in the file, so callers can pass unknown columns through with
    their original spelling."""
    header, rows = read_csv(path)
    hmap = {_spec_key(h): h for h in header}
    missing = [c for c in required if _spec_key(c) not in hmap]
    if missing:
        sys.exit(f"bomgen: {path}: missing column(s) {', '.join(missing)} "
                 f"(found: {', '.join(header)})")
    out = []
    for row in rows:
        out.append({_spec_key(k): (v or "").strip() for k, v in row.items()
                    if k is not None})
    return header, out


def read_spec_table(path: Path, warnings: list[str]) -> dict[str, dict]:
    """specs.csv — "File,Spec[,Note]": spec assignments keyed by SolidWorks
    filename, decoupled from the PDM export (D14). Several rows for the same
    file accumulate as multi-spec (first listed is the budget category, V11
    fires in the rollup as usual). Returns {match key: {"file", "specs"}}."""
    table: dict[str, dict] = {}
    _, rows = _read_table(path, ("file", "spec"))
    for row in rows:
        fname, spec = row.get("file", ""), row.get("spec", "")
        if not fname or not spec:
            continue
        entry = table.setdefault(_spec_key(fname), {"file": fname, "specs": []})
        if spec not in entry["specs"]:
            entry["specs"].append(spec)
    return table


def apply_spec_table(root: BomNode, table: dict[str, dict],
                     warnings: list[str]) -> list[dict]:
    """Assign specs from the external table onto the tree by filename. The
    table is the curated source, so where a node already carries a different
    spec from the export's specs column, the table wins (V14). Table rows
    matching no BOM file are reported (V13), never silently dropped — they
    are either stale or ahead of CAD (a planned part not exported from PDM
    yet). Returns those orphan entries ({"file", "specs"}) so the BOM page
    can list them individually."""
    matched: set[str] = set()
    overrode: dict[str, int] = {}
    for n in preorder(root):
        if n.parent is None:
            continue
        entry = table.get(_spec_key(n.filename))
        if not entry:
            continue
        matched.add(_spec_key(n.filename))
        if n.specs and n.specs != entry["specs"]:
            overrode[n.filename] = 1
        n.specs = list(entry["specs"])
        n.spec = n.specs[0]
    stale = sorted(set(table) - matched)
    orphans = [table[k] for k in stale]
    if stale:
        examples = ", ".join(table[k]["file"] for k in stale[:3])
        warnings.append(
            f"V13: {len(stale)} specs-table "
            f"{'entry matches' if len(stale) == 1 else 'entries match'} "
            f"no file in this BOM (e.g. {examples}) — the part is not in "
            "the PDM export yet, or the row is stale")
    if overrode:
        examples = ", ".join(sorted(overrode)[:3])
        warnings.append(
            f"V14: specs table overrides the export's specs column on "
            f"{len(overrode)} file(s) (e.g. {examples}) — the committed "
            "table is authoritative")
    return orphans


def apply_eccn(root: BomNode, costs: dict, cost_cols: list[str],
               bcfg: dict) -> int | None:
    """Stamp each BOM row's ECCN from its covering spec (D20). The costs
    table's ECCN column ([budget].eccn_column, default "ECCN") classifies
    the procurement package; coverage follows the budget rule — a node's
    effective spec is its own, else the nearest spec'd ancestor's — so a
    quoted weldment's pieces inherit the weldment's ECCN. Returns the
    number of rows classified, or None when the column is absent (the
    compiled BOM then gains no ECCN column at all). Rows with no covering
    spec, or whose spec has no costs row or a blank cell, stay blank."""
    ecol_cfg = bcfg.get("eccn_column", "ECCN")
    ecol = next((h for h in (cost_cols or [])
                 if _spec_key(h) == _spec_key(ecol_cfg)), None)
    if ecol is None:
        return None
    classified = 0

    def visit(n: BomNode, covering: str) -> None:
        nonlocal classified
        spec = n.spec or covering
        if n.parent is not None and spec:
            c = costs.get(_spec_key(spec))
            v = (c.get("extra", {}).get(ecol, "") if c else "").strip()
            if v:
                n.eccn = v
                classified += 1
        for ch in n.children:
            visit(ch, spec)

    visit(root, "")
    return classified


def _parse_due(s: str) -> str | None:
    """Parse a Due cell into ISO YYYY-MM-DD. Accepts ISO dates (what the
    issue-sync script and GitLab write) and the M/D/YYYY or M/D/YY forms US
    Excel saves. Returns None for anything else (V22 in the rollup)."""
    s = (s or "").strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y"):
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def _parse_money(s: str) -> float | None:
    s = (s or "").strip().replace("$", "").replace(",", "")
    if not s:
        return None
    from math import isfinite

    try:
        value = float(s)
        return value if isfinite(value) else None
    except ValueError:
        return None


def read_cost_table(path: Path,
                    warnings: list[str]) -> tuple[dict[str, dict], list[str]]:
    """costs.csv — "Spec,WAG,ROM,Quote[,Note,...]": the committed spec-level
    cost model (D14). Any subset of the three estimates may be filled; Best =
    Quote, else ROM, else WAG. Every OTHER column in the file (e.g. the
    export-control set: Hardware, Technology, Software, Intent to Publish,
    Existing Publication, Rationale, Vendor) passes through verbatim to the
    budget workbook, in file order — add a column to the CSV and it appears
    in the Budget sheet, no code change. Returns ({match key: cost record},
    [passthrough column headers as written])."""
    costs: dict[str, dict] = {}
    dupes: dict[str, int] = {}
    bad: dict[str, int] = {}
    header, rows = _read_table(path, ("spec",))
    known = {"spec", "wag", "rom", "quote", "note"}
    extra_cols = [h for h in header if _spec_key(h) not in known]
    for row in rows:
        spec = row.get("spec", "")
        if not spec:
            continue
        k = _spec_key(spec)
        if k in costs:
            dupes[spec] = 1
            continue  # first row wins, matching multi-spec semantics
        rec = {"spec": spec, "note": row.get("note", "")}
        for field_ in ("wag", "rom", "quote"):
            raw = row.get(field_, "")
            val = _parse_money(raw)
            if raw and val is None:
                bad[f"{spec}:{field_.upper()}={raw}"] = 1
            rec[field_] = val
        rec["best"] = (rec["quote"] if rec["quote"] is not None
                       else rec["rom"] if rec["rom"] is not None
                       else rec["wag"])
        rec["extra"] = {h: row.get(_spec_key(h), "") for h in extra_cols}
        costs[k] = rec
    if dupes:
        warnings.append(
            f"V15: duplicate spec row(s) in the costs file for "
            f"{', '.join(sorted(dupes)[:3])} — first row wins")
    if bad:
        warnings.append(
            f"V15: unparseable cost value(s) ignored: "
            f"{', '.join(sorted(bad)[:3])}")
    return costs, extra_cols



def budget_rollup(root: BomNode, cfg: dict, warnings: list[str],
                  header: list[str] | None = None,
                  costs: dict | None = None,
                  cost_cols: list[str] | None = None,
                  external_specs: bool = False) -> dict:
    """Group the BOM into RFQ/procurement categories keyed by spec document.

    Semantics (see design §5.4): a node carrying a spec reference is a budget
    line item, and its whole subtree is considered covered by that line (a
    quoted weldment includes its pieces). Leaf parts under no spec'd ancestor
    and with no spec of their own land in UNASSIGNED so budget gaps are
    visible, not silent. Identical parts (same filename) under the same spec
    merge into one line with summed total quantity.
    Warnings: V10 specs column missing / parts unassigned, V11 multi-spec
    cells (only the first is used for cost rollup), V12 spec'd items nested
    inside another spec'd subtree (possible double-count).
    """
    col = cfg["columns"]
    spec_url_tmpl = cfg.get("links", {}).get("spec_url_template", "")
    groups: dict[str, dict] = {}
    multi: dict[str, int] = {}
    nested: dict[str, int] = {}
    unassigned_parts: dict[str, int] = {}

    def add_line(spec: str, n: BomNode) -> None:
        g = groups.setdefault(spec, {"name": spec, "url": "", "lines": {}})
        key = n.filename or n.part_number or n.path
        line = g["lines"].get(key)
        if line is None:
            g["lines"][key] = {
                "pn": n.part_number, "name": n.display_name,
                "file": n.filename, "fileUrl": n.file_url,
                "cots": n.cots,
                "config": (n.raw.get(col["config"]) or "").strip(),
                "asm": n.is_assembly,
                "qty": n.qty_total, "occ": 1, "diff": n.diff,
            }
        else:
            line["qty"] += n.qty_total
            line["occ"] += 1
            if n.diff and not line["diff"]:
                line["diff"] = n.diff

    def visit(n: BomNode, covering: str) -> None:
        if n.parent is not None:
            if n.spec:
                if len(n.specs) > 1:
                    multi[n.filename or n.path] = len(n.specs)
                if covering:
                    nested[n.filename or n.path] = 1
                add_line(n.spec, n)
                covering = n.spec
            elif not covering and not n.children:
                add_line(UNASSIGNED, n)
                unassigned_parts[n.filename or n.path] = 1
        for c in n.children:
            visit(c, covering)

    visit(root, "")

    if header is not None and col["specs"] not in header and not external_specs:
        warnings.append(
            f"V10: specs column '{col['specs']}' not in input; every part is "
            "unassigned — add the column in the PDM export or map "
            "columns.specs in the config")
    elif unassigned_parts:
        examples = ", ".join(sorted(unassigned_parts)[:3])
        warnings.append(
            f"V10: {len(unassigned_parts)} part(s) not covered by any spec "
            f"(e.g. {examples}) — listed under {UNASSIGNED} in the budget")
    if multi:
        examples = ", ".join(sorted(multi)[:3])
        warnings.append(
            f"V11: {len(multi)} row(s) list multiple specs (e.g. {examples}); "
            "only the first is used for the cost rollup")
    if nested:
        examples = ", ".join(sorted(nested)[:3])
        warnings.append(
            f"V12: {len(nested)} spec'd item(s) nested inside another spec'd "
            f"subtree (e.g. {examples}) — check for double-counted cost")

    specs_out = []
    uncosted: list[str] = []
    bad_due: list[str] = []
    # spend-timeline columns (D17), matched like every other header
    bcfg_ = cfg.get("budget", {})
    due_col = next((h for h in (cost_cols or [])
                    if _spec_key(h) == _spec_key(
                        bcfg_.get("due_column", "Due"))), None)
    issue_col = next((h for h in (cost_cols or [])
                      if _spec_key(h) == _spec_key(
                          bcfg_.get("issue_column", "Issue"))), None)
    for name in sorted(k for k in groups if k != UNASSIGNED):
        g = groups[name]
        lines = list(g["lines"].values())
        if spec_url_tmpl:
            g["url"] = spec_url_tmpl.replace("{spec}", quote(name, safe=""))
        cost = costs.get(_spec_key(name)) if costs is not None else None
        if costs is not None and cost is None:
            uncosted.append(name)
        if cost is not None:
            raw_due = cost.get("extra", {}).get(due_col, "") if due_col else ""
            cost["due"] = _parse_due(raw_due) if raw_due.strip() else None
            if raw_due.strip() and cost["due"] is None:
                bad_due.append(f"{name}: {raw_due.strip()!r}")
            cost["issue"] = (cost.get("extra", {}).get(issue_col, "").strip()
                             if issue_col else "")
        specs_out.append({"name": name, "url": g["url"], "lines": lines,
                          "totalQty": sum(l["qty"] for l in lines),
                          "cost": cost})
    if uncosted:
        warnings.append(
            f"V16: {len(uncosted)} spec(s) have no entry in the costs file "
            f"(e.g. {', '.join(uncosted[:3])}) — budget total is incomplete")
    if bad_due:
        warnings.append(
            f"V22: {len(bad_due)} due date(s) unreadable "
            f"(e.g. {'; '.join(bad_due[:3])}) — use YYYY-MM-DD (what the "
            "issue sync writes) or M/D/YYYY; those specs are undated on "
            "the timeline")
    # spend timeline (D17): cumulative Best over the dated specs, in due
    # order; undated-but-costed Best is reported so it can't hide
    dated = sorted((s for s in specs_out
                    if s["cost"] and s["cost"].get("due")
                    and s["cost"]["best"] is not None),
                   key=lambda s: s["cost"]["due"])
    timeline = None
    if dated:
        cum, points = 0.0, []
        for s in dated:
            cum += s["cost"]["best"]
            points.append({"spec": s["name"], "due": s["cost"]["due"],
                           "best": s["cost"]["best"], "cum": cum,
                           "issue": s["cost"].get("issue", "")})
        undated = [s for s in specs_out
                   if s["cost"] and not s["cost"].get("due")
                   and s["cost"]["best"] is not None]
        timeline = {"points": points,
                    "undatedBest": float(sum(s["cost"]["best"]
                                             for s in undated)),
                    "undatedSpecs": [s["name"] for s in undated]}
    orphan_costs: list[dict] = []
    if costs is not None:
        group_keys = {_spec_key(s["name"]) for s in specs_out}
        orphan_costs = sorted((c for k, c in costs.items()
                               if k not in group_keys),
                              key=lambda c: c["spec"])
        if orphan_costs:
            unknown = [c["spec"] for c in orphan_costs]
            warnings.append(
                f"V16: {len(unknown)} costs-file "
                f"{'entry matches' if len(unknown) == 1 else 'entries match'} "
                f"no spec in this BOM (e.g. {', '.join(unknown[:3])}) — "
                "no parts carry that spec in the PDM export yet, or the "
                "row is stale")
    ug = groups.get(UNASSIGNED, {"lines": {}})
    ulines = list(ug["lines"].values())
    costed = [s for s in specs_out if s["cost"] and s["cost"]["best"] is not None]
    return {
        "specs": specs_out,
        "unassigned": {"name": UNASSIGNED, "url": "", "lines": ulines,
                        "totalQty": sum(l["qty"] for l in ulines),
                        "cost": None},
        "costed": costs is not None,
        "costCols": list(cost_cols or []),
        # the resolved uncertainty column header, so the dashboard can
        # show a per-spec Uncertainty column even without the MC
        "uncertaintyCol": next(
            (h for h in (cost_cols or []) if _spec_key(h) == _spec_key(
                cfg.get("budget", {}).get("uncertainty_column",
                                          "Uncertainty"))), ""),
        "orphanCosts": orphan_costs,
        "timeline": timeline,
        "counts": {
            "specs": len(specs_out),
            "lines": sum(len(s["lines"]) for s in specs_out),
            "unassignedLines": len(ulines),
            "totalQty": sum(s["totalQty"] for s in specs_out)
                        + sum(l["qty"] for l in ulines),
            "costedSpecs": len(costed),
            "totalBest": sum(s["cost"]["best"] for s in costed),
            "changed": sum(1 for s in specs_out for l in s["lines"]
                           if l.get("diff"))
                       + sum(1 for l in ulines if l.get("diff")),
        },
    }


def _render_timeline_chart(timeline: dict, warnings: list[str],
                           charts_dir: Path, bundle: str) -> str:
    """Render the cumulative cost-vs-time chart (D17) into mc_charts/ and
    embed its Vega-Lite spec in the rollup. Returns the inline vega-embed
    bundle (reusing one the Monte Carlo already produced). Missing chart
    dependencies degrade to V21, never a crash."""
    try:
        import altair as alt
        import vl_convert as vlc
        from bomgen import mc_plots
        spec = mc_plots.timeline_chart(timeline).to_dict()
        charts_dir.mkdir(parents=True, exist_ok=True)
        (charts_dir / "timeline.vl.json").write_text(
            json.dumps(spec, indent=1), encoding="utf-8")
        (charts_dir / "timeline.svg").write_text(
            vlc.vegalite_to_svg(spec), encoding="utf-8")
        (charts_dir / "timeline.png").write_bytes(
            vlc.vegalite_to_png(spec, scale=2))
        timeline["chart"] = spec
        if not bundle:
            ver = ".".join(alt.SCHEMA_VERSION.lstrip("v").split(".")[:2])
            bundle = vlc.javascript_bundle(vl_version=ver)
    except ImportError:
        if not any(w.startswith("V21") for w in warnings):
            warnings.append(
                "V21: spend-timeline chart skipped (altair or vl-convert "
                'not installed) — pip install "pdmbomgen[mc]"; the due '
                "dates still appear in the budget workbook")
    except Exception as err:
        warnings.append(
            f"V21: spend-timeline chart rendering failed ({err}) — the "
            "due dates still appear in the budget workbook")
    return bundle


DIFF_GREEN = "E2EFDA"  # light green fill for rows changed/added vs previous


def _timeline_envelope(timeline: dict | None, res: dict, np) -> None:
    """Attach the simulated uncertainty envelope to the spend timeline
    (D18): P16/P50/P84 of the running total at each dated step, computed
    from the simulation's own per-spec draw matrix. Reusing the same
    correlated draws keeps the band exactly consistent with the total
    S-curve (when every costed spec is dated, the last step's P16/P84
    equal the total's) and consumes no new random numbers, so
    reproducibility and the golden oracle are untouched. Undated specs
    stay outside the band, as they are outside the Best step line. The
    due dates themselves are treated as certain: the band is cost risk
    accruing along the planned schedule, not schedule risk."""
    x = res.get("spec_samples")
    if x is None or not timeline:
        return
    col = {s["spec"]: j for j, s in enumerate(res["specs"])}
    run = np.zeros(x.shape[0])
    for p in timeline["points"]:
        j = col.get(p["spec"])
        # a dated spec outside the simulation can't happen today (every
        # costed spec is a column, exact ones at sigma 0) — degrade to a
        # constant shift rather than crash if that ever changes
        run = run + (x[:, j] if j is not None else p["best"])
        q = np.percentile(run, [16, 50, 84], method="linear")
        p["p16"], p["p50"], p["p84"] = (float(v) for v in q)


def _wbs_sankey(rollup: dict, res: dict, bcfg: dict, np) -> dict | None:
    """Baseline -> 2-sigma cost projection by WBS element (D19), the data
    behind the Sankey diagram. Lanes group simulated specs by the costs
    table's WBS column ([budget].wbs_column, default "WBS"); a spec with
    a blank cell — or every spec, when the column is absent — forms its
    own lane. Each lane's 2-sigma cost is the 97.7th percentile of the
    SUM of its specs' draws (the same correlated samples as everything
    else), so within-lane correlation and $0 clipping are exact, not a
    quadrature approximation. The sum of lane 2-sigmas exceeds the
    correlated total's 97.7th percentile whenever rho < 1 (quantiles
    don't add); both are reported so the chart can say so."""
    x = res.get("spec_samples")
    if x is None:
        return None
    wcol_cfg = bcfg.get("wbs_column", "WBS")
    wcol = next((h for h in rollup.get("costCols", [])
                 if _spec_key(h) == _spec_key(wcol_cfg)), None)
    wbs_of = {}
    for s in rollup["specs"]:
        c = s.get("cost")
        if not c or c.get("best") is None:
            continue
        w = (c.get("extra", {}).get(wcol, "") if wcol else "").strip()
        wbs_of[s["name"]] = w or s["name"]
    groups: dict[str, list[int]] = {}
    for j, s in enumerate(res["specs"]):
        groups.setdefault(wbs_of.get(s["spec"], s["spec"]), []).append(j)
    lanes = []
    for w, js in groups.items():
        gs = x[:, js].sum(axis=1)
        lanes.append({
            "wbs": w,
            "specs": len(js),
            "best": float(sum(res["specs"][j]["best"] for j in js)),
            "p977": float(np.percentile(gs, 97.7, method="linear")),
        })
    lanes.sort(key=lambda r: (-r["best"], r["wbs"]))
    return {"lanes": lanes,
            "grouped": wcol is not None,
            "totalBest": float(sum(r["best"] for r in lanes)),
            "lanesP977": float(sum(r["p977"] for r in lanes)),
            "totalP977": float(np.percentile(res["total_samples"], 97.7,
                                             method="linear"))}


def _run_mc(rollup: dict, bcfg: dict, warnings: list[str],
            charts_dir: Path | None) -> tuple[dict | None, str]:
    """Monte Carlo cost-risk rollup (D15/D16): parse per-spec uncertainties,
    simulate, attach stats to the rollup, render charts. Never raises for a
    missing optional dependency — V20 (no numpy / bad rho) or V21 (no
    charts) and the build continues. Returns (mc block | None, the inline
    vega-embed JS bundle for the dashboard, "" when charts are off)."""
    from bomgen import mc as mc_mod

    rho = float(bcfg.get("mc_correlation", 0.3))
    n = int(bcfg.get("mc_samples", 100_000))
    seed = int(bcfg.get("mc_seed", 0))
    if not 0 <= rho < 1:
        warnings.append(
            f"V20: mc_correlation={rho} is outside [0, 1) — set "
            "[budget].mc_correlation (or --mc-correlation) to a value in "
            "[0, 1); Monte Carlo skipped")
        return None, ""
    try:
        np = mc_mod._import_numpy()
    except ImportError:
        warnings.append(
            "V20: Monte Carlo requested but numpy is not installed — "
            'pip install "pdmbomgen[mc]"; Monte Carlo skipped')
        return None, ""

    # uncertainty column: configured name, matched like every other header
    ucol_cfg = bcfg.get("uncertainty_column", "Uncertainty")
    ucol = next((h for h in rollup.get("costCols", [])
                 if _spec_key(h) == _spec_key(ucol_cfg)), None)
    default_u = (bcfg.get("default_uncertainty") or "").strip()

    items, raws = [], []
    exact: list[str] = []
    bad: list[str] = []
    for s in rollup["specs"]:
        cost = s.get("cost")
        if not cost or cost.get("best") is None:
            continue  # uncosted specs are V16's business, not MC's
        best = float(cost["best"])
        raw = (cost.get("extra", {}).get(ucol, "") if ucol else "").strip()
        label = raw
        cell = raw or default_u
        if not cell:
            sm = sp = 0.0
            exact.append(s["name"])
            label = "(exact)"
        else:
            try:
                sm, sp = mc_mod.parse_uncertainty(cell, best)
            except mc_mod.UncertaintyError as err:
                hint = f" — {err.hint}" if err.hint else ""
                fb = default_u if raw and default_u else ""
                bad.append(f"{s['name']}: {raw or cell!r}{hint}")
                if fb and fb != cell:
                    try:
                        sm, sp = mc_mod.parse_uncertainty(fb, best)
                        label = f"{raw} -> default {fb}"
                    except mc_mod.UncertaintyError:
                        sm = sp = 0.0
                        label = f"{raw} -> (exact)"
                else:
                    sm = sp = 0.0
                    label = f"{raw or cell} -> (exact)"
                    exact.append(s["name"])
        items.append({"spec": s["name"], "best": best,
                      "sigma_minus": sm, "sigma_plus": sp})
        raws.append(label)
    if bad:
        warnings.append(
            f"V17: {len(bad)} uncertainty cell(s) unusable "
            f"(e.g. {'; '.join(bad[:3])}) — "
            + (f"default '{default_u}' used where possible"
               if default_u else "treated as exact (no default set)"))
    if exact and not default_u:
        warnings.append(
            f"V18: {len(exact)} costed spec(s) have no uncertainty and no "
            f"[budget].default_uncertainty (e.g. {', '.join(exact[:3])}) — "
            "treated as exact (sigma = 0); the risk rollup understates")
    if not items:
        return None, ""

    res = mc_mod.simulate(items, n=n, rho=rho, rng=seed)
    _timeline_envelope(rollup.get("timeline"), res, np)
    sankey = _wbs_sankey(rollup, res, bcfg, np)
    res.pop("total_samples", None)
    res.pop("spec_samples", None)
    for s, raw in zip(res["specs"], raws):
        s["uncertainty"] = raw
    over = [s for s in res["specs"] if s["clipped"] > 0.01]
    if over:
        names = ", ".join(f"{s['spec']} ({s['clipped']:.1%})"
                          for s in over[:3])
        warnings.append(
            f"V19: the lower tail is clipped at $0 for more than 1% of "
            f"draws on {len(over)} spec(s) ({names}) — sigma_minus is "
            "large relative to Best; check those uncertainties")

    mc_block = {
        "settings": {"n": n, "seed": seed, "rho": rho,
                     "numpy": np.__version__,
                     "distribution": "split-normal"},
        "pointEstimate": float(sum(it["best"] for it in items)),
        "total": res["total"],
        "specs": res["specs"],
        # cost rows naming no BOM spec stay out of the simulation (V16);
        # their Best sum is reported so nothing silently disappears
        "excludedBest": float(sum(c.get("best") or 0
                                  for c in rollup.get("orphanCosts", []))),
        "exactSpecs": len(exact),
        "sankey": sankey,
    }

    bundle = ""
    try:
        import altair as alt
        import vl_convert as vlc
        from bomgen import mc_plots
        charts = {"scurve": mc_plots.scurve_chart(mc_block).to_dict(),
                  "drivers": mc_plots.drivers_chart(mc_block).to_dict()}
        if mc_block["sankey"]:
            charts["sankey"] = mc_plots.sankey_chart(mc_block).to_dict()
        if charts_dir is not None:
            charts_dir.mkdir(parents=True, exist_ok=True)
            for name, spec in charts.items():
                (charts_dir / f"{name}.vl.json").write_text(
                    json.dumps(spec, indent=1), encoding="utf-8")
                (charts_dir / f"{name}.svg").write_text(
                    vlc.vegalite_to_svg(spec), encoding="utf-8")
                (charts_dir / f"{name}.png").write_bytes(
                    vlc.vegalite_to_png(spec, scale=2))
        mc_block["charts"] = charts
        # "v6.4.1" -> "6.4": the offline vega/vega-lite/vega-embed bundle
        # matching the schema altair writes
        ver = ".".join(alt.SCHEMA_VERSION.lstrip("v").split(".")[:2])
        bundle = vlc.javascript_bundle(vl_version=ver)
    except ImportError:
        warnings.append(
            "V21: Monte Carlo ran but charts were skipped (altair or "
            'vl-convert not installed) — pip install "pdmbomgen[mc]"; '
            "tables are complete")
    except Exception as err:  # rendering failed: keep the tables
        warnings.append(
            f"V21: Monte Carlo ran but chart rendering failed ({err}) — "
            "tables are complete")
    return mc_block, bundle
HIST_YELLOW = "FFF3C4"


def write_budget_xlsx(rollup: dict, cfg: dict, src_name: str, out: Path,
                      warnings: list[str] | None = None,
                      source_rev: str = "", historical: str = "",
                      provenance: dict | None = None,
                      mc: dict | None = None) -> None:
    """Budget workbook, the spec-level primary cost model (D14): sheet
    "Budget" has one row per spec with shaded WAG / ROM / Quote input cells —
    prefilled from the committed costs file when one is configured — plus
    live formulas (Best = Quote, else ROM, else WAG; line-item counts and
    quantities SUMIF'd from sheet "Parts"). Sheet "Parts" is the structural
    listing of what each spec covers. Formulas are a deliberate exception to
    the BOM report's no-formulas rule — this is a working costing sheet. To
    persist edited numbers, copy them back into the committed costs file."""
    import openpyxl
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    fontname = cfg["output"]["excel_font"]
    proj = cfg["project"]
    F = lambda size, bold=False: Font(name=fontname, size=size, bold=bold)
    input_fill = PatternFill("solid", fgColor="E8F0E8")
    head_border = Border(bottom=Side(style="medium"))
    money = "$#,##0.00"

    wb = openpyxl.Workbook()

    # ---------------- Parts sheet (what each spec covers)
    ps = wb.create_sheet("Parts")
    p_headers = ["Spec", "Part Number", "Part Name", "Config", "COTS",
                 "Qty (Total)", "Uses"]
    for j, h in enumerate(p_headers, 1):
        c = ps.cell(row=1, column=j, value=h)
        c.font, c.border = F(11, True), head_border
    r = 2
    all_groups = rollup["specs"] + ([rollup["unassigned"]]
                                    if rollup["unassigned"]["lines"] else [])
    for g in all_groups:
        for line in g["lines"]:
            ps.cell(row=r, column=1, value=g["name"])
            ps.cell(row=r, column=2, value=line["pn"])
            ps.cell(row=r, column=3, value=line["name"])
            ps.cell(row=r, column=4, value=line["config"])
            ps.cell(row=r, column=5, value=line["cots"])
            ps.cell(row=r, column=6, value=line["qty"])
            ps.cell(row=r, column=7, value=line["occ"])
            for cidx in range(1, 8):
                ps.cell(row=r, column=cidx).font = F(11)
            if line.get("diff"):  # changed/added vs previous version
                green = PatternFill("solid", fgColor=DIFF_GREEN)
                for cidx in range(1, 8):
                    ps.cell(row=r, column=cidx).fill = green
            r += 1
    p_last = r - 1
    for j, w in enumerate([22, 24, 52, 14, 7, 11, 7], 1):
        ps.column_dimensions[get_column_letter(j)].width = w
    ps.freeze_panes = "A2"
    ps.auto_filter.ref = f"A1:G{max(p_last, 1)}"

    # ---------------- Budget sheet (the spec-level cost model)
    bs = wb.active
    bs.title = "Budget"
    t = bs.cell(row=1, column=1, value="Hardware Budget by Specification")
    t.font = F(16, True)
    meta = f"{proj['title_line']} · from {src_name}"
    if source_rev:
        meta += f" · rev {source_rev}"
    meta += f" · generated {datetime.now().strftime('%Y-%m-%d %H:%M')}"
    meta_cell = bs.cell(row=2, column=1, value=meta)
    meta_cell.font = F(9)
    src_url = (provenance or {}).get("source_url", "")
    if src_url:
        meta_cell.hyperlink = src_url
        meta_cell.font = Font(name=fontname, size=9, color="0563C1",
                              underline="single")
    bs.cell(row=3, column=1,
            value="Spec-level cost model: WAG / ROM / Quote per spec (shaded "
                  "cells; prefilled from the committed costs file when "
                  "configured). Best = Quote, else ROM, else WAG. Edits made "
                  "here persist only if copied back into the costs file — "
                  "this workbook is regenerated on every build.").font = F(9)
    # passthrough columns from the costs file (e.g. the export-control set)
    # sit between Note and the Spec Document link, in file order
    xcols = rollup.get("costCols", [])
    # the ECCN column's values hyperlink to their CCL definition (D20)
    eccn_hdr = next((h for h in xcols if _spec_key(h) == _spec_key(
        cfg.get("budget", {}).get("eccn_column", "ECCN"))), None)
    eccn_tmpl = cfg.get("links", {}).get("eccn_url_template", "")
    b_headers = (["Spec", "Line Items", "Total Qty", "WAG", "ROM", "Quote",
                  "Best", "Note"] + xcols + ["Spec Document"])
    ncols = len(b_headers)
    doc_col = ncols
    if historical:
        h = bs.cell(row=5, column=1,
                    value=f"⚠ HISTORICAL VERSION — {historical}")
        h.font = Font(name=fontname, size=11, bold=True, color="7A4E00")
        h.fill = PatternFill("solid", fgColor=HIST_YELLOW)
        bs.merge_cells(start_row=5, start_column=1, end_row=5,
                       end_column=ncols)
    if warnings:
        wcell = bs.cell(row=4, column=1, value="⚠ " + " · ".join(
            banner_lines(warnings)))
        wcell.font = Font(name=fontname, size=9, color="7A4E00")
        wcell.fill = PatternFill("solid", fgColor="FFF3C4")
        bs.merge_cells(start_row=4, start_column=1, end_row=4,
                       end_column=ncols)
        wcell.alignment = Alignment(wrap_text=True, vertical="top")
        bs.row_dimensions[4].height = max(15, 12 * len(banner_lines(warnings)))

    hrow = 6
    for j, h in enumerate(b_headers, 1):
        c = bs.cell(row=hrow, column=j, value=h)
        c.font, c.border = F(11, True), head_border
    r = hrow + 1
    for g in all_groups:
        name, cost = g["name"], g.get("cost")
        bs.cell(row=r, column=1, value=name).font = F(11, True)
        bs.cell(row=r, column=2, value=f'=COUNTIF(Parts!$A:$A,A{r})')
        bs.cell(row=r, column=3, value=f'=SUMIF(Parts!$A:$A,A{r},Parts!$F:$F)')
        for j, field_ in ((4, "wag"), (5, "rom"), (6, "quote")):
            c = bs.cell(row=r, column=j)
            val = cost.get(field_) if cost else None
            if val is not None:
                c.value = val
            c.fill, c.number_format = input_fill, money
        bs.cell(row=r, column=7,
                value=f'=IF(F{r}<>"",F{r},IF(E{r}<>"",E{r},'
                      f'IF(D{r}<>"",D{r},"")))').number_format = money
        if cost and cost.get("note"):
            bs.cell(row=r, column=8, value=cost["note"])
        for off, h in enumerate(xcols):
            val = cost.get("extra", {}).get(h, "") if cost else ""
            if val:
                c = bs.cell(row=r, column=9 + off, value=val)
                if val.startswith(("http://", "https://")):
                    c.hyperlink = val  # e.g. the GitLab issue link (D17)
                    c.font = Font(name=fontname, size=10, color="0563C1",
                                  underline="single")
                elif h == eccn_hdr and eccn_tmpl:
                    c.hyperlink = eccn_tmpl.replace(
                        "{eccn}", quote(val, safe=""))
                    c.font = Font(name=fontname, size=10, color="0563C1",
                                  underline="single")
        for j in range(2, 9 + len(xcols)):
            bs.cell(row=r, column=j).font = F(11)
        url = g.get("url", "")
        if url:
            c = bs.cell(row=r, column=doc_col, value=url)
            c.hyperlink, c.font = url, Font(name=fontname, size=10,
                                            color="0563C1",
                                            underline="single")
        r += 1
    tr = bs.cell(row=r, column=1, value="TOTAL")
    tr.font = F(12, True)
    first_data = hrow + 1
    for j, letter in ((2, "B"), (3, "C"), (4, "D"), (5, "E"), (6, "F"),
                      (7, "G")):
        c = bs.cell(row=r, column=j,
                    value=f"=SUM({letter}{first_data}:{letter}{r - 1})")
        c.font = F(12, True)
        if j >= 4:
            c.number_format = money
    # build-provenance cell below the table; linked to the source BOM
    pc = bs.cell(row=r + 2, column=1, value=_provenance_cell(cfg, provenance))
    pc.font = F(8)
    bs.merge_cells(start_row=r + 2, start_column=1, end_row=r + 2,
                   end_column=ncols)
    if provenance and provenance.get("source_url"):
        pc.hyperlink = provenance["source_url"]
        pc.font = Font(name=fontname, size=8, color="0563C1",
                       underline="single")

    widths = [26, 11, 10, 13, 13, 13, 13, 28] + [16] * len(xcols) + [40]
    for j, w in enumerate(widths, 1):
        bs.column_dimensions[get_column_letter(j)].width = w
    bs.freeze_panes = f"A{hrow + 1}"

    # ---------------- Monte Carlo sheet (D15) — static values only: the
    # D11 formulas exception covers the Budget sheet, not this one
    if mc:
        ms = wb.create_sheet("Monte Carlo")
        s = mc["settings"]
        ms.cell(row=1, column=1, value="Monte Carlo cost risk").font = \
            F(16, True)
        ms.cell(row=2, column=1,
                value="Best = median; Uncertainty = 1σ (16th/84th "
                      "percentiles); marginals split-normal, Gaussian "
                      "copula").font = F(9)
        ms.cell(row=3, column=1,
                value=f"n = {s['n']:,} · seed = {s['seed']} · "
                      f"ρ = {s['rho']} · numpy {s['numpy']} · from "
                      f"{src_name} · generated "
                      f"{datetime.now().strftime('%Y-%m-%d %H:%M')}"
                ).font = F(9)
        m_headers = ["Spec", "Best", "Uncertainty", "σ−", "σ+", "P50",
                     "P70", "P84", "Variance share", "Clipped %"]
        hr = 5
        for j, h in enumerate(m_headers, 1):
            c = ms.cell(row=hr, column=j, value=h)
            c.font, c.border = F(11, True), head_border
        r = hr + 1
        money_cols, pct_cols = (2, 4, 5, 6, 7, 8), (9, 10)
        for sp in mc["specs"]:
            vals = [sp["spec"], sp["best"], sp["uncertainty"],
                    sp["sigmaMinus"], sp["sigmaPlus"], sp["p50"],
                    sp["p70"], sp["p84"], sp["share"], sp["clipped"]]
            for j, v in enumerate(vals, 1):
                c = ms.cell(row=r, column=j, value=v)
                c.font = F(11)
                if j in money_cols:
                    c.number_format = money
                elif j in pct_cols:
                    c.number_format = "0.0%"
            r += 1
        t = mc["total"]
        tvals = ["TOTAL", mc["pointEstimate"], "", t["p50"] - t["p16"],
                 t["p84"] - t["p50"], t["p50"], t["p70"], t["p84"], 1.0, ""]
        for j, v in enumerate(tvals, 1):
            c = ms.cell(row=r, column=j, value=v if v != "" else None)
            c.font = F(12, True)
            if j in money_cols:
                c.number_format = money
            elif j == 9:
                c.number_format = "0.0%"
        if mc.get("excludedBest"):
            r += 1
            ms.cell(row=r, column=1,
                    value=f"Cost-only, not simulated (no BOM spec): "
                          f"${mc['excludedBest']:,.0f}").font = F(9)
        r += 2
        for j, h in enumerate(("Percentile", "Cost"), 1):
            c = ms.cell(row=r, column=j, value=h)
            c.font, c.border = F(11, True), head_border
        for row_ in mc["total"]["scurve"]:
            r += 1
            ms.cell(row=r, column=1, value=row_["p"]).font = F(11)
            c = ms.cell(row=r, column=2, value=row_["cost"])
            c.font, c.number_format = F(11), money
        for j, w in enumerate([26, 13, 18, 12, 12, 13, 13, 13, 14, 10], 1):
            ms.column_dimensions[get_column_letter(j)].width = w
        ms.freeze_panes = f"A{hr + 1}"

    wb.save(out)


# --------------------------------------------------------------------------- excel

BANNER_MAX = 8  # warnings shown in the data-quality banner before "+N more"


def banner_lines(warnings: list[str]) -> list[str]:
    shown = warnings[:BANNER_MAX]
    if len(warnings) > BANNER_MAX:
        shown.append(f"…and {len(warnings) - BANNER_MAX} more (see generator stderr)")
    return shown


def write_excel(root: BomNode, cfg: dict, out: Path,
                warnings: list[str] | None = None, source_rev: str = "",
                historical: str = "", provenance: dict | None = None) -> None:
    import openpyxl
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    proj, colcfg, rules = cfg["project"], cfg["columns"], cfg["rules"]
    fontname = cfg["output"]["excel_font"]
    nodes = preorder(root)
    max_depth = max(n.depth for n in nodes)
    n_mark = max(rules["min_marker_columns"], max_depth)
    passthrough = list(colcfg.get("passthrough", []))
    matcfg = cfg.get("materials", {})
    mat_props = list(matcfg.get("properties", [])) if matcfg.get("enabled") else []
    mat_headers = [matcfg.get("labels", {}).get(p, p.replace("_", " "))
                   for p in mat_props]

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "BOM"
    ws.sheet_properties.outlinePr.summaryBelow = False

    F = lambda size, bold=False: Font(name=fontname, size=size, bold=bold)
    medium_bottom = Border(bottom=Side(style="medium"))

    first = 2  # column B, matching template
    def L(idx):  # 0-based logical index -> letter
        return get_column_letter(first + idx)

    # ECCNs stamped from the covering specs (D20) add one more column,
    # each value hyperlinked to its CCL definition when the template is set
    eccn_on = any(n.eccn for n in nodes)
    eccn_tmpl = (cfg.get("links", {}).get("eccn_url_template", "")
                 if eccn_on else "")
    headers = (["Level", "Abbreviated Part Number", "Part Name", "Description",
                "COTS", "Qty (Assembly)", "Qty (Total)"] + passthrough
               + mat_headers + (["ECCN"] if eccn_on else []))
    total_cols = n_mark + len(headers)

    # ---- data-quality banner (rows 2-5 are blank in the template, so the
    # banner never shifts the title block / header rows the team knows)
    if warnings:
        lines = ["⚠ DATA QUALITY WARNINGS — verify before use:"] + [
            f"• {w}" for w in banner_lines(warnings)]
        yellow = PatternFill("solid", fgColor="FFF3C4")
        edge = Side(style="thin", color="B98900")
        box = Border(left=edge, right=edge, top=edge, bottom=edge)
        for row in range(2, 6):
            for i in range(total_cols):
                cell = ws[f"{L(i)}{row}"]
                cell.fill, cell.border = yellow, box
        c = ws["B2"]
        c.value = "\n".join(lines)
        c.font = Font(name=fontname, size=11, bold=False, color="7A4E00")
        c.alignment = Alignment(wrap_text=True, vertical="top")
        ws.merge_cells(f"B2:{L(total_cols - 1)}5")
        est = sum(len(l) // 160 + 1 for l in lines)  # rough wrap estimate
        for row in range(2, 6):
            ws.row_dimensions[row].height = max(15, est * 15 / 4 + 2)

    # ---- historical marker (row 1 is blank in the template)
    if historical:
        h = ws["B1"]
        h.value = f"⚠ HISTORICAL VERSION — {historical}"
        h.font = Font(name=fontname, size=12, bold=True, color="7A4E00")
        h.fill = PatternFill("solid", fgColor=HIST_YELLOW)
        ws.merge_cells(f"B1:{L(total_cols - 1)}1")

    # ---- title block
    def put(row, text, size=14, bold=True):
        c = ws[f"B{row}"]
        c.value, c.font = text, F(size, bold)
        ws.merge_cells(f"B{row}:{L(n_mark)}{row}")

    put(6, "Bill of Materials (BOM)", 18)
    put(7, proj["title_line"])
    src_name = (provenance or {}).get("source", "")
    src_url = (provenance or {}).get("source_url", "")
    if src_name or source_rev:
        # row 8 is a blank spacer in the template; safe to use for
        # provenance without disturbing the documented title-block rows
        if src_name and source_rev:
            row8_text = f"Source: {src_name} · rev {source_rev}"
        elif src_name:
            row8_text = f"Source: {src_name}"
        else:
            row8_text = f"Source revision: {source_rev}"
        put(8, row8_text, size=10, bold=False)
        if src_url:
            c = ws["B8"]
            c.hyperlink = src_url
            c.font = Font(name=fontname, size=10, bold=False,
                          color="0563C1", underline="single")
    put(9, proj["project_box"])
    put(10, f"System Name: {proj['system_name']}")
    put(11, f"Assembly Name {proj['assembly_number']}")
    put(12, proj["contact_name"] or "Contact Name")
    put(13, proj["contact_info"] or "Contact Info")

    # full build-provenance cell in blank row 14 (below the title block,
    # above the header band); linked to the source BOM when known
    pcell = ws["B14"]
    pcell.value = _provenance_cell(cfg, provenance)
    pcell.font = F(8)
    ws.merge_cells(f"B14:{L(total_cols - 1)}14")
    if src_url:
        pcell.hyperlink = src_url
        pcell.font = Font(name=fontname, size=8, color="0563C1",
                          underline="single")

    # ---- header band (row 16) + header row (17)
    b = ws["B16"]
    b.value, b.font, b.border = "Assembly Level", F(18, True), medium_bottom
    ws.merge_cells(f"B16:{L(n_mark - 1)}16")
    qa_idx, qt_idx = n_mark + 5, n_mark + 6
    q = ws[f"{L(qa_idx)}16"]
    q.value, q.font, q.border = "Quantity Required", F(14, True), medium_bottom
    ws.merge_cells(f"{L(qa_idx)}16:{L(qt_idx)}16")
    for i in range(total_cols):
        ws[f"{L(i)}16"].border = medium_bottom

    for i in range(n_mark):
        c = ws[f"{L(i)}17"]
        c.value, c.font, c.border = str(i + 1), F(14, True), medium_bottom
        c.alignment = Alignment(horizontal="center")
    for j, h in enumerate(headers):
        c = ws[f"{L(n_mark + j)}17"]
        c.value, c.font, c.border = h, F(14, True), medium_bottom

    # ---- data rows
    r = 18
    for n in nodes:
        desc = (n.raw.get(colcfg["description"]) or "").strip()
        if n.depth == 0:
            for i in range(n_mark):  # root: X across the band (per template example)
                ws[f"{L(i)}{r}"] = "X"
        else:
            ws[f"{L(n.depth - 1)}{r}"] = "X"
        vals = ([n.depth, n.part_number, n.display_name, desc, n.cots,
                 n.qty, n.qty_total]
                + [(n.raw.get(p) or "").strip() for p in passthrough]
                + [n.material_props.get(p, "") for p in mat_props]
                + ([n.eccn] if eccn_on else []))
        diff_fill = (PatternFill("solid", fgColor=DIFF_GREEN)
                     if n.diff else None)
        for j, v in enumerate(vals):
            c = ws[f"{L(n_mark + j)}{r}"]
            c.value = v
            c.font = F(14 if n.depth == 0 else 11, n.is_assembly)
            if diff_fill:
                c.fill = diff_fill
        if eccn_tmpl and n.eccn:  # ECCN is the last logical column (D20)
            c = ws[f"{L(n_mark + len(vals) - 1)}{r}"]
            c.hyperlink = eccn_tmpl.replace("{eccn}", quote(n.eccn, safe=""))
            c.font = Font(name=fontname, size=(14 if n.depth == 0 else 11),
                          bold=n.is_assembly, color="0563C1",
                          underline="single")
        if n.file_url:
            # Part Name is logical column index 2; make the whole cell a
            # hyperlink to the PDM viewer (xlsx can't link a substring).
            c = ws[f"{L(n_mark + 2)}{r}"]
            c.hyperlink = n.file_url
            c.font = Font(name=fontname, size=(14 if n.depth == 0 else 11),
                          bold=n.is_assembly, color="0563C1", underline="single")
        for i in range(n_mark):
            ws[f"{L(i)}{r}"].font = F(14 if n.depth == 0 else 11, True)
            ws[f"{L(i)}{r}"].alignment = Alignment(horizontal="center")
        if n.depth > 0:
            ws.row_dimensions[r].outline_level = min(n.depth, 7)
        r += 1

    # ---- widths, freeze, autofilter
    for i in range(n_mark):
        ws.column_dimensions[L(i)].width = 5.3
    for j, w in enumerate([9, 26, 62, 55, 8, 15, 12]
                          + [14] * len(passthrough) + [14] * len(mat_props)
                          + ([12] if eccn_on else [])):
        ws.column_dimensions[L(n_mark + j)].width = w
    ws.freeze_panes = "B18"
    ws.auto_filter.ref = f"{L(n_mark)}17:{L(total_cols - 1)}{r - 1}"

    wb.save(out)


# --------------------------------------------------------------------------- html

def write_html(root: BomNode, cfg: dict, src_name: str, out: Path,
               warnings: list[str], xlsx_href: str = "",
               source_rev: str = "", historical: str = "",
               current_href: str = "../../index.html",
               dashboard_href: str = "",
               provenance: dict | None = None,
               orphans: dict | None = None) -> None:
    """xlsx_href: URL/relative path to the sibling .xlsx (empty -> the
    download button is removed client-side). When publishing to GitHub or
    GitLab Pages the .xlsx is deployed next to the HTML, so a bare filename
    works on both (see PAGES_SETUP.md).

    source_rev: opaque provenance string (e.g. the input CSV's last git
    commit hash in the repo that owns it) rendered next to the source
    filename. bomgen itself has no git dependency — callers compute this
    (see template-repo/scripts/build_pages.sh) and pass it in verbatim.

    provenance: build-provenance dict (source/source_url/repo/branch/
    commit) rendered as the header <details> block; source_url also turns
    the inline source filename into a hyperlink (empty -> plain text, no
    dead link)."""
    proj = cfg["project"]
    passthrough = list(cfg["columns"].get("passthrough", []))
    matcfg = cfg.get("materials", {})
    mat_props = list(matcfg.get("properties", [])) if matcfg.get("enabled") else []
    mat_headers = [matcfg.get("labels", {}).get(p, p.replace("_", " "))
                   for p in mat_props]
    nodes = preorder(root)
    # ECCNs stamped from the covering specs (D20) render as one more
    # extra column — searchable like any passthrough column, each value
    # linked to its CCL definition when [links].eccn_url_template is set
    eccn_on = any(n.eccn for n in nodes)
    eccn_tmpl = (cfg.get("links", {}).get("eccn_url_template", "")
                 if eccn_on else "")
    extra_cols = passthrough + mat_headers + (["ECCN"] if eccn_on else [])
    data = [{
        "path": n.path, "depth": n.depth, "pn": n.part_number,
        "name": n.display_name,
        "desc": (n.raw.get(cfg["columns"]["description"]) or "").strip(),
        "cots": n.cots, "qty": n.qty, "qtyTotal": n.qty_total,
        "state": n.state, "asm": n.is_assembly,
        "file": n.filename, "fileUrl": n.file_url, "diff": n.diff,
        "extra": [(n.raw.get(p) or "").strip() for p in passthrough]
                 + [n.material_props.get(p, "") for p in mat_props]
                 + ([n.eccn] if eccn_on else []),
    } for n in nodes]

    tmpl = Path(__file__).with_name("template.html").read_text(encoding="utf-8")
    page = (tmpl
            .replace("/*__DATA__*/", json.dumps(
                {"rows": data, "extraCols": extra_cols,
                 "eccnTemplate": eccn_tmpl}, ensure_ascii=False))
            .replace("__TITLE__", html.escape(proj["title_line"]))
            .replace("__SYSTEM__", html.escape(proj["system_name"]))
            .replace("__ASSY__", html.escape(proj["assembly_number"]))
            .replace("__CONTACT__", html.escape(
                " · ".join(x for x in (proj["contact_name"], proj["contact_info"]) if x)))
            .replace("__GENERATED__", datetime.now().strftime("%Y-%m-%d %H:%M"))
            .replace("__SOURCE__", _source_link_html(
                src_name, (provenance or {}).get("source_url", "")))
            .replace("__SOURCE_REV__",
                     f" · rev <code>{html.escape(source_rev)}</code>" if source_rev else "")
            .replace("__XLSX_HREF__", html.escape(xlsx_href, quote=True))
            .replace("__DASHBOARD_HREF__", html.escape(dashboard_href, quote=True))
            .replace("__HISTORICAL__", _historical_html(historical, current_href))
            .replace("__PROVENANCE__", _provenance_html(cfg, provenance))
            .replace("__WARNBOX__", _warnbox_html(warnings))
            .replace("__ORPHANS__", _orphans_html(orphans)))
    out.write_text(page, encoding="utf-8")


def _historical_html(label: str, current_href: str) -> str:
    """Yellow page chrome for pages built from a non-current (tagged)
    version: tint the background and pin an alert bar linking to current."""
    if not label:
        return ""
    return (
        "<style>body{background:#fdf3d0}#controls{background:#fdf3d0}"
        "header{border-bottom-color:#b98900}</style>"
        '<div id="histbar" style="background:#f5d76e;color:#4a3a00;'
        'padding:8px 22px;font-weight:600">'
        f"&#9888; Historical version {html.escape(label)} — "
        f'<a href="{html.escape(current_href, quote=True)}" '
        'style="color:#4a3a00">view current</a></div>')


def _tool_commit() -> str:
    """Short git commit of the installed pdmbomgen itself. When pip installs
    from a git URL (the requirements.txt `pdmbomgen @ git+https://...@main`
    pattern), it records the exact resolved revision in the package's
    dist-info/direct_url.json — so the reports can prove WHICH pdmbomgen
    built them even though __version__ only changes at releases. Returns ""
    for editable/sdist/wheel installs, where no VCS revision was recorded."""
    try:
        from importlib.metadata import distribution
        raw = distribution("pdmbomgen").read_text("direct_url.json") or ""
        return json.loads(raw).get("vcs_info", {}).get("commit_id", "")[:7]
    except Exception:
        return ""


def _provenance_pairs(cfg: dict, prov: dict | None) -> list:
    """Build-provenance facts for the reports: which BOM file, which repo
    state, and which toolchain compiled it. Git facts (repo/branch/commit/
    source link) come from the caller via --repo/--branch/--commit/
    --source-url (bomgen stays VCS-agnostic); toolchain versions are
    determined here."""
    prov = prov or {}
    pairs = []
    if prov.get("source"):
        pairs.append(("Source BOM", prov["source"]))
    if prov.get("source_rev"):
        pairs.append(("Source data rev", prov["source_rev"]))
    if prov.get("repo"):
        pairs.append(("Repository", prov["repo"]))
    if prov.get("branch"):
        pairs.append(("Branch", prov["branch"]))
    if prov.get("commit"):
        pairs.append(("Build commit", prov["commit"]))
    pairs.append(("Config", cfg.get("_config_path") or "built-in defaults"))
    tc = _tool_commit()
    pairs.append(("bomgen", f"{__version__} ({tc})" if tc else __version__))
    pairs.append(("Python", platform.python_version()))
    try:
        import openpyxl
        pairs.append(("openpyxl", openpyxl.__version__))
    except ImportError:  # pragma: no cover
        pairs.append(("openpyxl", "(not installed)"))
    pairs.append(("Generated", datetime.now().strftime("%Y-%m-%d %H:%M")))
    return pairs


def _provenance_html(cfg: dict, prov: dict | None) -> str:
    """Collapsible <details> block for the page headers."""
    src_url = (prov or {}).get("source_url", "")
    rows = []
    for k, v in _provenance_pairs(cfg, prov):
        vv = html.escape(str(v))
        if k == "Source BOM" and src_url:
            vv = (f'<a href="{html.escape(src_url, quote=True)}" '
                  f'target="_blank" rel="noopener">{vv}</a>')
        rows.append(f"<dt>{html.escape(k)}</dt><dd>{vv}</dd>")
    return ('<details id="prov"><summary>Build provenance</summary>'
            f'<dl>{"".join(rows)}</dl></details>')


def _provenance_cell(cfg: dict, prov: dict | None) -> str:
    """One-line provenance string for a spreadsheet cell."""
    return " · ".join(f"{k}: {v}" for k, v in _provenance_pairs(cfg, prov))


def _warnbox_html(warnings: list[str]) -> str:
    if not warnings:
        return ""
    items = "".join(f"<li>{html.escape(w)}</li>"
                    for w in banner_lines(warnings))
    return ('<div id="warnbox"><strong>&#9888; Data quality warnings '
            f"— verify before use:</strong><ul>{items}</ul></div>")


def _orphans_html(orphans: dict | None) -> str:
    """Dedicated box listing every specs-table and costs-table row that
    matches no element of the PDM export — planned-ahead-of-CAD rows, or
    stale ones. Unlike the V13/V16 banner lines (counts with three
    examples, truncated past BANNER_MAX), this names each row, so the BOM
    page shows exactly what the budget expects that PDM does not yet have.
    orphans = {"specs": [{"file","specs"}...], "costs": [cost records...]}.
    Empty/None -> no box."""
    if not orphans or not (orphans.get("specs") or orphans.get("costs")):
        return ""
    rows = []
    for e in orphans.get("specs", []):
        rows.append(f"<li><code>{html.escape(e['file'])}</code> &rarr; "
                    f"{html.escape('; '.join(e['specs']))} "
                    "<span>(spec assignment)</span></li>")
    for c in orphans.get("costs", []):
        best = (f" — Best ${c['best']:,.0f}" if c.get("best") is not None
                else "")
        note = f" — {html.escape(c['note'])}" if c.get("note") else ""
        rows.append(f"<li><code>{html.escape(c['spec'])}</code>"
                    f"{html.escape(best)}{note} "
                    "<span>(costed spec)</span></li>")
    n = len(rows)
    return ('<div id="orphanbox"><strong>&#9888; Listed in the budget '
            f'tables but not in this BOM ({n} '
            f'row{"" if n == 1 else "s"}):</strong> '
            'parts planned ahead of the PDM export, or stale table rows '
            '— each resolves when the element appears in the export, or '
            'by pruning the row.'
            f'<ul>{"".join(rows)}</ul></div>')


_MC_JS = r"""
const MC = DATA.mc;
if (MC) {
  const t = MC.total, s = MC.settings;
  // upgrade the hero figure to a physics-style result: the median with
  // the +1-sigma / -1-sigma distances stacked super/subscript, unboxed
  const n$ = v => Number(v).toLocaleString(undefined, {maximumFractionDigits: 0});
  document.getElementById("herov").innerHTML =
    `${fmt$(t.p50)}<span class="pm"><span>+${n$(t.p84 - t.p50)}</span><span>−${n$(t.p50 - t.p16)}</span></span>`;
  document.getElementById("herol").textContent =
    "median total cost ±1σ (16th–84th percentile)";
  document.querySelector("#hero .hsum").insertAdjacentHTML("afterbegin",
    `${fmt$(t.p70)} at P70 (NASA budget level) · `);

  const charts = MC.charts && window.vegaEmbed;
  let h = `<div id="mcsec"><div class="mchead">Monte Carlo cost risk
    <span class="muted">n=${s.n.toLocaleString()} · seed=${s.seed} · ρ=${s.rho}
    · split-normal · numpy ${s.numpy}</span></div>
    <div class="muted mcnote">Best = median; Uncertainty = 1σ (16th/84th percentiles).</div>`;
  if (charts) h += `<div class="mccharts"><div id="mc-scurve"></div><div id="mc-drivers"></div>${
    MC.charts.sankey ? '<div id="mc-sankey"></div>' : ""}</div>`;
  const pc = v => (v * 100).toFixed(1) + "%";
  h += `<table id="mctab"><thead><tr><th>Spec</th><th>Best</th><th>σ−</th>
    <th>σ+</th><th>P50</th><th>P70</th><th>P84</th><th>Var share</th>
    <th>Clipped</th></tr></thead><tbody>`;
  for (const r of MC.specs)
    h += `<tr><td>${esc(r.spec)}</td><td class="num">${fmt$(r.best)}</td>
      <td class="num">${fmt$(r.sigmaMinus)}</td><td class="num">${fmt$(r.sigmaPlus)}</td>
      <td class="num">${fmt$(r.p50)}</td><td class="num">${fmt$(r.p70)}</td>
      <td class="num">${fmt$(r.p84)}</td><td class="num">${pc(r.share)}</td>
      <td class="num">${pc(r.clipped)}</td></tr>`;
  h += `<tr class="mctotal"><td>TOTAL</td><td class="num">${fmt$(MC.pointEstimate)}</td>
    <td class="num">${fmt$(t.p50 - t.p16)}</td><td class="num">${fmt$(t.p84 - t.p50)}</td>
    <td class="num">${fmt$(t.p50)}</td><td class="num">${fmt$(t.p70)}</td>
    <td class="num">${fmt$(t.p84)}</td><td class="num">100%</td><td></td></tr>`;
  h += `</tbody></table>`;
  const notes = [];
  if (MC.exactSpecs) notes.push(`${MC.exactSpecs} spec(s) treated as exact (no uncertainty)`);
  if (MC.excludedBest) notes.push(`cost-only, not simulated: ${fmt$(MC.excludedBest)}`);
  if (notes.length) h += `<div class="muted mcnote">${notes.join(" · ")}</div>`;
  h += `</div>`;
  document.querySelector("footer").insertAdjacentHTML("beforebegin", h);
  if (charts) {
    vegaEmbed("#mc-scurve", MC.charts.scurve, {actions: false});
    vegaEmbed("#mc-drivers", MC.charts.drivers, {actions: false});
    if (MC.charts.sankey)
      vegaEmbed("#mc-sankey", MC.charts.sankey, {actions: false});
  }
}
const TL = DATA.timeline;
if (TL) {
  const env = TL.points.length && TL.points[0].p16 != null;
  let h = `<div id="tlsec"><div class="mchead">Spend timeline</div>
    <div class="muted mcnote">Cumulative Best in GitLab-issue due-date order${
      env ? "; the band and P16/P84 are the ±1σ envelope of the simulated running total (dates treated as certain)" : ""}.</div>`;
  if (TL.chart && window.vegaEmbed) h += `<div id="tl-chart"></div>`;
  h += `<table id="tltab"><thead><tr><th>Due</th><th>Spec</th><th>Best</th>
    <th>Cumulative</th>${env ? "<th>P16</th><th>P84</th>" : ""}<th>Issue</th></tr></thead><tbody>`;
  for (const p of TL.points) {
    const iss = p.issue
      ? `<a href="${esc(p.issue)}" target="_blank" rel="noopener">${esc(p.issue.split("/").pop())}</a>` : "";
    h += `<tr><td>${esc(p.due)}</td><td>${esc(p.spec)}</td>
      <td class="num">${fmt$(p.best)}</td><td class="num">${fmt$(p.cum)}</td>
      ${env ? `<td class="num">${fmt$(p.p16)}</td><td class="num">${fmt$(p.p84)}</td>` : ""}
      <td>${iss}</td></tr>`;
  }
  h += `</tbody></table>`;
  if (TL.undatedBest)
    h += `<div class="muted mcnote">undated but costed: ${fmt$(TL.undatedBest)}
      (${TL.undatedSpecs.map(esc).join(", ")}) — link their GitLab issues or fill Due</div>`;
  h += `</div>`;
  document.querySelector("footer").insertAdjacentHTML("beforebegin", h);
  if (TL.chart && window.vegaEmbed)
    vegaEmbed("#tl-chart", TL.chart, {actions: false});
}
"""

_MC_CSS = """
#mcsec,#tlsec{margin:26px 22px 14px}
#mcsec .mchead,#tlsec .mchead{font-weight:600;font-size:15px;margin-bottom:2px}
#mcsec .mcnote,#tlsec .mcnote{margin:2px 0 8px}
#mcsec .mccharts{display:flex;flex-wrap:wrap;gap:18px;margin:10px 0}
#mctab,#tltab{font-size:12.5px;margin-top:6px}
#mctab tr.mctotal td{font-weight:600;border-top:2px solid var(--line)}
"""


def _mc_section_html(rollup: dict, bundle: str) -> str:
    """The dashboard's chart chunk, injected only when the Monte Carlo ran
    or the spend timeline exists (so a plain dashboard is unchanged, byte
    for byte, apart from timestamps). Holds the styles, the offline
    vega/vega-lite/vega-embed bundle (D16 — about 0.9 MB, the price of a
    self-contained page with no CDN), and the script that upgrades the
    hero figure to median ±1-sigma, renders the charts, and always
    writes the accessible tables."""
    mc = rollup.get("mc")
    tl = rollup.get("timeline")
    if not mc and not tl:
        return ""
    parts = [f"<style>{_MC_CSS}</style>"]
    if bundle and ((mc or {}).get("charts") or (tl or {}).get("chart")):
        # a literal "</script" inside the bundle would end the tag early
        parts.append("<script>"
                     + bundle.replace("</script", "<\\/script")
                     + "</script>")
    parts.append(f"<script>{_MC_JS}</script>")
    return "".join(parts)


def _source_link_html(src_name: str, source_url: str) -> str:
    """Return ``<code>src_name</code>`` or a hyperlinked variant.

    Follows the same "no dead link" rule used by xlsx_href / dashboard_href:
    empty source_url -> plain ``<code>``, no ``<a>``."""
    code = f'<code>{html.escape(src_name)}</code>'
    if source_url:
        return f'<a href="{html.escape(source_url, quote=True)}">{code}</a>'
    return code


def write_dashboard(rollup: dict, cfg: dict, src_name: str, out: Path,
                    warnings: list[str], budget_href: str = "",
                    bom_href: str = "", source_rev: str = "",
                    historical: str = "",
                    current_href: str = "../../dashboard.html",
                    provenance: dict | None = None,
                    orphans: dict | None = None,
                    mc_bundle: str = "") -> None:
    """Spec/RFQ budget dashboard: one self-contained page (same packaging as
    the BOM report) rolling the BOM up by spec document — stat tiles, a
    collapsible group per spec with its line items, filtering, and a download
    button for the budget .xlsx twin (relative sibling href, same rule as the
    BOM page's Excel button). Costs live in the workbook, not here — the
    dashboard shows the structural rollup the costs hang off."""
    proj = cfg["project"]
    tmpl = Path(__file__).with_name("dashboard.html").read_text(encoding="utf-8")
    page = (tmpl
            .replace("/*__DATA__*/", json.dumps(rollup, ensure_ascii=False))
            .replace("__TITLE__", html.escape(proj["title_line"]))
            .replace("__SYSTEM__", html.escape(proj["system_name"]))
            .replace("__ASSY__", html.escape(proj["assembly_number"]))
            .replace("__CONTACT__", html.escape(
                " · ".join(x for x in (proj["contact_name"], proj["contact_info"]) if x)))
            .replace("__GENERATED__", datetime.now().strftime("%Y-%m-%d %H:%M"))
            .replace("__SOURCE__", _source_link_html(
                src_name, (provenance or {}).get("source_url", "")))
            .replace("__SOURCE_REV__",
                     f" · rev <code>{html.escape(source_rev)}</code>" if source_rev else "")
            .replace("__BUDGET_XLSX_HREF__", html.escape(budget_href, quote=True))
            .replace("__BOM_HREF__", html.escape(bom_href, quote=True))
            .replace("__HISTORICAL__", _historical_html(historical, current_href))
            .replace("__PROVENANCE__", _provenance_html(cfg, provenance))
            .replace("__WARNBOX__", _warnbox_html(warnings))
            .replace("__ORPHANS__", _orphans_html(orphans))
            .replace("__MC__\n",
                     _mc_section_html(rollup, mc_bundle)))
    out.write_text(page, encoding="utf-8")


# --------------------------------------------------------------------------- cli

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="bomgen", description=__doc__)
    ap.add_argument("input", type=Path)
    tc = _tool_commit()
    ap.add_argument("--version", action="version",
                    version=f"bomgen {__version__}" + (f" ({tc})" if tc else ""))
    ap.add_argument("-c", "--config", type=Path)
    ap.add_argument("--xlsx", type=Path, nargs="?", const=True, default=None)
    ap.add_argument("--html", type=Path, nargs="?", const=True, default=None)
    ap.add_argument("--both", action="store_true")
    ap.add_argument("--xlsx-url", default=None, metavar="URL",
                    help="href for the HTML download button (default: the "
                         ".xlsx filename when both outputs land in the same "
                         "directory, as on a Pages deploy; omitted otherwise)")
    ap.add_argument("--source-rev", default="", metavar="REV",
                    help="opaque provenance string embedded in both reports "
                         "(e.g. the input file's last git commit hash: "
                         "$(git log -1 --format=%%h -- INPUT)); blank if omitted")
    ap.add_argument("--materials-cache", type=Path, default=None, metavar="PATH",
                    help="raw materials-database export (/export/raw-json) to "
                         "enrich rows from; overrides [materials].cache_file and "
                         "implies enabled=true for this run")
    ap.add_argument("--budget", type=Path, nargs="?", const=True, default=None,
                    help="write the spec/RFQ budget workbook (rollup sheet + "
                         "WAG/ROM/Quote costing template with live formulas)")
    ap.add_argument("--specs-csv", type=Path, default=None, metavar="PATH",
                    help="spec-assignment table ('File,Spec[,Note]') joined to "
                         "the BOM by filename; overrides [budget].specs_file")
    ap.add_argument("--costs-csv", type=Path, default=None, metavar="PATH",
                    help="spec-level cost table ('Spec,WAG,ROM,Quote[,Note]') "
                         "prefilling the budget workbook and dashboard; "
                         "overrides [budget].costs_file")
    ap.add_argument("--mc", action="store_true",
                    help="Monte Carlo cost-risk rollup from the costs "
                         "table's Uncertainty column (needs --budget or "
                         "--dashboard and the [mc] extra); config "
                         "equivalent: [budget].mc = true")
    ap.add_argument("--mc-samples", type=int, default=None, metavar="N",
                    help="override [budget].mc_samples (default 100000)")
    ap.add_argument("--mc-seed", type=int, default=None, metavar="S",
                    help="override [budget].mc_seed (default 0, fixed for "
                         "reproducible CI builds)")
    ap.add_argument("--mc-correlation", type=float, default=None, metavar="R",
                    help="override [budget].mc_correlation (equicorrelation "
                         "rho in [0,1), default 0.3)")
    ap.add_argument("--dashboard", type=Path, nargs="?", const=True, default=None,
                    help="write the spec/RFQ budget dashboard page (rollup of "
                         "parts grouped by spec document)")
    ap.add_argument("--diff-against", type=Path, default=None, metavar="PREV",
                    help="previous version of the input (extracted by the "
                         "caller, e.g. via git show) — rows changed/added "
                         "since it are highlighted green in every output; "
                         "removed parts are summarized in the banner")
    ap.add_argument("--historical", default="", metavar="LABEL",
                    help="mark the generated pages as a historical version "
                         "(yellow chrome + banner linking to current); LABEL "
                         "is typically the git tag, e.g. 'v0.3 (2026-07-01)'")
    ap.add_argument("--repo", default="", metavar="NAME",
                    help="repository the build ran from, for the provenance "
                         "block (e.g. douglase/pdmbomgen)")
    ap.add_argument("--branch", default="", metavar="NAME",
                    help="branch the build ran from (provenance block)")
    ap.add_argument("--commit", default="", metavar="SHA",
                    help="commit the build ran from (provenance block; may "
                         "differ from --source-rev, the input file's own "
                         "last commit)")
    ap.add_argument("--source-url", default="", metavar="URL",
                    help="link target for the source BOM path in the "
                         "provenance block (e.g. the file's blob URL on "
                         "GitHub/GitLab at the build commit)")
    ap.add_argument("--source-path", default="", metavar="PATH",
                    help="display path for the source BOM in the provenance "
                         "block (defaults to the input path; useful when "
                         "building from an extracted temp copy of the repo)")
    ap.add_argument("-o", "--outdir", type=Path, default=Path("."))
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args(argv)
    if a.mc and not (a.budget or a.dashboard):
        ap.error("--mc requires --budget or --dashboard")

    cfg = load_config(a.config)
    warnings: list[str] = []
    if a.input.suffix.lower() == ".xml":
        header, rows = read_xml(a.input, cfg, warnings)
    else:
        header, rows = read_csv(a.input)
    try:
        root = build_tree(header, rows, cfg, warnings)
    except ValidationError as e:
        print(f"bomgen: validation errors:\n{e}", file=sys.stderr)
        return 1
    derive(root, cfg)
    if a.diff_against is not None:
        apply_diff(root, a.diff_against, cfg, warnings)
    if a.materials_cache is not None:
        cfg["materials"]["enabled"] = True
        cfg["materials"]["cache_file"] = str(a.materials_cache)
    enrich_materials(root, cfg, warnings)
    bcfg = cfg.get("budget", {})
    costs = None
    cost_cols: list[str] = []
    eccn_count: int | None = None
    external_specs = False
    orphans: dict = {"specs": [], "costs": []}
    # config-given table paths resolve relative to the config file, so a
    # historical tag rebuild (-c <extracted tree>/bomgen.toml) reads the
    # tag's own tables, not today's; CLI flags resolve from cwd as typed
    base = (Path(cfg["_config_path"]).parent if cfg.get("_config_path")
            else Path("."))
    specs_path = a.specs_csv or ((base / bcfg["specs_file"])
                                 if bcfg.get("specs_file") else None)
    costs_path = a.costs_csv or ((base / bcfg["costs_file"])
                                 if bcfg.get("costs_file") else None)
    # the tables are checked whenever they are configured — not only on
    # budget builds — so a plain BOM page still warns about specs/costs
    # that match no PDM element (rows planned ahead of CAD, or stale)
    tables_configured = specs_path is not None or costs_path is not None
    if a.budget or a.dashboard or tables_configured:
        if specs_path is not None:
            if specs_path.is_file():
                orphans["specs"] = apply_spec_table(
                    root, read_spec_table(specs_path, warnings), warnings)
                external_specs = True
            else:
                warnings.append(f"V13: specs file not found: {specs_path} — "
                                "table-based spec assignment skipped")
        if costs_path is not None:
            if costs_path.is_file():
                costs, cost_cols = read_cost_table(costs_path, warnings)
                # D20: stamp per-row ECCNs from the covering specs so the
                # compiled BOM (page + workbook) carries them
                eccn_count = apply_eccn(root, costs, cost_cols, bcfg)
            else:
                warnings.append(f"V16: costs file not found: {costs_path} — "
                                "budget outputs carry no dollars")
    rollup = (budget_rollup(root, cfg, warnings, header, costs=costs,
                            cost_cols=cost_cols,
                            external_specs=external_specs)
              if (a.budget or a.dashboard or tables_configured) else None)
    if rollup is not None:
        orphans["costs"] = rollup.get("orphanCosts", [])
        rollup["diffed"] = a.diff_against is not None

    if not a.quiet:
        for w in warnings:
            print(f"warning: {w}", file=sys.stderr)
        if eccn_count is not None:
            total = sum(1 for n in preorder(root) if n.parent is not None)
            print(f"info: eccn: {eccn_count}/{total} BOM row(s) classified "
                  f"from the costs table's "
                  f"'{bcfg.get('eccn_column', 'ECCN')}' column via covering "
                  "specs; blank rows have no covering spec, or their spec "
                  "has no ECCN", file=sys.stderr)
        if rollup is not None:
            # answer "why are there no spec doc links?" straight from the
            # build log: which config was read, what the template resolved
            # to, and how many groups actually got a link.
            tmpl = cfg.get("links", {}).get("spec_url_template", "")
            src_cfg = cfg.get("_config_path") or "built-in defaults"
            n = len(rollup["specs"])
            if not tmpl:
                print(f"info: spec doc links OFF — [links].spec_url_template "
                      f"is empty ({src_cfg}); dashboard spec rows will have "
                      f"no document links", file=sys.stderr)
            elif n == 0:
                print(f"info: spec doc links configured "
                      f"(spec_url_template = {tmpl!r}, {src_cfg}) but there "
                      f"are 0 spec groups — every part is unassigned, so "
                      f"nothing to link", file=sys.stderr)
            else:
                linked = sum(1 for s in rollup["specs"] if s.get("url"))
                print(f"info: spec doc links ON "
                      f"(spec_url_template = {tmpl!r}, {src_cfg}): "
                      f"{linked}/{n} spec group(s) linked, e.g. "
                      f"{next(s['url'] for s in rollup['specs'] if s.get('url'))}",
                      file=sys.stderr)
            if rollup["costed"]:
                c = rollup["counts"]
                print(f"info: costs: {c['costedSpecs']}/{c['specs']} spec(s) "
                      f"costed, total Best ${c['totalBest']:,.0f}",
                      file=sys.stderr)
            else:
                print("info: costs: no costs file configured "
                      "([budget].costs_file / --costs-csv) — budget workbook "
                      "cost cells start blank, dashboard shows no dollars",
                      file=sys.stderr)

    prov = {"source": a.source_path or str(a.input),
            "source_rev": a.source_rev,
            "repo": a.repo, "branch": a.branch, "commit": a.commit,
            "source_url": a.source_url}

    a.outdir.mkdir(parents=True, exist_ok=True)
    stem = a.input.stem
    did = False
    xlsx_out: Path | None = None
    html_out: Path | None = None
    budget_out: Path | None = None
    # dashboard path resolved up front so the BOM page can link to it
    dash_out: Path | None = None
    if a.dashboard:
        dash_out = (a.dashboard if isinstance(a.dashboard, Path)
                    else a.outdir / f"{stem}_Dashboard.html")

    # Monte Carlo cost-risk rollup (D15): flag or [budget].mc = true; runs
    # only when a costed rollup exists and a budget output is requested.
    # V17-V21 cover every degraded path; a missing numpy never crashes.
    mc_block: dict | None = None
    mc_bundle = ""
    if a.mc_samples is not None:
        bcfg["mc_samples"] = a.mc_samples
    if a.mc_seed is not None:
        bcfg["mc_seed"] = a.mc_seed
    if a.mc_correlation is not None:
        bcfg["mc_correlation"] = a.mc_correlation
    mc_on = a.mc or bool(bcfg.get("mc"))
    charts_dir: Path | None = None
    if a.budget or a.dashboard:
        if dash_out is not None:
            charts_dir = dash_out.parent / "mc_charts"
        elif isinstance(a.budget, Path):
            charts_dir = a.budget.parent / "mc_charts"
        else:
            charts_dir = a.outdir / "mc_charts"
    w0 = len(warnings)
    if (mc_on and rollup is not None and rollup.get("costed")
            and (a.budget or a.dashboard)):
        mc_block, mc_bundle = _run_mc(rollup, bcfg, warnings, charts_dir)
        if mc_block is not None:
            rollup["mc"] = mc_block
            if not a.quiet:
                t = mc_block["total"]
                s = mc_block["settings"]
                print(f"info: mc: n={s['n']:,} seed={s['seed']} "
                      f"rho={s['rho']} -> P50 ${t['p50']:,.0f} · "
                      f"P70 ${t['p70']:,.0f} · P84 ${t['p84']:,.0f}",
                      file=sys.stderr)
    # spend timeline chart (D17): independent of the Monte Carlo — any
    # rollup with dated costs gets the cumulative cost-vs-time chart
    if (rollup is not None and rollup.get("timeline")
            and charts_dir is not None):
        mc_bundle = _render_timeline_chart(rollup["timeline"], warnings,
                                           charts_dir, mc_bundle)
    if not a.quiet:  # V17-V22 arrive after the main warning pass
        for w in warnings[w0:]:
            print(f"warning: {w}", file=sys.stderr)

    def _sibling(target: Path | None, of: Path) -> str:
        return (target.name if target is not None
                and target.resolve().parent == of.resolve().parent else "")
    if a.xlsx or a.both:
        xlsx_out = a.xlsx if isinstance(a.xlsx, Path) else a.outdir / f"{stem}_BOM.xlsx"
        write_excel(root, cfg, xlsx_out, warnings, source_rev=a.source_rev,
                    historical=a.historical, provenance=prov)
        did = True
        if not a.quiet:
            print(f"wrote {xlsx_out}")
    if a.html or a.both:
        p = a.html if isinstance(a.html, Path) else a.outdir / f"{stem}_BOM.html"
        href = a.xlsx_url
        if href is None:
            # sibling .xlsx from the same run -> relative link survives any
            # hosting root (GitHub Pages, GitLab Pages, file://, S3, ...)
            href = _sibling(xlsx_out, p)
        write_html(root, cfg, a.input.name, p, warnings, xlsx_href=href,
                  source_rev=a.source_rev, historical=a.historical,
                  dashboard_href=_sibling(dash_out, p), provenance=prov,
                  orphans=orphans)
        html_out = p
        did = True
        if not a.quiet:
            print(f"wrote {p}")
    if a.budget:
        budget_out = (a.budget if isinstance(a.budget, Path)
                      else a.outdir / f"{stem}_Budget.xlsx")
        write_budget_xlsx(rollup, cfg, a.input.name, budget_out, warnings,
                          source_rev=a.source_rev, historical=a.historical,
                          provenance=prov, mc=mc_block)
        did = True
        if not a.quiet:
            print(f"wrote {budget_out}")
    if a.dashboard:
        # relative sibling links, same rule as the BOM page's xlsx button
        write_dashboard(rollup, cfg, a.input.name, dash_out, warnings,
                        budget_href=_sibling(budget_out, dash_out),
                        bom_href=_sibling(html_out, dash_out),
                        source_rev=a.source_rev, historical=a.historical,
                        provenance=prov, orphans=orphans,
                        mc_bundle=mc_bundle)
        did = True
        if not a.quiet:
            print(f"wrote {dash_out}")
    if not did:
        print("bomgen: nothing to do (use --xlsx, --html, --both, --budget, "
              "or --dashboard)", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
