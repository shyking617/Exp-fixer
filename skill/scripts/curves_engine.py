"""Batch 1D experimental curve profiling, envelope anomaly detection, MATLAB inspection, and metadata linking."""

from __future__ import annotations

import csv
import math
import re
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
from io_utils import (
    load_thresholds,
    read_delimited_rows,
    read_text_auto,
    read_xlsx_workbook,
    sample_key,
)
from scipy import io as sio
from tabular_engine import _infer_header_row

TRACE_EXTS = {".csv", ".tsv", ".txt", ".dat", ".asc"}
MATLAB_DATA_EXTS = {".mat"}
MATLAB_SCRIPT_EXTS = {".m"}
NON_TRACE_STEMS = {"readme", "task", "case", "resources", "metadata", "manifest", "summary", "index", "notes"}
X_COL_HINTS = re.compile(r"(disp|deflect|exten|strain|travel|pos|stroke|挠度|位移|应变)", re.IGNORECASE)
Y_COL_HINTS = re.compile(r"(force|load|stress|moment|signal|intensity|volt|载荷|力|应力)", re.IGNORECASE)


def _longest_flat_run(arr: np.ndarray, target: float, tol: float, lines: np.ndarray) -> int:
    is_hit = np.abs(arr - target) <= tol
    best = 0
    cur = 0
    for i, b in enumerate(is_hit):
        if i and lines[i] != lines[i - 1] + 1:
            cur = 0
        if b:
            cur += 1
            if cur > best:
                best = cur
        else:
            cur = 0
    return best


def _resolve_col_idx(
    spec: Optional[str],
    col_names: List[str],
    n_cols: int,
    default_idx: int,
    hint_re: Optional[re.Pattern[str]] = None,
    exclude_idx: Optional[int] = None,
) -> int:
    if spec is not None and str(spec).strip() != "":
        s = str(spec).strip()
        if s.isdigit():
            idx = int(s)
            if 0 <= idx < n_cols:
                return idx
            raise ValueError(f"Column {idx} outside table with {n_cols} columns")
        sl = s.lower()
        exact = [i for i, c in enumerate(col_names) if sl == c.lower()]
        hits = exact or [i for i, c in enumerate(col_names) if sl in c.lower()]
        if len(hits) == 1:
            return hits[0]
        raise ValueError(f"Missing/ambiguous axis {spec!r} in {col_names}")
    if n_cols >= 2 and hint_re is not None and col_names:
        for ci, cn in enumerate(col_names):
            if ci == exclude_idx:
                continue
            if hint_re.search(cn):
                return ci
    if default_idx == exclude_idx and n_cols >= 2:
        return 1 if exclude_idx == 0 else 0
    return min(default_idx, max(0, n_cols - 1))


def _parse_single_trace(
    path: Path,
    x_col: Optional[str] = None,
    y_col: Optional[str] = None,
    decimal_comma: bool = False,
) -> Dict[str, Any]:
    text, enc = read_text_auto(path)
    lines = text.splitlines()
    header_lines: List[str] = []
    col_name_candidates: List[str] = []
    parsed_rows: List[List[Optional[float]]] = []
    data_start_line: Optional[int] = None
    data_end_line: Optional[int] = None
    n_cols_seen = 0
    line_numbers = []

    for line_idx, raw in enumerate(lines, start=1):
        s = raw.strip()
        if not s:
            continue
        if s.startswith(("#", "%", "//")):
            header_lines.append(s)
            if data_start_line is None and (X_COL_HINTS.search(s) or Y_COL_HINTS.search(s)):
                col_name_candidates = re.split(r"[,;\t]|\s+", s.lstrip("#%/ ").strip())
            continue
        sep = next((d for d in ("\t", ";", ",") if d in raw), None)
        parts = [p.strip() for p in next(csv.reader([raw], delimiter=sep))] if sep else s.split()
        if decimal_comma:
            if sep == ",":
                raise ValueError("Decimal comma requires tab or semicolon delimiters")
            parts = [p.replace(",", ".") for p in parts]
        nums: List[Optional[float]] = []
        parseable = 0
        for p in parts:
            try:
                v = float(p)
                nums.append(v)
                parseable += 1
            except ValueError:
                if p.lower() in ("", "nan", "na", "null", "inf", "-inf"):
                    nums.append(float("nan"))
                    parseable += 1
                else:
                    nums.append(None)

        if data_start_line is None and (parseable == 0 or parseable < len(parts)):
            header_lines.append(s)
            if (
                not col_name_candidates
                or X_COL_HINTS.search(s)
                or Y_COL_HINTS.search(s)
                or len(parts) > len(col_name_candidates)
            ):
                col_name_candidates = parts
            continue

        if parseable == 0:
            continue

        n_cols_seen = max(n_cols_seen, len(parts))
        if data_start_line is None:
            data_start_line = line_idx
        data_end_line = line_idx
        parsed_rows.append(nums)
        line_numbers.append(line_idx)

    if col_name_candidates and len(col_name_candidates) == n_cols_seen:
        col_names = col_name_candidates
    elif n_cols_seen > 0:
        col_names = [f"col_{i}" for i in range(n_cols_seen)]
    else:
        col_names = []

    if n_cols_seen == 1 and (x_col is not None or y_col is not None):
        raise ValueError("Single-column trace has index only")
    if n_cols_seen == 1:
        xi, yi = -1, 0
        x_col_used, y_col_used = "index", (col_names[0] if col_names else "col_0")
    elif n_cols_seen >= 2:
        hinted_y = [i for i, h in enumerate(col_names) if Y_COL_HINTS.search(h)]
        reserved = (
            _resolve_col_idx(y_col, col_names, n_cols_seen, 1)
            if y_col is not None
            else hinted_y[0]
            if len(hinted_y) == 1
            else None
        )
        xi = _resolve_col_idx(x_col, col_names, n_cols_seen, 0, X_COL_HINTS, exclude_idx=reserved)
        yi = _resolve_col_idx(y_col, col_names, n_cols_seen, 1, Y_COL_HINTS, exclude_idx=xi)
        if xi == yi:
            raise ValueError("Identical x/y columns")
        x_col_used = col_names[xi] if xi < len(col_names) else f"col_{xi}"
        y_col_used = col_names[yi] if yi < len(col_names) else f"col_{yi}"
    else:
        xi, yi = 0, 0
        x_col_used, y_col_used = "none", "none"

    x_vals: List[float] = []
    y_vals: List[float] = []
    n_nan_rows = 0
    valid_lines, invalid_lines = [], []
    for idx_r, nums in enumerate(parsed_rows):
        if xi < 0:
            xv = float(idx_r)
        else:
            xv = nums[xi] if (xi < len(nums) and nums[xi] is not None) else float("nan")
        yv = nums[yi] if (yi < len(nums) and nums[yi] is not None) else float("nan")
        if math.isnan(xv) or math.isinf(xv) or math.isnan(yv) or math.isinf(yv):
            n_nan_rows += 1
            invalid_lines.append(line_numbers[idx_r])
        else:
            valid_lines.append(line_numbers[idx_r])
            x_vals.append(xv)
            y_vals.append(yv)

    return {
        "file": str(path),
        "name": path.name,
        "stem": path.stem,
        "encoding": enc,
        "header_lines": header_lines[:10],
        "columns_detected": col_names,
        "x_col_used": x_col_used,
        "y_col_used": y_col_used,
        "data_line_range": [data_start_line, data_end_line],
        "n_cols_detected": n_cols_seen,
        "n_valid": len(x_vals),
        "nan_count": n_nan_rows,
        "valid_lines": valid_lines,
        "invalid_lines": invalid_lines,
        "x": np.array(x_vals, dtype=float),
        "y": np.array(y_vals, dtype=float),
    }


