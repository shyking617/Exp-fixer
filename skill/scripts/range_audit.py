"""Read-only evidence checks for explicit cell ranges. No spreadsheet formula execution."""

import hashlib
import math
import re
from collections import Counter
from pathlib import Path
from statistics import mean, median, pstdev, stdev

from io_utils import (
    index_to_col_letters,
    parse_cell_ref,
    read_delimited_rows,
    read_xlsx_workbook,
)


def _point(ref):
    if not isinstance(ref, str) or not re.fullmatch(r"[A-Za-z]+[1-9][0-9]*", ref):
        raise ValueError(f"Expected an A1 coordinate: {ref}")
    return parse_cell_ref(ref)


def _addr(r, c):
    return index_to_col_letters(c) + str(r + 1)


def _blocks(rows):
    """Contiguous populated row runs, subdivided by wholly empty columns."""

    def spans(indices):
        if not indices:
            return
        start = last = indices[0]
        for i in indices[1:]:
            if i != last + 1:
                yield start, last
                start = i
            last = i
        yield start, last

    used = {r: [c for c, v in enumerate(row) if v.strip()] for r, row in enumerate(rows)}
    for top, bottom in spans([r for r, cols in used.items() if cols]):
        cols = sorted({c for r in range(top, bottom + 1) for c in used[r]})
        for lft, right in spans(cols):
            sample = []
            cells = 0
            for r in range(top, bottom + 1):
                for c in used[r]:
                    if lft <= c <= right:
                        cells += 1
                        if len(sample) < 8:
                            sample.append([_addr(r, c), rows[r][c][:90]])
            yield {"range": _addr(top, lft) + ":" + _addr(bottom, right), "n_filled": cells, "sample": sample}


def _number(raw):
    if isinstance(raw, bool):
        return None
    try:
        n = float(raw)
        return n if math.isfinite(n) else None
    except (TypeError, ValueError):
        return None


def _compute(op, values):
    if op == "mean":
        return mean(values)
    if op == "median":
        return median(values)
    if op == "sum":
        return math.fsum(values)
    if op == "min":
        return min(values)
    if op == "max":
        return max(values)
    if op == "sd_population":
        return pstdev(values)
    if op == "sd_sample":
        return stdev(values)
    if op == "rsd_pct":
        if mean(values) == 0:
            raise ValueError("RSD undefined for zero mean")
        return stdev(values) / abs(mean(values)) * 100
    raise ValueError("Unrecognized statistic")


def _cell(sheet, ref):
    r, c = _point(ref)
    if r >= sheet["n_rows"] or c >= sheet["n_cols"]:
        raise ValueError(f"Out of bounds {sheet['name']}!{ref}")
    row = sheet["rows_raw"][r]
    item = {"cell": _addr(r, c), "raw": row[c] if c < len(row) else ""}
    if item["cell"] in sheet["formula_by_cell"]:
        item["formula"] = sheet["formula_by_cell"][item["cell"]]
    return item


