"""Shared I/O, discovery, threshold loading, and zero-dependency XLSX reading utilities."""

from __future__ import annotations

import csv
import json
import math
import os
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

try:
    import numpy as np
except ImportError:  # pragma: no cover
    np = None  # type: ignore

SKILL_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_THRESHOLDS_PATH = SKILL_ROOT / "references" / "thresholds.json"

DEFAULT_SEARCH_ROOTS = [
    "/input",
    "/app/environment",
    "/input/environment",
    "/environment",
    "./environment",
]

IGNORED_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv", ".ipynb_checkpoints"}


def safe_json_value(obj: Any) -> Any:
    """Recursively sanitize values for strict JSON serialization (NaN/Inf -> None)."""
    if obj is None:
        return None
    if isinstance(obj, bool):
        return obj
    if isinstance(obj, (int, str)):
        return obj
    if isinstance(obj, float):
        if math.isnan(obj) or math.isinf(obj):
            return None
        return obj
    if np is not None:
        if isinstance(obj, (np.bool_,)):
            return bool(obj)
        if isinstance(obj, (np.integer,)):
            return int(obj)
        if isinstance(obj, (np.floating,)):
            val = float(obj)
            return None if (math.isnan(val) or math.isinf(val)) else val
        if isinstance(obj, np.ndarray):
            return [safe_json_value(x) for x in obj.tolist()]
    if isinstance(obj, Path):
        return str(obj)
    if isinstance(obj, dict):
        return {str(k): safe_json_value(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [safe_json_value(x) for x in obj]
    if isinstance(obj, set):
        return [safe_json_value(x) for x in sorted(obj, key=lambda x: str(x))]
    return str(obj)


def dump_json(obj: Any, out_path: Optional[str | Path] = None, indent: int = 2) -> str:
    """Serialize object safely as UTF-8 JSON and optionally write to file."""
    cleaned = safe_json_value(obj)
    text = json.dumps(cleaned, ensure_ascii=False, indent=indent)
    if out_path is not None:
        p = Path(out_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text + "\n", encoding="utf-8")
    return text


def sample_key(value: str) -> str:
    """Strip an actual trace extension only. Keep identifiers such as specimen.02."""
    value = value.strip()
    if Path(value).suffix.lower() in {".csv", ".tsv", ".txt", ".asc", ".dat"}:
        return Path(value.replace(chr(92), "/")).stem
    return value


def read_text_auto(path: str | Path) -> Tuple[str, str]:
    """Read text file trying common encodings; returns (text, encoding_used)."""
    p = Path(path)
    raw = p.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16"), "utf-16"
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8-replace"


def load_thresholds(custom_path: Optional[str | Path] = None) -> Dict[str, Any]:
    """Load threshold configuration from references/thresholds.json or custom JSON path."""
    path = Path(custom_path) if custom_path else DEFAULT_THRESHOLDS_PATH
    text, _ = read_text_auto(path)
    return json.loads(text)


def col_letters_to_index(letters: str) -> int:
    """Convert Excel column letters (e.g. 'A' -> 0, 'AA' -> 26) to 0-based index."""
    idx = 0
    for ch in letters.upper():
        if "A" <= ch <= "Z":
            idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx - 1


def index_to_col_letters(idx: int) -> str:
    """Convert 0-based column index to Excel column letters."""
    n = idx + 1
    out = []
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out.append(chr(ord("A") + rem))
    return "".join(reversed(out))


_CELL_REF_RE = re.compile(r"^([A-Za-z]+)(\d+)$")


def parse_cell_ref(ref: str) -> Tuple[int, int]:
    """Parse 'B12' into 0-based (row_idx, col_idx)."""
    m = _CELL_REF_RE.match(ref.strip())
    if not m:
        return (0, 0)
    col_str, row_str = m.groups()
    return (int(row_str) - 1, col_letters_to_index(col_str))


def _read_xlsx_stdlib(path: Path, target_sheets: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    """Zero-dependency .xlsx parser using zipfile + xml.etree.ElementTree."""
    with zipfile.ZipFile(path, "r") as zf:
        names_set = set(zf.namelist())

        # 1. Shared strings
        shared_strings: List[str] = []
        if "xl/sharedStrings.xml" in names_set:
            ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in ss_root.iter():
                if si.tag.endswith("}si") or si.tag == "si":
                    parts = [t.text or "" for t in si.iter() if t.tag.endswith("}t") or t.tag == "t"]
                    shared_strings.append("".join(parts))

        # 2. Workbook sheets & relationships
        wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
        rels_map: Dict[str, str] = {}
        if "xl/_rels/workbook.xml.rels" in names_set:
            rels_root = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
            for rel in rels_root:
                rid = rel.attrib.get("Id", "")
                target = rel.attrib.get("Target", "")
                if target.startswith("/"):
                    target_norm = target.lstrip("/")
                elif target.startswith("xl/"):
                    target_norm = target
                else:
                    target_norm = f"xl/{target}"
                rels_map[rid] = target_norm

        sheet_entries: List[Tuple[str, str]] = []
        for elem in wb_root.iter():
            if elem.tag.endswith("}sheet") or elem.tag == "sheet":
                sname = elem.attrib.get("name", "Sheet")
                rid = None
                for k, v in elem.attrib.items():
                    if k.endswith("}id") or k == "r:id":
                        rid = v
                        break
                target_path = rels_map.get(rid or "", "")
                if target_path and target_path in names_set:
                    sheet_entries.append((sname, target_path))

        if not sheet_entries:
            # Fallback to sorted worksheet xml paths
            ws_files = sorted(
                n for n in names_set if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")
            )
            sheet_entries = [(Path(wf).stem, wf) for wf in ws_files]

        sheets_out: List[Dict[str, Any]] = []
        for sname, spath in sheet_entries:
            if target_sheets and sname not in target_sheets:
                continue
            sroot = ET.fromstring(zf.read(spath))
            merged_cells: List[str] = []
            cells_by_rc: Dict[Tuple[int, int], Any] = {}
            formulas: List[Dict[str, str]] = []
            max_r = -1
            max_c = -1
            cur_row = 0

            for elem in sroot.iter():
                tag = elem.tag.split("}")[-1]
                if tag == "mergeCell":
                    ref = elem.attrib.get("ref", "")
                    if ref:
                        merged_cells.append(ref)
                elif tag == "row":
                    r_attr = elem.attrib.get("r")
                    if r_attr and r_attr.isdigit():
                        row_r_idx = int(r_attr) - 1
                        cur_row = row_r_idx + 1
                    else:
                        row_r_idx = cur_row
                        cur_row += 1
                    cur_col = 0
                    for ce in elem:
                        if ce.tag.split("}")[-1] != "c":
                            continue
                        ref = ce.attrib.get("r", "")
                        ctype = ce.attrib.get("t", "")
                        if ref:
                            r_idx, c_idx = parse_cell_ref(ref)
                            cur_col = c_idx + 1
                        else:
                            r_idx, c_idx = row_r_idx, cur_col
                            cur_col += 1
                            ref = f"{index_to_col_letters(c_idx)}{r_idx + 1}"

                        f_text: Optional[str] = None
                        f_type: str = ""
                        f_si: str = ""
                        v_text: Optional[str] = None
                        is_text: Optional[str] = None

                        for child in ce:
                            ctag = child.tag.split("}")[-1]
                            if ctag == "f":
                                f_text = child.text or ""
                                f_type = child.attrib.get("t", "")
                                f_si = child.attrib.get("si", "")
                            elif ctag == "v":
                                v_text = child.text
                            elif ctag == "is":
                                t_parts = [t.text or "" for t in child.iter() if t.tag.split("}")[-1] == "t"]
                                is_text = "".join(t_parts)

                        formula_str: Optional[str] = None
                        if f_text is not None:
                            if not f_text.strip() and f_type == "shared":
                                formula_str = f"=(shared_formula_si={f_si})"
                            else:
                                formula_str = f"={f_text}"

                        val: Any = ""
                        if ctype == "s" and v_text is not None:
                            try:
                                val = shared_strings[int(v_text)]
                            except (ValueError, IndexError):
                                val = v_text
                        elif ctype == "inlineStr":
                            val = is_text if is_text is not None else ""
                        elif ctype == "b" and v_text is not None:
                            val = "TRUE" if v_text == "1" else "FALSE"
                        elif ctype in ("str", "e") and v_text is not None:
                            val = v_text
                        elif v_text is not None:
                            val = v_text
                        elif formula_str is not None:
                            val = formula_str

                        if formula_str is not None:
                            formulas.append(
                                {
                                    "cell": ref,
                                    "formula": formula_str,
                                    "cached_value": "" if v_text is None else str(val),
                                }
                            )

                        cells_by_rc[(r_idx, c_idx)] = "" if val is None else str(val)
                        if r_idx > max_r:
                            max_r = r_idx
                        if c_idx > max_c:
                            max_c = c_idx

            if max_r < 0 or max_c < 0:
                rows_raw: List[List[str]] = []
            else:
                rows_raw = [[cells_by_rc.get((r, c), "") for c in range(max_c + 1)] for r in range(max_r + 1)]

            sheets_out.append(
                {
                    "name": sname,
                    "n_rows": len(rows_raw),
                    "n_cols": (max_c + 1) if max_c >= 0 else 0,
                    "merged_cells": merged_cells,
                    "formula_count": len(formulas),
                    "formulas": formulas,
                    "sample_formulas": formulas[:15],
                    "comments": [],
                    "rows_raw": rows_raw,
                }
            )

    return {"backend": "stdlib_zip_xml", "path": str(path), "sheets": sheets_out}


def read_xlsx_workbook(path: str | Path, target_sheets: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    """Read all (or selected) sheets of an .xlsx workbook, preserving formulas & merged ranges."""
    p = Path(path)
    try:
        import openpyxl  # type: ignore
    except ImportError:
        return _read_xlsx_stdlib(p, target_sheets=target_sheets)

    try:
        return _read_openpyxl(p, target_sheets, openpyxl)
    except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
        raw = _read_xlsx_stdlib(p, target_sheets)
        raw["warning"] = f"openpyxl failed, using raw XML: {exc}"
        return raw


def _read_openpyxl(p, target_sheets, openpyxl):
    wb_f = openpyxl.load_workbook(p, data_only=False, read_only=False)
    wb_v = openpyxl.load_workbook(p, data_only=True, read_only=False)
    sheets_out: List[Dict[str, Any]] = []
    for sname in wb_f.sheetnames:
        if target_sheets and sname not in target_sheets:
            continue
        ws_f = wb_f[sname]
        ws_v = wb_v[sname]
        max_r = ws_f.max_row or 0
        max_c = ws_f.max_column or 0
        rows_raw: List[List[str]] = []
        formulas: List[Dict[str, str]] = []
        comments: List[Dict[str, str]] = []
        for r in range(1, max_r + 1):
            row_vals: List[str] = []
            for c in range(1, max_c + 1):
                cf = ws_f.cell(row=r, column=c)
                cv = ws_v.cell(row=r, column=c)
                raw_f = cf.value
                raw_v = cv.value
                if isinstance(raw_f, str) and raw_f.startswith("="):
                    formulas.append(
                        {
                            "cell": cf.coordinate,
                            "formula": raw_f,
                            "cached_value": "" if raw_v is None else str(raw_v),
                        }
                    )
                    disp = raw_v if raw_v is not None else raw_f
                else:
                    disp = raw_v if raw_v is not None else raw_f
                if cf.comment is not None:
                    comments.append({"cell": cf.coordinate, "comment": cf.comment.text})
                row_vals.append("" if disp is None else str(disp))
            rows_raw.append(row_vals)
        sheets_out.append(
            {
                "name": sname,
                "n_rows": len(rows_raw),
                "n_cols": max_c,
                "merged_cells": [str(rng) for rng in ws_f.merged_cells.ranges],
                "formula_count": len(formulas),
                "formulas": formulas,
                "sample_formulas": formulas[:15],
                "comments": comments[:20],
                "rows_raw": rows_raw,
            }
        )
    wb_f.close()
    wb_v.close()
    return {"backend": "openpyxl", "path": str(p), "sheets": sheets_out}


def read_delimited_rows(path: str | Path) -> Dict[str, Any]:
    """Read CSV/TSV file as raw strings, auto-detecting delimiter and encoding."""
    p = Path(path)
    text, enc = read_text_auto(p)
    lines = text.splitlines()
    sample = "\n".join(lines[:20])
    delimiter = "\t" if p.suffix.lower() == ".tsv" else ","
    if sample.strip():
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",\t;|")
            delimiter = dialect.delimiter
        except csv.Error:
            if "\t" in sample and sample.count("\t") >= sample.count(","):
                delimiter = "\t"
            elif ";" in sample and "," not in sample:
                delimiter = ";"
    reader = csv.reader(lines, delimiter=delimiter)
    rows = [row for row in reader]
    return {
        "encoding": enc,
        "delimiter": delimiter,
        "rows_raw": rows,
        "n_rows": len(rows),
        "n_cols": max((len(r) for r in rows), default=0),
    }


def _classify_extension(p: Path) -> str:
    ext = p.suffix.lower()
    if ext in (".xlsx", ".xlsm", ".xls"):
        return "workbook"
    if ext in (".csv", ".tsv"):
        return "tabular"
    if ext in (".txt", ".dat", ".asc"):
        return "trace_or_text"
    if ext == ".mat":
        return "matlab_data"
    if ext == ".m":
        return "matlab_script"
    if ext == ".pdf":
        return "pdf"
    if ext in (".json", ".yaml", ".yml"):
        return "metadata_or_config"
    if ext in (".md", ".rst"):
        return "document"
    if ext in (".py", ".r", ".ipynb"):
        return "code"
    if ext in (".png", ".jpg", ".jpeg", ".svg"):
        return "image"
    return "other"


def discover_inputs(explicit_paths: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    """Read-only inventory of candidate input directories, case.json, task.md, and files."""
    candidates: List[Path] = []
    if explicit_paths:
        candidates.extend(Path(p) for p in explicit_paths)
    else:
        candidates.extend(Path(p) for p in DEFAULT_SEARCH_ROOTS)
        # Also include current directory if not covered
        candidates.append(Path("."))

    seen_files = set()
    seen_real: set[str] = set()
    scanned_roots: List[str] = []
    files: List[Dict[str, Any]] = []
    by_kind: Dict[str, int] = {}
    case_json_path: Optional[str] = None
    case_summary: Optional[Dict[str, Any]] = None
    task_md_path: Optional[str] = None
    resources_yaml_path: Optional[str] = None

    for root in candidates:
        if not root.exists():
            continue
        real_root = str(root.resolve())
        if real_root in seen_real:
            continue
        seen_real.add(real_root)
        scanned_roots.append(str(root))

        if root.is_file():
            iter_paths: Iterable[Path] = [root]
        else:
            collected: List[Path] = []
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = sorted(d for d in dirnames if d not in IGNORED_DIRS)
                for fn in sorted(filenames):
                    collected.append(Path(dirpath) / fn)
            iter_paths = collected

        for fp in iter_paths:
            if fp.resolve() in seen_files:
                continue
            seen_files.add(fp.resolve())
            kind = _classify_extension(fp)
            by_kind[kind] = by_kind.get(kind, 0) + 1
            size = fp.stat().st_size if fp.exists() else 0
            rec = {
                "path": str(fp),
                "name": fp.name,
                "ext": fp.suffix.lower(),
                "kind": kind,
                "size_bytes": size,
            }
            files.append(rec)

            lname = fp.name.lower()
            if lname == "case.json" and case_json_path is None:
                case_json_path = str(fp)
                try:
                    txt, _ = read_text_auto(fp)
                    cobj = json.loads(txt)
                    case_summary = {
                        "case_id": cobj.get("case_id") or cobj.get("id"),
                        "top_keys": sorted(cobj.keys()),
                        "has_output_contract": "output_contract" in cobj,
                        "output_contract": cobj.get("output_contract"),
                    }
                except Exception as exc:
                    case_summary = {"parse_error": str(exc)}
            elif lname == "task.md" and task_md_path is None:
                task_md_path = str(fp)
            elif lname == "resources.yaml" and resources_yaml_path is None:
                resources_yaml_path = str(fp)

    # Summarize homogeneous batch directories (>=5 files with same ext in one directory)
    dir_ext_groups: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for rec in files:
        parent_dir = str(Path(rec["path"]).parent)
        dir_ext_groups.setdefault((parent_dir, rec["ext"]), []).append(rec)

    batch_clusters: set[Tuple[str, str]] = set()
    batch_directories: List[Dict[str, Any]] = []
    always_key_kinds = {"workbook", "pdf", "matlab_data", "matlab_script", "metadata_or_config", "document"}
    for (pdir, ext), items in sorted(dir_ext_groups.items()):
        sample_kind = items[0]["kind"]
        if len(items) >= 5 and sample_kind not in always_key_kinds:
            batch_clusters.add((pdir, ext))
            batch_directories.append(
                {
                    "dir": pdir,
                    "ext": ext,
                    "kind": sample_kind,
                    "count": len(items),
                    "sample_files": [x["name"] for x in items[:5]],
                }
            )

    key_files = [rec for rec in files if (str(Path(rec["path"]).parent), rec["ext"]) not in batch_clusters]

    return {
        "scanned_roots": scanned_roots,
        "total_files": len(files),
        "counts_by_kind": by_kind,
        "case_json_path": case_json_path,
        "case_summary": case_summary,
        "task_md_path": task_md_path,
        "resources_yaml_path": resources_yaml_path,
        "batch_directories": batch_directories,
        "key_files": key_files,
        "files": files,
    }