def _extract_curve_features(parsed: Dict[str, Any], cfg: Dict[str, Any]) -> Dict[str, Any]:
    x = parsed["x"]
    y = parsed["y"]
    n = int(x.size)
    min_pts = int(cfg.get("min_valid_points", 5))
    sat_min_run = int(cfg.get("saturation_min_run_length", 5))
    sat_frac_thr = float(cfg.get("saturation_plateau_fraction", 0.02))
    step_cv_thr = float(cfg.get("step_irregularity_cv_threshold", 0.05))

    base = {
        "stem": parsed["stem"],
        "file": parsed["file"],
        "name": parsed["name"],
        "data_line_range": parsed["data_line_range"],
        "header_lines": parsed["header_lines"][:3],
        "n_valid": n,
        "nan_count": parsed["nan_count"],
        "invalid_lines": parsed["invalid_lines"],
        "x_col_used": parsed["x_col_used"],
        "y_col_used": parsed["y_col_used"],
    }
    if n < min_pts:
        return {**base, "valid_for_envelope": False, "reason": f"n_valid={n} < {min_pts}"}

    # Preserve acquisition order even for unloading, repeated x and gaps.
    dx = np.diff(x)
    lines = np.asarray(parsed["valid_lines"])
    adjacent = np.diff(lines) == 1
    base.update(
        {
            "non_monotonic_x": bool(np.any(dx < 0)),
            "repeated_x_steps": int(np.sum(dx == 0)),
            "y_max": float(y.max()),
            "x_at_ymax": float(x[y.argmax()]),
            "peak_line": int(lines[y.argmax()]),
            "y_min": float(y.min()),
            "minimum_line": int(lines[y.argmin()]),
            "signed_area_observed_segments": float(np.sum(dx[adjacent] * (y[1:] + y[:-1])[adjacent] * 0.5)),
            "gaps_between_valid_points": int(np.sum(~adjacent)),
        }
    )
    if np.any(dx <= 0):
        return {
            **base,
            "valid_for_envelope": False,
            "reason": "non-increasing x: segment branches before comparison",
        }
    pos_dx = dx[dx > 0]
    step_cv = float(np.std(pos_dx) / np.mean(pos_dx)) if (pos_dx.size >= 2 and np.mean(pos_dx) > 0) else 0.0
    irregular_step = step_cv > step_cv_thr

    y_min = float(np.min(y))
    y_max = float(np.max(y))
    y_span = max(y_max - y_min, 1e-12)
    flat_tol = 1e-6 * y_span
    top_run = _longest_flat_run(y, y_max, flat_tol, lines)
    bot_run = _longest_flat_run(y, y_min, flat_tol, lines)
    near_zero_min = abs(y_min) <= 0.02 * y_span
    near_zero_max = abs(y_max) <= 0.02 * y_span
    zero_baseline_flat_fraction = float(bot_run / n) if near_zero_min else 0.0

    upper_sat_run = top_run if not near_zero_max else 0
    lower_rail_sat_run = bot_run if not near_zero_min else 0
    max_sat_run = max(upper_sat_run, lower_rail_sat_run)
    sat_frac = float(max_sat_run / n)
    is_saturated = (max_sat_run >= sat_min_run) and (sat_frac >= sat_frac_thr)

    # Local slopes in acquisition order
    dy = np.diff(y)
    slopes = np.where(adjacent, dy / dx, np.nan)
    if not np.isfinite(slopes).any():
        return {**base, "valid_for_envelope": False, "reason": "no adjacent valid points"}
    max_pos_slope = float(np.nanmax(slopes))
    max_neg_slope = float(np.nanmin(slopes))
    idx_ymax = int(np.argmax(y))
    x_at_ymax = float(x[idx_ymax])

    pre = slopes[:idx_ymax]
    steep = int(np.nanargmax(np.abs(pre))) if np.isfinite(pre).any() else None
    steep_x = float((x[steep] + x[steep + 1]) / 2) if steep is not None else None
    auc = base["signed_area_observed_segments"]
    dy = dy[adjacent]
    mad_diff = float(np.median(np.abs(dy - np.median(dy)))) if dy.size > 0 else 0.0

    return {
        **base,
        "valid_for_envelope": True,
        "step_cv": step_cv,
        "irregular_step": irregular_step,
        "x_min": float(x[0]),
        "x_max": float(x[-1]),
        "y_start": float(y[0]),
        "y_end": float(y[-1]),
        "y_min": y_min,
        "y_max": y_max,
        "x_at_ymax": x_at_ymax,
        "max_pos_slope": max_pos_slope,
        "max_neg_slope": max_neg_slope,
        "steepest_prepeak_midpoint_x": steep_x,
        "_lines": lines,
        "auc_trapz": auc,
        "noise_mad_diff": mad_diff,
        "max_flat_run": max_sat_run,
        "zero_baseline_flat_fraction": zero_baseline_flat_fraction,
        "saturation_fraction": sat_frac,
        "saturation_suspected": is_saturated,
        "_x": x,
        "_y": y,
    }