def _check(record, sheets):
    spec = record["spec"]
    sh = sheets[spec["sheet"]]
    start, end = spec["range"].split(":")
    r1, c1 = _point(start)
    r2, c2 = _point(end)
    if r2 < r1 or c2 < c1:
        raise ValueError("Reversed range")
    _cell(sh, end)
    used = []
    blocked = []
    for r in range(r1, r2 + 1):
        for c in range(c1, c2 + 1):
            item = _cell(sh, _addr(r, c))
            v = _number(item["raw"])
            if v is None or "formula" in item:
                blocked.append(item)
            else:
                used.append(v)
    record.update(n_used=len(used), n_expected=(r2 - r1 + 1) * (c2 - c1 + 1), blocked=blocked)
    if blocked:
        raise ValueError(
            "Selected inputs include blanks, text, bounds, errors or formulas. Inspect before recomputing."
        )
    computed = _compute(spec["stat"], used)
    if not math.isfinite(computed):
        raise ValueError("Nonfinite calculation")
    record.update(computed=computed, status="computed")
    if "reported" not in spec:
        return
    ref = spec["reported"]
    if "cell" in ref:
        report_sheet = sheets[ref.get("sheet", spec["sheet"])]
        observed = _cell(report_sheet, ref["cell"])
        record["reported_cell"] = observed
        r, c = _point(ref["cell"])
        if report_sheet is sh and r1 <= r <= r2 and c1 <= c <= c2:
            raise ValueError("Reported cell is part of the input range")
        value = _number(observed["raw"])
    else:
        if not ref.get("source"):
            raise ValueError("Supply the paper/log location for a transcribed value")
        value = _number(ref["value"])
    if value is None:
        raise ValueError("Missing or nonnumeric report. Check formula cache or transcription.")
    if not spec.get("unit") or ref.get("unit") != spec["unit"]:
        raise ValueError("Unresolved units. Keep original units and compare separately.")
    diff = computed - value
    record.update(reported=value, delta=diff, relative_delta_pct=100 * diff / abs(value) if value else None)
    digits = ref.get("decimals")
    if digits is None:
        record["status"] = "difference_only"
        return
    if type(digits) != int or not 0 <= digits <= 15:
        raise ValueError("Invalid display precision")
    half = 0.5 * 10.0 ** (-digits)
    record["rounding_half_step"] = half
    record["status"] = (
        "rounding_compatible"
        if abs(diff) <= half + max(math.ulp(value), math.ulp(computed))
        else "discrepancy"
    )

    if record["status"] == "discrepancy" and spec["stat"] == "mean" and len(used) > 1:
        # Keep the full result. A matching omission is a lead, not proof or a correction.
        matches = []
        total = math.fsum(used)
        for i, v in enumerate(used):
            other = (total - v) / (len(used) - 1)
            if abs(other - value) <= half + max(math.ulp(other), math.ulp(value)):
                dr, dc = divmod(i, c2 - c1 + 1)
                matches.append(dict(omitted=_addr(r1 + dr, c1 + dc), mean_without=other))
        record["single_omission_candidates"] = matches


def audit(path, plan=None):
    p = Path(path)
    if p.suffix.lower() in {".xlsx", ".xlsm"}:
        wb = read_xlsx_workbook(p)
    elif p.suffix.lower() in {".csv", ".tsv"}:
        wb = dict(
            backend="delimited",
            sheets=[dict(read_delimited_rows(p), name=p.stem, formulas=[], merged_cells=[])],
        )
    else:
        raise ValueError("Use XLSX, XLSM, CSV or TSV")
    sheets = {sh["name"]: sh for sh in wb["sheets"]}
    inventory = []
    for name, sh in sheets.items():
        sh["formula_by_cell"] = {f["cell"]: f for f in sh["formulas"]}
        inventory.append(
            dict(
                sheet=name,
                shape=[sh["n_rows"], sh["n_cols"]],
                blocks=list(_blocks(sh["rows_raw"])),
                merged=sh["merged_cells"],
                formula_count=len(sh["formulas"]),
                uncached=[f["cell"] for f in sh["formulas"] if not f["cached_value"]],
            )
        )
    checks = []
    if plan is not None:
        if not isinstance(plan, list) or not plan:
            raise ValueError("Plan must be a non-empty JSON array")
        ids = [x["id"] for x in plan]
        if not all(isinstance(i, str) and i.strip() for i in ids) or len(set(ids)) != len(ids):
            raise ValueError("Need distinct non-empty check IDs")
        for spec in plan:
            record = {"spec": spec}
            try:
                _check(record, sheets)
            except (KeyError, TypeError, ValueError, ArithmeticError, AttributeError) as e:
                record.update(status="unresolved", reason=str(e))
            checks.append(record)
    return dict(
        path=str(p),
        sha256=hashlib.sha256(p.read_bytes()).hexdigest(),
        backend=wb["backend"],
        warning=wb.get("warning"),
        inventory=inventory,
        checks=checks,
        counts=dict(Counter(x["status"] for x in checks)),
    )
