"""Cross-source numeric/ID reconciliation and read-only deliverable contract auditing."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from io_utils import (
    load_thresholds,
    read_delimited_rows,
    read_text_auto,
    read_xlsx_workbook,
    sample_key,
)

PLACEHOLDER_RE = re.compile(r"\b(TODO|TBD|FIXME|PLACEHOLDER|LOREM IPSUM)\b|<fill\s+in>", re.IGNORECASE)
EDITABLE_EXTS = {".docx", ".pptx", ".xlsx", ".tex", ".svg"}
PREVIEW_EXTS = {".pdf", ".png"}


def _extract_ids_and_values(
    source: Path,
    id_col: Optional[str] = None,
    val_col: Optional[str] = None,
    sheet: Optional[str] = None,
) -> Dict[str, Any]:
    """Load IDs (and optional numeric values) from directory of traces, CSV/TSV, XLSX, or JSON."""
    if source.is_dir():
        stems = [
            fp.stem
            for fp in sorted(source.rglob("*"))
            if fp.is_file() and fp.suffix.lower() in {".csv", ".tsv", ".txt", ".dat", ".asc"}
        ]
        return {"ids": stems, "values": {}, "mode": "dir_stems"}

    ext = source.suffix.lower()
    if ext == ".json":
        txt, _ = read_text_auto(source)
        obj = json.loads(txt)
        if isinstance(obj, dict):
            vals: Dict[str, float] = {}
            for k, v in obj.items():
                if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v)):
                    vals[str(k)] = float(v)
            return {"ids": list(obj.keys()), "values": vals, "mode": "json_dict"}
        if isinstance(obj, list):
            return {"ids": [str(x) for x in obj], "values": {}, "mode": "json_list"}
        return {"ids": [], "values": {}, "mode": "json_other"}

    if ext in (".xlsx", ".xlsm"):
        wb = read_xlsx_workbook(source, target_sheets=[sheet] if sheet else None)
        if sheet and not wb["sheets"]:
            raise ValueError(f"Missing sheet {sheet} in {source}")
        rows = wb["sheets"][0]["rows_raw"] if wb["sheets"] else []
    else:
        rows = read_delimited_rows(source)["rows_raw"]

    if len(rows) < 2:
        return {"ids": [], "values": {}, "mode": "empty_table"}

    requested = [v for v in (id_col, val_col) if v]
    header = next(
        (i for i, r in enumerate(rows) if all([h.strip() for h in r].count(k) == 1 for k in requested)), None
    )
    if header is None:
        raise ValueError(f"No unique columns {requested} in {source}")
    headers = [h.strip() for h in rows[header]]
    id_idx = headers.index(id_col) if id_col else 0
    val_idx = headers.index(val_col) if val_col else None
    positions = {}
    ids: List[str] = []
    values: Dict[str, float] = {}
    for rownum, r in enumerate(rows[header + 1 :], header + 2):
        if id_idx >= len(r):
            continue
        k = r[id_idx].strip()
        if not k:
            continue
        k_norm = sample_key(k)
        positions.setdefault(k_norm, []).append(rownum)
        ids.append(k_norm)
        if val_idx is not None and val_idx < len(r):
            try:
                v = float(r[val_idx].strip())
                if math.isfinite(v):
                    values[k_norm] = v
            except ValueError:
                pass
    return {"ids": ids, "values": values, "rows": positions, "mode": "table"}


def reconcile_sources(
    left_path: str | Path,
    right_path: str | Path,
    left_id_col: Optional[str] = None,
    right_id_col: Optional[str] = None,
    left_val_col: Optional[str] = None,
    right_val_col: Optional[str] = None,
    left_sheet: Optional[str] = None,
    right_sheet: Optional[str] = None,
    rel_tol: Optional[float] = None,
    abs_tol: Optional[float] = None,
    thresholds_path: Optional[str | Path] = None,
) -> Dict[str, Any]:
    """Reconcile IDs and optional numeric columns across two files/directories, flagging 10^k unit mismatches."""
    thresholds = load_thresholds(thresholds_path)
    rcfg = thresholds.get("reconciliation", {})
    r_tol = float(rel_tol if rel_tol is not None else rcfg.get("default_rel_tol", 0.02))
    a_tol = float(abs_tol if abs_tol is not None else rcfg.get("default_abs_tol", 1e-6))
    unit_factors = [
        float(x) for x in rcfg.get("unit_ratio_alert_factors", [0.001, 0.01, 0.1, 10.0, 100.0, 1000.0])
    ]
    unit_rel_tol = float(rcfg.get("unit_ratio_rel_tol", 0.05))

    left = _extract_ids_and_values(Path(left_path), left_id_col, left_val_col, left_sheet)
    right = _extract_ids_and_values(Path(right_path), right_id_col, right_val_col, right_sheet)

    l_ids = left["ids"]
    r_ids = right["ids"]
    l_set, r_set = set(l_ids), set(r_ids)

    def _dups(seq: List[str]) -> List[str]:
        seen: set[str] = set()
        dups: set[str] = set()
        for item in seq:
            if item in seen:
                dups.add(item)
            seen.add(item)
        return sorted(dups)

    id_reconcile = {
        "n_left": len(l_ids),
        "n_right": len(r_ids),
        "n_matched": len(l_set & r_set),
        "only_in_left": sorted(l_set - r_set),
        "only_in_right": sorted(r_set - l_set),
        "duplicates_left": _dups(l_ids),
        "duplicates_right": _dups(r_ids),
    }

    numeric_comparisons: List[Dict[str, Any]] = []
    unit_alerts: List[Dict[str, Any]] = []
    l_vals: Dict[str, float] = left["values"]
    r_vals: Dict[str, float] = right["values"]

    ambiguous = set(id_reconcile["duplicates_left"] + id_reconcile["duplicates_right"])
    if l_vals or r_vals or left_val_col or right_val_col:
        for key in sorted(l_set | r_set):
            if key in ambiguous or (key not in l_vals and key not in r_vals):
                numeric_comparisons.append(
                    {"key": key, "status": "duplicate_key" if key in ambiguous else "no_numeric_pair"}
                )
                continue
            if key not in l_vals:
                numeric_comparisons.append({"key": key, "status": "missing_in_left", "right": r_vals[key]})
                continue
            if key not in r_vals:
                numeric_comparisons.append({"key": key, "status": "missing_in_right", "left": l_vals[key]})
                continue
            lv, rv = l_vals[key], r_vals[key]
            adiff = abs(lv - rv)
            denom = max(abs(lv), abs(rv), 1e-12)
            rdiff = adiff / denom
            passed = (adiff <= a_tol) or (rdiff <= r_tol)

            suspected_factor = None
            if abs(rv) > 1e-12 and abs(lv) > 1e-12 and not passed:
                ratio = lv / rv
                for fac in unit_factors:
                    if abs(ratio - fac) / fac <= unit_rel_tol:
                        suspected_factor = fac
                        break

            status = (
                "match" if passed else ("unit_scale_mismatch_suspected" if suspected_factor else "mismatch")
            )
            rec = {
                "key": key,
                "left": lv,
                "right": rv,
                "abs_diff": adiff,
                "rel_diff": rdiff,
                "status": status,
                "suspected_scale_factor_left_over_right": suspected_factor,
            }
            numeric_comparisons.append(rec)
            if suspected_factor is not None:
                unit_alerts.append(rec)

    for item in numeric_comparisons:
        item.update(
            left_rows=left.get("rows", {}).get(item["key"]), right_rows=right.get("rows", {}).get(item["key"])
        )
    return {
        "left_path": str(left_path),
        "right_path": str(right_path),
        "id_reconciliation": id_reconcile,
        "numeric_summary": {
            "n_compared": sum("abs_diff" in c for c in numeric_comparisons),
            "n_match": sum(1 for c in numeric_comparisons if c["status"] == "match"),
            "n_mismatch": sum(1 for c in numeric_comparisons if c["status"] == "mismatch"),
            "n_unit_scale_alerts": len(unit_alerts),
        },
        "unit_scale_alerts": unit_alerts,
        "numeric_comparisons": numeric_comparisons,
    }


def _check_json_type(val: Any, expected: str) -> bool:
    et = expected.lower()
    if et == "null":
        return val is None
    if et == "string":
        return isinstance(val, str)
    if et == "number":
        return isinstance(val, (int, float)) and not isinstance(val, bool)
    if et == "integer":
        return isinstance(val, int) and not isinstance(val, bool)
    if et == "boolean":
        return isinstance(val, bool)
    if et == "array":
        return isinstance(val, list)
    if et == "object":
        return isinstance(val, dict)
    return True


def _validate_against_contract(
    result_obj: Dict[str, Any], contract: Any, prefix: str = ""
) -> Tuple[List[str], List[str]]:
    errors: List[str] = []
    warnings: List[str] = []
    if isinstance(contract, list) and all(isinstance(k, str) for k in contract):
        contract = {"required": contract}
    if not isinstance(contract, dict):
        return [], [f"Unsupported contract shape at {prefix or 'root'}"]
    if (
        isinstance(contract.get("properties"), dict)
        or isinstance(contract.get("required"), list)
        or isinstance(contract.get("type"), (str, list))
        or isinstance(contract.get("enum"), list)
        and len(contract) == 1
        or set(contract).intersection({"$ref", "oneOf", "anyOf", "allOf"})
    ):

        def visit(value, spec, path):
            if not isinstance(spec, dict):
                warnings.append(f"Review specification manually at {path}")
                return
            unsupported = set(spec) & {
                "$ref",
                "oneOf",
                "anyOf",
                "allOf",
                "pattern",
                "if",
                "not",
                "contains",
                "uniqueItems",
                "format",
                "patternProperties",
            }
            if unsupported:
                warnings.append(f"Review {sorted(unsupported)} at {path}")
            types = spec.get("type", [])
            if isinstance(types, str):
                types = [types]
            if types and not any(_check_json_type(value, t) for t in types):
                errors.append(f"Type mismatch at {path}: expected {types}, got {type(value).__name__}")
                return
            if "enum" in spec and value not in spec["enum"]:
                errors.append(f"Value outside enum at {path}")
            if "const" in spec and value != spec["const"]:
                errors.append(f"Wrong constant at {path}")
            if isinstance(value, dict):
                props = spec.get("properties", {})
                for k in spec.get("required", []):
                    if k not in value:
                        errors.append(f"Missing required field: {path}.{k}")
                    elif value[k] in (None, "", [], {}):
                        warnings.append(f"Empty required field: {path}.{k}")
                for k, v in value.items():
                    child = props.get(k, spec.get("additionalProperties", True))
                    if child is False:
                        errors.append(f"Unexpected field: {path}.{k}")
                    elif child is not True:
                        visit(v, child, f"{path}.{k}")
            if isinstance(value, list):
                if not spec.get("minItems", 0) <= len(value) <= spec.get("maxItems", math.inf):
                    errors.append(f"Array length at {path}")
                if "items" in spec:
                    for i, item in enumerate(value):
                        visit(item, spec["items"], f"{path}[{i}]")
            if isinstance(value, str) and not spec.get("minLength", 0) <= len(value) <= spec.get(
                "maxLength", math.inf
            ):
                errors.append(f"String length at {path}")
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                if not spec.get("minimum", -math.inf) <= value <= spec.get("maximum", math.inf):
                    errors.append(f"Out of range at {path}")

        visit(result_obj, contract, prefix or "$")
        return errors, warnings

    # Case 2: Example / dict-of-fields contract
    for k, spec in contract.items():
        if k not in result_obj:
            errors.append(f"Missing output_contract field: {prefix}{k}")
        elif isinstance(spec, dict) and isinstance(result_obj[k], dict):
            sub_e, sub_w = _validate_against_contract(result_obj[k], spec, prefix=f"{prefix}{k}.")
            errors.extend(sub_e)
            warnings.extend(sub_w)
        elif result_obj[k] is None or result_obj[k] == "" or result_obj[k] == []:
            warnings.append(f"Contract field is empty/null: {prefix}{k}")
    return errors, warnings


def _find_placeholders(obj: Any, path: str = "") -> List[str]:
    hits: List[str] = []
    if isinstance(obj, str):
        if PLACEHOLDER_RE.search(obj):
            hits.append(f"{path or 'root'}: {obj[:80]}")
    elif isinstance(obj, dict):
        for k, v in obj.items():
            hits.extend(_find_placeholders(v, f"{path}.{k}" if path else str(k)))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            hits.extend(_find_placeholders(v, f"{path}[{i}]"))
    return hits


def check_deliverables(
    output_dir: str | Path,
    case_json_path: Optional[str | Path] = None,
) -> Dict[str, Any]:
    """Strictly read-only audit of /app/output deliverables, result.json contract, provenance, and previews."""
    out_p = Path(output_dir)
    errors: List[str] = []
    warnings: List[str] = []
    checks: Dict[str, Any] = {"output_dir": str(out_p)}

    if not out_p.exists() or not out_p.is_dir():
        return {
            "overall_status": "FAIL",
            "errors": [f"Output directory does not exist: {out_p}"],
            "warnings": [],
            "checks": checks,
        }

    all_files = sorted(fp for fp in out_p.rglob("*") if fp.is_file())
    checks["output_files"] = [str(fp.relative_to(out_p)) for fp in all_files]
    empty_files = [str(fp.relative_to(out_p)) for fp in all_files if fp.stat().st_size == 0]
    if empty_files:
        errors.append(f"Empty (0-byte) output files found: {empty_files}")

    # Editable artifacts preview check
    editable = [fp for fp in all_files if fp.suffix.lower() in EDITABLE_EXTS]
    previews = [fp for fp in all_files if fp.suffix.lower() in PREVIEW_EXTS]
    checks["editable_artifacts"] = [str(fp.relative_to(out_p)) for fp in editable]
    checks["rendered_previews"] = [str(fp.relative_to(out_p)) for fp in previews]
    if editable and not previews:
        errors.append("Editable artifacts present in output_dir without rendered PDF/PNG previews.")

    result_path = out_p / "result.json"
    if not result_path.exists():
        errors.append("Missing required result.json in output directory.")
        return {
            "overall_status": "FAIL",
            "errors": errors,
            "warnings": warnings,
            "checks": checks,
        }

    try:
        res_txt, _ = read_text_auto(result_path)

        def unique(pairs):
            record = dict(pairs)
            if len(record) != len(pairs):
                raise ValueError("Duplicate JSON keys")
            return record

        def finite(token):
            val = float(token)
            if not math.isfinite(val):
                raise ValueError(f"Nonfinite value {token}")
            return val

        res_obj = json.loads(res_txt, object_pairs_hook=unique, parse_constant=finite, parse_float=finite)
        checks["result_json_valid"] = True
    except Exception as exc:
        errors.append(f"Invalid result.json: {exc}")
        return {
            "overall_status": "FAIL",
            "errors": errors,
            "warnings": warnings,
            "checks": checks,
        }

    if not isinstance(res_obj, dict):
        errors.append("result.json root must be a JSON object.")
        return {
            "overall_status": "FAIL",
            "errors": errors,
            "warnings": warnings,
            "checks": checks,
        }

    checks["result_top_keys"] = sorted(res_obj.keys())
    checks["status_field"] = res_obj.get("status")

    # Placeholders check
    placeholders = _find_placeholders(res_obj)
    checks["placeholder_hits"] = placeholders[:20]
    if placeholders:
        errors.append(f"Placeholder strings found in result.json: {placeholders[:5]}")

    # Provenance & uncertainty presence check
    res_lower = json.dumps(res_obj, ensure_ascii=False).lower()
    has_sources = any(
        k in res_lower for k in ('"sources"', '"provenance"', '"source_file"', '"evidence"', "依据", "来源")
    )
    has_uncertainty = any(
        k in res_lower
        for k in (
            '"uncertainty"',
            '"ambiguities"',
            '"limitations"',
            '"confirmation',
            "不确定",
            "歧义",
            "确认",
        )
    )
    checks["has_provenance_signals"] = has_sources
    checks["has_uncertainty_signals"] = has_uncertainty
    if not has_sources:
        warnings.append("No provenance/sources field or citation signals detected in result.json.")
    if not has_uncertainty:
        warnings.append("No uncertainty/ambiguity/confirmation signals detected in result.json.")

    # Auto-locate case.json if not specified
    cpath = Path(case_json_path) if case_json_path else None
    if cpath is None and Path("/input/case.json").exists():
        cpath = Path("/input/case.json")

    if cpath and cpath.exists():
        try:
            ctxt, _ = read_text_auto(cpath)
            cobj = json.loads(ctxt)
            expected_id = cobj.get("case_id", cobj.get("id"))
            actual_id = res_obj.get("case_id")
            checks["expected_case_id"] = expected_id
            checks["actual_case_id"] = actual_id
            if expected_id is not None and actual_id != expected_id:
                errors.append(f"case_id mismatch: expected {expected_id!r}, got {actual_id!r}")
            if "output_contract" in cobj and cobj["output_contract"] is not None:
                c_errs, c_warns = _validate_against_contract(res_obj, cobj["output_contract"])
                errors.extend(c_errs)
                warnings.extend(c_warns)
        except Exception as exc:
            errors.append(f"Failed to parse case.json at {cpath}: {exc}")
    else:
        if case_json_path:
            errors.append(f"Missing case.json: {case_json_path}")
        warnings.append(
            "No case.json provided or found at /input/case.json; skipped output_contract validation."
        )

    overall = "FAIL" if errors else ("WARN" if warnings else "PASS")
    return {
        "overall_status": overall,
        "errors": errors,
        "warnings": warnings,
        "checks": checks,
    }