def _inspect_mat_file(path: Path) -> Dict[str, Any]:
    try:
        mat = sio.loadmat(str(path), squeeze_me=True)
    except Exception as exc:
        return {"file": str(path), "error": str(exc)}
    vars_info: List[Dict[str, Any]] = []
    for k, v in mat.items():
        if k.startswith("__"):
            continue
        info: Dict[str, Any] = {"name": k, "type": type(v).__name__}
        if isinstance(v, np.ndarray):
            info["shape"] = list(v.shape)
            info["dtype"] = str(v.dtype)
            if np.issubdtype(v.dtype, np.number) and v.size > 0:
                flat = v.astype(float).ravel()
                finite = flat[np.isfinite(flat)]
                if finite.size > 0:
                    info["n_finite"] = int(finite.size)
                    info["n_nonfinite"] = int(flat.size - finite.size)
                    info["min"] = float(np.min(finite))
                    info["max"] = float(np.max(finite))
                    info["median"] = float(np.median(finite))
        vars_info.append(info)
    return {"file": str(path), "variables": vars_info}


def _inspect_m_script(path: Path) -> Dict[str, Any]:
    text, enc = read_text_auto(path)
    lines = text.splitlines()
    constants: List[Dict[str, Any]] = []
    thresholds_found: List[Dict[str, Any]] = []
    file_refs: List[str] = []

    assign_re = re.compile(r"^\s*([A-Za-z_]\w*)\s*=\s*([^;%]+)")
    cmp_re = re.compile(r"(>=|<=|>|<|==)\s*([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)")
    str_re = re.compile(r"['\"]([^'\"]+\.(?:csv|xlsx|txt|dat|mat|tsv))['\"]", re.IGNORECASE)

    for ln, raw in enumerate(lines, start=1):
        code = raw.split("%", 1)[0].strip()
        if not code:
            continue
        m_a = assign_re.match(code)
        if m_a:
            var, expr = m_a.groups()
            expr_clean = expr.strip()
            if re.search(r"\d", expr_clean) and len(expr_clean) <= 80:
                constants.append({"line": ln, "var": var, "expr": expr_clean})
        if cmp_re.search(code):
            thresholds_found.append({"line": ln, "code": code[:120]})
        for fm in str_re.findall(code):
            file_refs.append(fm)

    return {
        "file": str(path),
        "encoding": enc,
        "n_lines": len(lines),
        "numeric_assignments_sample": constants[:30],
        "threshold_expressions_sample": thresholds_found[:20],
        "referenced_files": sorted(set(file_refs)),
    }


def _norm_id_token(s: str) -> str:
    return re.sub(r"[\W_]", "", s.strip().casefold())


def _load_metadata_candidates(
    metadata_path: Path,
    metadata_sheet: Optional[str] = None,
) -> List[Tuple[Optional[str], int, List[str], List[List[str]]]]:
    """Return list of (sheet_name, header_row_1based, headers, data_rows)."""
    out: List[Tuple[Optional[str], int, List[str], List[List[str]]]] = []
    if metadata_path.suffix.lower() in (".xlsx", ".xlsm"):
        wb = read_xlsx_workbook(metadata_path, target_sheets=[metadata_sheet] if metadata_sheet else None)
        for sh in wb["sheets"]:
            rows = sh["rows_raw"]
            if len(rows) < 2:
                continue
            h_idx = _infer_header_row(rows)
            if h_idx + 1 < len(rows):
                headers = [c.strip() for c in rows[h_idx]]
                out.append((sh["name"], h_idx + 1, headers, rows[h_idx + 1 :]))
        return out
    delim = read_delimited_rows(metadata_path)
    rows = delim["rows_raw"]
    if len(rows) >= 2:
        h_idx = _infer_header_row(rows)
        if h_idx + 1 < len(rows):
            headers = [c.strip() for c in rows[h_idx]]
            out.append((None, h_idx + 1, headers, rows[h_idx + 1 :]))
    return out


def _link_metadata(
    features: List[Dict[str, Any]],
    metadata_path: Path,
    id_col: Optional[str],
    group_col: Optional[str],
    anomaly_stems: set[str],
    metadata_sheet: Optional[str] = None,
) -> Dict[str, Any]:
    candidates = _load_metadata_candidates(metadata_path, metadata_sheet=metadata_sheet)
    if not candidates:
        return {"metadata_path": str(metadata_path), "error": "empty_or_unreadable_metadata"}

    counts = Counter(f["stem"] for f in features)
    trace_stems = set(counts)
    norm_to_stems: Dict[str, List[str]] = {}
    for st in trace_stems:
        norm_to_stems.setdefault(_norm_id_token(st), []).append(st)

    ties = []
    best_choice: Optional[Tuple[int, Optional[str], int, List[str], List[List[str]], int, bool]] = None
    for sname, h_row_1, headers, data_rows in candidates:
        for ci, h in enumerate(headers):
            if id_col and h != id_col:
                continue
            exact_vals = {sample_key(r[ci]) for r in data_rows if ci < len(r) and r[ci].strip()}
            exact_hits = len(trace_stems & exact_vals)
            norm_vals = {_norm_id_token(v) for v in exact_vals if v}
            norm_hits = sum(len(norm_to_stems[nv]) for nv in norm_vals if nv in norm_to_stems)
            use_norm = norm_hits > exact_hits
            score = max(exact_hits, norm_hits)
            if best_choice and score == best_choice[0] and score > 0:
                ties.append((sname, h))
            if best_choice is None or score > best_choice[0]:
                ties = [(sname, h)]
                best_choice = (score, sname, h_row_1, headers, data_rows, ci, use_norm)

    if best_choice is None or best_choice[0] == 0:
        return {"metadata_path": str(metadata_path), "error": "no_matching_id_column"}

    if len(ties) > 1:
        return {"error": "ambiguous metadata source, set --metadata-sheet and --id-col", "candidates": ties}
    _, sheet_used, header_row_1based, headers, data_rows, best_id_idx, use_norm_match = best_choice
    resolved_id_col = headers[best_id_idx]
    resolved_group_col: Optional[str] = None
    group_idx: Optional[int] = None
    if group_col and group_col not in headers:
        return {"error": f"Group column {group_col} missing on {sheet_used}"}
    if group_col and group_col in headers:
        resolved_group_col = group_col
        group_idx = headers.index(group_col)
    else:
        for ci, h in enumerate(headers):
            if ci != best_id_idx and any(
                k in h.lower()
                for k in ("batch", "group", "lot", "channel", "cond", "treat", "material", "批次", "组")
            ):
                resolved_group_col = h
                group_idx = ci
                break

    meta_group_by_stem = {}
    matched_stems = set()
    links = {}
    entries = []
    for num, r in enumerate(data_rows, header_row_1based + 1):
        if best_id_idx < len(r) and r[best_id_idx].strip():
            raw = r[best_id_idx].strip()
            key = sample_key(raw)
            entries.append((_norm_id_token(key) if use_norm_match else key, raw, num, r))
    key_counts = Counter(k for k, *_ in entries)
    seen_meta_keys = set(key_counts)
    dup_ids = [raw for k, raw, *_ in entries if key_counts[k] > 1]
    ambiguous = []
    for key, raw, num, r in entries:
        hits = norm_to_stems.get(key, []) if use_norm_match else ([key] if key in trace_stems else [])
        if not hits:
            continue
        if not key or key_counts[key] != 1 or len(hits) != 1 or counts[hits[0]] != 1:
            ambiguous.append({"id": raw, "row": num, "stems": sorted(hits)})
            continue
        st = hits[0]
        matched_stems.add(st)
        if group_idx is not None and group_idx < len(r):
            meta_group_by_stem[st] = r[group_idx].strip() or "(blank)"
        links[st] = {"row": num, "sheet": sheet_used, "source_id": raw, "group": meta_group_by_stem.get(st)}
    for f in features:
        f["metadata"] = links.get(f["stem"])

    if use_norm_match:
        trace_keys = set(norm_to_stems.keys())
        missing_traces = sorted(seen_meta_keys - trace_keys)
    else:
        missing_traces = sorted(seen_meta_keys - trace_stems)

    matched = sorted(matched_stems)
    orphan_traces = sorted(trace_stems - matched_stems)

    group_breakdown: Dict[str, Dict[str, int]] = {}
    if resolved_group_col:
        for st in matched:
            gv = meta_group_by_stem.get(st, "(blank)")
            slot = group_breakdown.setdefault(gv, {"total": 0, "anomalous": 0})
            slot["total"] += 1
            if st in anomaly_stems:
                slot["anomalous"] += 1

    return {
        "metadata_path": str(metadata_path),
        "sheet_used": sheet_used,
        "header_row_1based": header_row_1based,
        "matching_mode": "normalized_alnum" if use_norm_match else "exact_stem",
        "id_col_used": resolved_id_col,
        "group_col_used": resolved_group_col,
        "n_matched": len(matched),
        "n_orphan_traces": len(orphan_traces),
        "orphan_traces": orphan_traces,
        "ambiguous_matches": ambiguous,
        "duplicate_trace_stems": sorted(k for k, v in counts.items() if v > 1),
        "n_missing_traces": len(missing_traces),
        "missing_traces": missing_traces,
        "duplicate_metadata_ids": sorted(set(dup_ids)),
        "group_anomaly_breakdown": group_breakdown,
    }


def _render_diagnostic_plot(
    plot_path: Path,
    valid_feats: List[Dict[str, Any]],
    x_grid: np.ndarray,
    med_curve: np.ndarray,
    q25_curve: np.ndarray,
    q75_curve: np.ndarray,
    ranked_anomalies: List[Dict[str, Any]],
    score_thr: float,
    grid_mode: str,
) -> Optional[str]:
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception:
        return None

    anom_stems = {a["stem"] for a in ranked_anomalies[:8]}
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13, 5), dpi=140)

    # Panel 1: Envelope + traces + top anomalies
    def plot_curve(f, **kwargs):
        xx = (
            f["_x"]
            if grid_mode == "physical_x_overlap"
            else (f["_x"] - f["x_min"]) / (f["x_max"] - f["x_min"])
        )
        breaks = np.flatnonzero(np.diff(f["_lines"]) > 1) + 1
        ax1.plot(np.insert(xx, breaks, np.nan), np.insert(f["_y"], breaks, np.nan), **kwargs)

    for f in valid_feats:
        if f["stem"] not in anom_stems:
            plot_curve(f, color="#999999", alpha=0.25, linewidth=0.8)
    ax1.fill_between(x_grid, q25_curve, q75_curve, color="#3b82f6", alpha=0.22, label="Q25-Q75 envelope")
    ax1.plot(x_grid, med_curve, color="#1d4ed8", linewidth=2.0, label="Cohort median")

    cmap = plt.get_cmap("tab10")
    plotted_anom = 0
    for f in valid_feats:
        if f["stem"] in anom_stems:
            plot_curve(f, color=cmap(plotted_anom % 10), linewidth=1.8, label=f"Anom: {f['stem']}")
            plotted_anom += 1
    ax1.set_title("Batch Curves vs. Robust Envelope")
    ax1.set_xlabel(
        valid_feats[0]["x_col_used"] if grid_mode == "physical_x_overlap" else "Normalized progress"
    )
    ax1.set_ylabel(valid_feats[0]["y_col_used"])
    ax1.legend(fontsize=7, loc="best")
    ax1.grid(True, alpha=0.25)

    # Panel 2: Top 15 anomaly scores
    top_n = ranked_anomalies[:15]
    if top_n:
        labels = [a["stem"] for a in reversed(top_n)]
        scores = [a["max_score"] for a in reversed(top_n)]
        colors = [
            "#dc2626" if a["consensus_level"] == "high_consensus" else "#f59e0b" for a in reversed(top_n)
        ]
        ax2.barh(labels, scores, color=colors)
        ax2.axvline(score_thr, color="#111827", linestyle="--", linewidth=1.2, label=f"Threshold {score_thr}")
        ax2.set_title("Top Ranked Curve Anomaly Scores (Mod-Z)")
        ax2.set_xlabel("Max Robust Score")
        ax2.legend(fontsize=8)
        ax2.grid(True, axis="x", alpha=0.25)
    else:
        ax2.text(0.5, 0.5, "No anomalies above threshold", ha="center", va="center")
        ax2.set_title("Curve Anomaly Ranking")

    fig.tight_layout()
    plot_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(plot_path, bbox_inches="tight")
    plt.close(fig)
    return str(plot_path)


def profile_curves(
    input_path: str | Path,
    metadata_path: Optional[str | Path] = None,
    matlab_paths: Optional[Sequence[str | Path]] = None,
    id_col: Optional[str] = None,
    group_col: Optional[str] = None,
    x_col: Optional[str] = None,
    y_col: Optional[str] = None,
    metadata_sheet: Optional[str] = None,
    plot_dir: Optional[str | Path] = None,
    thresholds_path: Optional[str | Path] = None,
    decimal_comma: bool = False,
    fit_window: Optional[Sequence[float]] = None,
    peak_direction: str = "max",
) -> Dict[str, Any]:
    """Profile batch 1D traces, build robust reference envelope, inspect MATLAB files, and link metadata."""
    thresholds = load_thresholds(thresholds_path)
    cfg = thresholds.get("curves", {})
    if peak_direction not in {"min", "max"}:
        raise ValueError("peak_direction must be min or max")
    if fit_window is not None and (
        len(fit_window) != 2 or not np.isfinite(fit_window).all() or fit_window[1] <= fit_window[0]
    ):
        raise ValueError("Supply an increasing finite physical x interval")
    root = Path(input_path)
    meta_p = Path(metadata_path).resolve() if metadata_path else None

    trace_files: List[Path] = []
    mat_files: List[Path] = []
    m_files: List[Path] = []

    if not root.exists() or (meta_p and not meta_p.is_file()):
        raise FileNotFoundError(f"Check trace path {root} and metadata {meta_p}")
    if root.is_file():
        trace_files.append(root)
    else:
        for fp in sorted(root.rglob("*")):
            if not fp.is_file():
                continue
            if meta_p and fp.resolve() == meta_p:
                continue
            ext = fp.suffix.lower()
            if ext in MATLAB_DATA_EXTS:
                mat_files.append(fp)
            elif ext in MATLAB_SCRIPT_EXTS:
                m_files.append(fp)
            elif ext in TRACE_EXTS:
                if fp.stem.lower() in NON_TRACE_STEMS:
                    continue
                trace_files.append(fp)

    if matlab_paths:
        for mp in matlab_paths:
            mp_p = Path(mp)
            if mp_p.is_file():
                if mp_p.suffix.lower() == ".mat":
                    mat_files.append(mp_p)
                elif mp_p.suffix.lower() == ".m":
                    m_files.append(mp_p)

    # Deduplicate MATLAB paths
    mat_files = sorted(set(mat_files), key=lambda p: str(p))
    m_files = sorted(set(m_files), key=lambda p: str(p))

    features: List[Dict[str, Any]] = []
    cols_schema_info: Optional[Dict[str, Any]] = None
    for tf in trace_files:
        try:
            parsed = _parse_single_trace(tf, x_col=x_col, y_col=y_col, decimal_comma=decimal_comma)
        except (ValueError, OSError, csv.Error) as exc:
            features.append(
                dict(stem=tf.stem, file=str(tf), reason=str(exc), nan_count=0, valid_for_envelope=False)
            )
            continue
        if cols_schema_info is None and parsed.get("n_cols_detected", 0) > 0:
            cols_schema_info = {
                "columns_detected": parsed.get("columns_detected"),
                "x_col_used": parsed.get("x_col_used"),
                "y_col_used": parsed.get("y_col_used"),
            }
        feature = _extract_curve_features(parsed, cfg)
        _measure_trace(parsed, feature, peak_direction, fit_window)
        features.append(feature)

    valid_feats = [f for f in features if f.get("valid_for_envelope")]
    invalid_feats = [
        {k: v for k, v in f.items() if not k.startswith("_")}
        for f in features
        if not f.get("valid_for_envelope")
    ]

    envelope_summary: Dict[str, Any] = {}
    ranked_anomalies: List[Dict[str, Any]] = []
    feature_names = [
        "y_max",
        "y_min",
        "auc_trapz",
        "max_pos_slope" if peak_direction == "max" else "max_neg_slope",
        "x_at_selected_peak",
        "noise_mad_diff",
    ]
    mod_soft = float(cfg.get("feature_mad_z_soft", 3.0))
    mod_strict = float(cfg.get("feature_mad_z_strict", 3.5))
    env_rmse_thr = float(cfg.get("envelope_rmse_mad_z", 3.5))
    env_max_thr = float(cfg.get("envelope_max_abs_mad_z", 4.0))

    axes = sorted({(f["x_col_used"], f["y_col_used"]) for f in valid_feats})
    if len(axes) > 1:
        envelope_summary = {
            "skipped": "mixed column labels/units: verify and stratify before pooling",
            "axes": axes,
        }
    if len(valid_feats) >= 3 and len(axes) == 1:
        x_mins = np.array([f["x_min"] for f in valid_feats])
        x_maxs = np.array([f["x_max"] for f in valid_feats])
        med_range = float(np.median(x_maxs - x_mins))
        ov_lo = float(np.percentile(x_mins, 90))
        ov_hi = float(np.percentile(x_maxs, 10))
        n_grid = int(cfg.get("grid_points", 200))

        if ov_hi > ov_lo and (ov_hi - ov_lo) >= 0.4 * max(med_range, 1e-12):
            grid_mode = "physical_x_overlap"
            x_grid = np.linspace(ov_lo, ov_hi, n_grid)
            interp_rows = []
            for f in valid_feats:
                x = f["_x"]
                yi = np.interp(x_grid, x, f["_y"], left=np.nan, right=np.nan)
                right = np.searchsorted(x, x_grid).clip(1, len(x) - 1)
                gap = (np.diff(f["_lines"])[right - 1] > 1) & (x_grid > x[right - 1]) & (x_grid < x[right])
                yi[gap] = np.nan
                interp_rows.append(yi)
            interp_rows = np.vstack(interp_rows)
        else:
            grid_mode = "normalized_progress_0_1"
            x_grid = np.linspace(0.0, 1.0, n_grid)
            interp_rows = []
            for f in valid_feats:
                span = max(f["x_max"] - f["x_min"], 1e-12)
                x_norm = (f["_x"] - f["x_min"]) / span
                yi = np.interp(x_grid, x_norm, f["_y"])
                right = np.searchsorted(x_norm, x_grid).clip(1, len(x_norm) - 1)
                yi[
                    (np.diff(f["_lines"])[right - 1] > 1)
                    & (x_grid > x_norm[right - 1])
                    & (x_grid < x_norm[right])
                ] = np.nan
                interp_rows.append(yi)
            interp_rows = np.vstack(interp_rows)

        med_curve = np.nanmedian(interp_rows, axis=0)
        q25_curve = np.nanpercentile(interp_rows, 25.0, axis=0)
        q75_curve = np.nanpercentile(interp_rows, 75.0, axis=0)
        mad_curve = 1.4826 * np.nanmedian(np.abs(interp_rows - med_curve), axis=0)
        global_scale = max(
            float(np.nanmedian(mad_curve)), float(np.nanmedian(q75_curve - q25_curve)) * 0.5, 1e-9
        )
        denom_curve = np.maximum(mad_curve, 0.25 * global_scale)

        coverage = np.isfinite(interp_rows).sum(axis=0)
        rmses = []

        for idx, f in enumerate(valid_feats):
            res_z = np.abs(interp_rows[idx] - med_curve) / denom_curve
            res_z[coverage < 3] = np.nan
            f["grid_points_scored"] = int(np.isfinite(res_z).sum())
            rmse_z = float(np.sqrt(np.nanmean(res_z**2))) if f["grid_points_scored"] else float("nan")
            max_z = float(np.nanmax(res_z)) if f["grid_points_scored"] else float("nan")
            worst_idx = int(np.nanargmax(res_z)) if np.isfinite(res_z).any() else None
            anomalous_mask = res_z >= mod_soft
            f["envelope_rmse_z"] = rmse_z
            f["envelope_max_abs_z"] = max_z
            f["envelope_worst_x"] = float(x_grid[worst_idx]) if worst_idx is not None else None
            edges = np.flatnonzero(np.diff(np.r_[False, anomalous_mask, False]))
            f["envelope_intervals"] = [
                [float(x_grid[i]), float(x_grid[j - 1])] for i, j in edges.reshape(-1, 2)
            ]
            rmses.append(rmse_z)

        envelope_summary = {
            "grid_mode": grid_mode,
            "x_grid_min": float(x_grid[0]),
            "x_grid_max": float(x_grid[-1]),
            "n_curves_in_envelope": len(valid_feats),
            "median_peak_y": float(np.nanmax(med_curve) if peak_direction == "max" else np.nanmin(med_curve)),
            "median_end_y": float(med_curve[-1]),
            "envelope_rmse_median": float(np.nanmedian(rmses)) if np.isfinite(rmses).any() else None,
        }

        # Robust feature-space MAD scoring
        feat_z_map: Dict[str, np.ndarray] = {}
        for fn in feature_names + ["envelope_rmse_z"]:
            vals = np.array([f[fn] for f in valid_feats], dtype=float)
            if not np.any(np.isfinite(vals)):
                feat_z_map[fn] = np.zeros_like(vals)
                continue
            med = float(np.nanmedian(vals))
            mad = 1.4826 * float(np.nanmedian(np.abs(vals - med)))
            if mad <= 1e-12:
                mean_ad = float(np.nanmean(np.abs(vals - med)))
                mad = 1.253314 * mean_ad
            if mad > 1e-12:
                feat_z_map[fn] = np.abs(vals - med) / mad
            else:
                feat_z_map[fn] = np.zeros_like(vals)

        for idx, f in enumerate(valid_feats):
            triggers: List[Dict[str, Any]] = []
            max_score = 0.0
            for fn in feature_names + ["envelope_rmse_z"]:
                sc = float(feat_z_map[fn][idx])
                if sc > max_score:
                    max_score = sc
                if sc >= mod_soft:
                    triggers.append({"metric": fn, "mod_z": sc, "value": f[fn]})
            if f["envelope_rmse_z"] >= env_rmse_thr:
                triggers.append({"metric": "envelope_rmse_raw", "score": f["envelope_rmse_z"]})
                max_score = max(max_score, f["envelope_rmse_z"])
            if f["envelope_max_abs_z"] >= env_max_thr:
                triggers.append({"metric": "envelope_max_abs_z", "score": f["envelope_max_abs_z"]})
            if f["saturation_suspected"]:
                triggers.append({"metric": "saturation_plateau", "fraction": f["saturation_fraction"]})
            if f["nan_count"] > 0 or f["irregular_step"]:
                triggers.append(
                    {
                        "metric": "trace_integrity_issue",
                        "nan_count": f["nan_count"],
                        "step_cv": f["step_cv"],
                    }
                )

            if triggers:
                # A standardized envelope RMSE and the same RMSE threshold are one signal.
                strong = {
                    "envelope" if t["metric"].startswith("envelope_") else t["metric"]
                    for t in triggers
                    if t.get("mod_z", 0.0) >= mod_strict
                    or t["metric"] in ("saturation_plateau", "envelope_rmse_raw")
                }
                n_strong = len(strong)
                if n_strong >= 2:
                    consensus = "high_consensus"
                elif len(triggers) >= 2 or max_score >= mod_strict or f["saturation_suspected"]:
                    consensus = "threshold_sensitive"
                else:
                    consensus = "borderline"

                ranked_anomalies.append(
                    {
                        "stem": f["stem"],
                        "file": f["file"],
                        "data_line_range": f["data_line_range"],
                        "max_score": max_score,
                        "consensus_level": consensus,
                        "envelope_rmse_z": f["envelope_rmse_z"],
                        "envelope_max_abs_z": f["envelope_max_abs_z"],
                        "anomalous_x_intervals": f["envelope_intervals"],
                        "y_max": f["y_max"],
                        "auc_trapz": f["auc_trapz"],
                        "saturation_suspected": f["saturation_suspected"],
                        "nan_count": f["nan_count"],
                        "triggers": triggers,
                    }
                )

        ranked_anomalies.sort(
            key=lambda a: (
                0
                if a["consensus_level"] == "high_consensus"
                else (1 if a["consensus_level"] == "threshold_sensitive" else 2),
                -a["max_score"],
            )
        )

        rendered_plot: Optional[str] = None
        if plot_dir:
            rendered_plot = _render_diagnostic_plot(
                Path(plot_dir) / "curves_diagnostic.png",
                valid_feats,
                x_grid,
                med_curve,
                q25_curve,
                q75_curve,
                ranked_anomalies,
                mod_strict,
                grid_mode,
            )
    else:
        rendered_plot = None

    # Aggregate cohort feature stats (without private _x/_y arrays)
    cohort_features: Dict[str, Any] = {}
    if valid_feats and len(axes) == 1:
        for fn in feature_names + ["saturation_fraction", "nan_count"]:
            arr = np.array([f[fn] for f in valid_feats], dtype=float)
            cohort_features[fn] = {
                "median": float(np.median(arr)),
                "iqr": float(np.percentile(arr, 75) - np.percentile(arr, 25)),
                "min": float(np.min(arr)),
                "max": float(np.max(arr)),
            }

    anom_stems = {a["stem"] for a in ranked_anomalies}
    metadata_link = (
        _link_metadata(features, meta_p, id_col, group_col, anom_stems, metadata_sheet=metadata_sheet)
        if meta_p and meta_p.exists()
        else None
    )

    grouped = _group_peaks(features, cfg) if metadata_link and metadata_link.get("group_col_used") else []
    index = {f["file"]: f for f in features}
    for a in ranked_anomalies:
        detail = index[a["file"]]
        a.update(
            metadata=detail.get("metadata"),
            selected_peak=detail["selected_peak"],
            group_comparison=detail.get("group_comparison"),
        )
    return {
        "input_path": str(root),
        "measurement_settings": {
            "decimal_comma": decimal_comma,
            "peak_direction": peak_direction,
            "fit_window": fit_window,
        },
        "peak_groups": grouped,
        "trace_columns_info": cols_schema_info,
        "n_trace_files": len(trace_files),
        "n_valid_traces": len(valid_feats),
        "n_invalid_traces": len(invalid_feats),
        "invalid_traces": invalid_feats,
        "traces": [{k: v for k, v in f.items() if not k.startswith("_")} for f in features],
        "envelope_summary": envelope_summary,
        "cohort_feature_summary": cohort_features,
        "anomaly_counts": {
            "total_flagged": len(ranked_anomalies),
            "high_consensus": sum(1 for a in ranked_anomalies if a["consensus_level"] == "high_consensus"),
            "threshold_sensitive": sum(
                1 for a in ranked_anomalies if a["consensus_level"] == "threshold_sensitive"
            ),
            "borderline": sum(1 for a in ranked_anomalies if a["consensus_level"] == "borderline"),
            "saturated_count": sum(1 for f in valid_feats if f["saturation_suspected"]),
            "nan_affected_count": sum(1 for f in features if f["nan_count"] > 0),
        },
        "ranked_anomalies": ranked_anomalies,
        "diagnostic_plot_path": rendered_plot,
        "metadata_link": metadata_link,
        "matlab_data": [_inspect_mat_file(p) for p in mat_files],
        "matlab_scripts": [_inspect_m_script(p) for p in m_files],
    }


def _measure_trace(parsed, feature, direction, window):
    """Localize a signed peak and the largest subsequent loss without assuming fracture."""
    x, y, lines = parsed["x"], parsed["y"], np.asarray(parsed["valid_lines"])
    if not len(x):
        return
    sign = 1 if direction == "max" else -1
    k = int(np.argmax(y * sign))
    feature["selected_peak"] = {
        "x": x[k],
        "y": y[k],
        "line": int(lines[k]),
        "ties": int(np.sum(y == y[k])),
        "at_endpoint": k in (0, len(x) - 1),
    }
    feature["x_at_selected_peak"] = x[k]
    loss = -sign * np.diff(y)
    eligible = np.flatnonzero((np.arange(len(loss)) >= k) & (np.diff(lines) == 1) & (loss > 0))
    if eligible.size:
        j = eligible[np.argmax(loss[eligible])]
        feature["largest_postpeak_step"] = {
            "lines": lines[j : j + 2],
            "x": x[j : j + 2],
            "y": y[j : j + 2],
            "signed_delta": y[j + 1] - y[j],
        }
    if window is None:
        return
    a, b = window
    ix = np.flatnonzero((x >= a) & (x <= b))
    fit = feature["window_fit"] = {"n": len(ix), "requested": window}
    if len(ix) < 3 or np.any(np.diff(x) <= 0) or x[0] > a or x[-1] < b or np.any(np.diff(lines[ix]) != 1):
        fit["status"] = "unresolved: check coverage, monotonicity, gaps or n"
        return
    xx, yy = x[ix], y[ix]
    dx = xx - xx.mean()
    slope = float(dx @ (yy - yy.mean()) / (dx @ dx))
    intercept = float(yy.mean() - slope * xx.mean())
    residual = yy - (slope * xx + intercept)
    ss = float(np.sum((yy - yy.mean()) ** 2))
    fit.update(
        status="computed",
        lines=[lines[ix[0]], lines[ix[-1]]],
        actual=[xx[0], xx[-1]],
        slope=slope,
        intercept=intercept,
        rmse=float(np.sqrt(np.mean(residual**2))),
        r2=1 - float(residual @ residual) / ss if ss else None,
        extends_past_peak=bool(ix[-1] > k),
    )


def _group_peaks(features, cfg):
    """Compare linked peaks on identical axes. No sorting or merging of raw sample IDs."""
    groups = {}
    for f in features:
        group = (f.get("metadata") or {}).get("group")
        if group and group != "(blank)":
            key = (group, f.get("x_col_used"), f.get("y_col_used"))
            groups.setdefault(key, []).append(f)
    result = []
    for (group, x, y), members in groups.items():
        good = [f for f in members if f.get("valid_for_envelope")]
        rec = dict(
            group=group,
            axes=[x, y],
            n_linked=len(members),
            n_used=len(good),
            excluded_files=[f["file"] for f in members if not f.get("valid_for_envelope")],
        )
        result.append(rec)
        if not good:
            continue
        vals = np.array([f["selected_peak"]["y"] for f in good])
        q1, med, q3 = np.percentile(vals, [25, 50, 75])
        scale = 1.4826 * np.median(np.abs(vals - med))
        rec.update(
            median=med,
            q1=q1,
            q3=q3,
            mad_scaled=scale,
            mean=vals.mean(),
            sd=vals.std(ddof=1) if len(vals) > 1 else None,
        )
        for f, v in zip(good, vals):
            z = (v - med) / scale if len(vals) >= 4 and scale > 1e-12 else None
            f["group_comparison"] = dict(
                group=group,
                n=len(vals),
                median=med,
                delta=v - med,
                signed_robust_z=z,
                thresholds_crossed=[
                    t
                    for t in (cfg.get("feature_mad_z_soft", 3.0), cfg.get("feature_mad_z_strict", 3.5))
                    if z is not None and abs(z) >= t
                ],
            )
    return result
