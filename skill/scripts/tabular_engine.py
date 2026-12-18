"""Tabular & multi-sheet workbook profiling, multi-threshold anomaly detection, and split/estimator analysis."""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
from io_utils import (
    index_to_col_letters,
    load_thresholds,
    read_delimited_rows,
    read_xlsx_workbook,
)
from scipy import stats

MISSING_TOKENS = {"", "na", "n/a", "nan", "none", "null", "-", "--", "."}
CENSORED_RE = re.compile(r"^(<|<=|≤)\s*\d|^nd$|^blq$|^bdl$|^<\s*(lod|loq|dl)", re.IGNORECASE)
SATURATED_RE = re.compile(r"^(>|>=|≥)\s*\d|^ovr$|^sat$|^saturat|^>\s*(uloq|alq|ul)", re.IGNORECASE)
EXCEL_ERR_TOKENS = {"#DIV/0!", "#VALUE!", "#REF!", "#NAME?", "#N/A", "#NUM!", "#NULL!"}
UNIT_HINT_RE = re.compile(
    r"(\b(mg|ug|µg|ng|pg|kg|g|ml|ul|µl|l|mm|cm|um|µm|nm|m|kn|n|pa|kpa|mpa|gpa|hz|khz|s|ms|min|h|hr|mv|v|ma|a|ppm|ppb|mol|mmol|umol|%|deg|°c|k)\b|"
    r"^\([^)]+\)$|^\[[^\]]+\]$)",
    re.IGNORECASE,
)

GROUP_COL_HINTS = (
    "batch",
    "group",
    "lot",
    "channel",
    "well",
    "plate",
    "cond",
    "treat",
    "arm",
    "cohort",
    "material",
    "site",
    "operator",
    "day",
    "run",
    "批次",
    "组",
    "通道",
    "孔",
)
SPLIT_COL_HINTS = ("split", "fold", "cv", "seed", "resample", "partition", "折", "划分")
ESTIMATOR_COL_HINTS = (
    "estimator",
    "model",
    "method",
    "classifier",
    "regressor",
    "algo",
    "algorithm",
    "pipeline",
    "模型",
    "方法",
    "算法",
)
ID_COL_HINTS = ("sample_id", "sample", "specimen", "id", "name", "subject", "run_id", "样本", "编号")
CONTROL_VAL_HINTS = (
    "control",
    "ctrl",
    "blank",
    "baseline",
    "vehicle",
    "placebo",
    "ref",
    "normal",
    "qc",
    "对照",
    "空白",
)


def _try_float(s: str) -> Optional[float]:
    txt = s.strip()
    if not txt:
        return None
    # Remove thousands commas inside numeric strings like "1,234.5"
    if re.match(r"^[+-]?\d{1,3}(,\d{3})+(\.\d+)?$", txt):
        txt = txt.replace(",", "")
    if txt.endswith("%"):
        try:
            v = float(txt[:-1].strip())
            return None if (math.isnan(v) or math.isinf(v)) else v / 100.0
        except ValueError:
            return None
    try:
        v = float(txt)
        return None if (math.isnan(v) or math.isinf(v)) else v
    except ValueError:
        return None


def _classify_token(raw: str) -> Tuple[str, Optional[float]]:
    s = raw.strip()
    if s.upper() in EXCEL_ERR_TOKENS:
        return ("excel_error", None)
    if s.lower() in MISSING_TOKENS:
        return ("missing", None)
    if CENSORED_RE.match(s):
        return ("censored", None)
    if SATURATED_RE.match(s):
        return ("saturated", None)
    val = _try_float(s)
    if val is not None:
        return ("numeric", val)
    return ("text", None)


def _infer_header_row(rows_raw: List[List[str]]) -> int:
    """Find best header row in the first 30 rows using width, text density, and following data rows."""
    best_idx = 0
    best_score = -1.0
    scan_limit = min(len(rows_raw), 30)
    for idx in range(scan_limit):
        row = rows_raw[idx]
        non_empty = [c.strip() for c in row if c.strip() != ""]
        if len(non_empty) < 2:
            continue
        text_count = sum(1 for c in non_empty if _try_float(c) is None)
        if text_count < max(1, len(non_empty) * 0.5):
            continue

        # Check following up to 5 non-empty rows for numeric data and comparable width
        follow_numeric = 0
        follow_width_match = 0
        checked = 0
        for nxt in rows_raw[idx + 1 : min(len(rows_raw), idx + 8)]:
            ne_nxt = [c.strip() for c in nxt if c.strip() != ""]
            if not ne_nxt:
                continue
            checked += 1
            if len(ne_nxt) >= max(2, int(0.6 * len(non_empty))):
                follow_width_match += 1
            if any(_try_float(c) is not None for c in ne_nxt):
                follow_numeric += 1
            if checked >= 5:
                break

        unit_penalty = 5.0 if _is_unit_row(row) else 0.0
        unit_below_bonus = 1.5 if (idx + 1 < len(rows_raw) and _is_unit_row(rows_raw[idx + 1])) else 0.0

        score = (
            1.5 * len(non_empty)
            + 1.0 * text_count
            + 1.2 * follow_width_match
            + 1.0 * follow_numeric
            + unit_below_bonus
            - unit_penalty
            - 0.02 * idx
        )
        if score > best_score:
            best_score = score
            best_idx = idx
    return best_idx


def _is_unit_row(row: List[str]) -> bool:
    non_empty = [c.strip() for c in row if c.strip() != ""]
    if not non_empty or any(_classify_token(c)[0] != "text" for c in non_empty):
        return False
    hits = sum(1 for c in non_empty if UNIT_HINT_RE.search(c) and _try_float(c) is None)
    return hits >= max(1, math.ceil(0.5 * len(non_empty)))


def _make_unique_headers(raw_headers: List[str], n_cols: int) -> List[str]:
    seen: Dict[str, int] = {}
    out: List[str] = []
    for c in range(n_cols):
        base = raw_headers[c].strip() if c < len(raw_headers) else ""
        if not base:
            base = f"col_{index_to_col_letters(c)}"
        cnt = seen.get(base, 0)
        seen[base] = cnt + 1
        out.append(base if cnt == 0 else f"{base}__{cnt + 1}")
    return out


def _robust_stats(vals: np.ndarray) -> Dict[str, Any]:
    n = int(vals.size)
    if n == 0:
        return {"n": 0}
    med = float(np.median(vals))
    q25, q75 = np.percentile(vals, [25.0, 75.0])
    iqr = float(q75 - q25)
    mad_raw = float(np.median(np.abs(vals - med)))
    mad_scaled = float(1.4826 * mad_raw)
    mean = float(np.mean(vals))
    sd = float(np.std(vals, ddof=1)) if n > 1 else None
    cv = float(sd / abs(mean)) if (sd is not None and abs(mean) > 1e-12) else None
    return {
        "n": n,
        "mean": mean,
        "sd": sd,
        "median": med,
        "q25": float(q25),
        "q75": float(q75),
        "iqr": iqr,
        "mad_raw": mad_raw,
        "mad_scaled": mad_scaled,
        "min": float(np.min(vals)),
        "max": float(np.max(vals)),
        "cv": cv,
    }


def _detect_outliers_in_vector(
    vals: np.ndarray,
    meta_rows: List[Dict[str, Any]],
    col_name: str,
    scope: str,
    cfg: Dict[str, Any],
) -> List[Dict[str, Any]]:
    n = int(vals.size)
    if n < 4:
        return []
    st = _robust_stats(vals)
    med = st["median"]
    mad_scaled = st["mad_scaled"]
    iqr = st["iqr"]
    q25, q75 = st["q25"], st["q75"]
    mean = st["mean"]
    sd = st["sd"]

    # Fallback scale if MAD is 0 (e.g. >50% identical values)
    mean_ad = float(np.mean(np.abs(vals - med)))
    mod_z_denom = mad_scaled if mad_scaled > 1e-12 else (1.253314 * mean_ad if mean_ad > 1e-12 else 0.0)

    mod_soft = float(cfg.get("modified_z_soft", 3.0))
    mod_strict = float(cfg.get("modified_z_strict", 3.5))
    iqr_soft = float(cfg.get("tukey_iqr_soft", 1.5))
    iqr_ext = float(cfg.get("tukey_iqr_extreme", 3.0))
    z_thr = float(cfg.get("classic_z_threshold", 3.0))

    out: List[Dict[str, Any]] = []
    for i in range(n):
        x = float(vals[i])
        methods: List[str] = []

        mod_z: Optional[float] = None
        if mod_z_denom > 1e-12:
            mod_z = abs(x - med) / mod_z_denom
            if mod_z >= mod_soft:
                methods.append(f"modified_z>={mod_soft}")
            if mod_z >= mod_strict:
                methods.append(f"modified_z>={mod_strict}")
        elif abs(x - med) > 1e-12:
            methods.append("deviates_from_zero_mad_constant")

        if iqr > 1e-12:
            if x < q25 - iqr_soft * iqr or x > q75 + iqr_soft * iqr:
                methods.append(f"tukey_iqr>{iqr_soft}")
            if x < q25 - iqr_ext * iqr or x > q75 + iqr_ext * iqr:
                methods.append(f"tukey_iqr>{iqr_ext}")

        z_val: Optional[float] = None
        if sd is not None and sd > 1e-12:
            z_val = abs(x - mean) / sd
            if z_val >= z_thr:
                methods.append(f"classic_z>={z_thr}")

        if not methods:
            continue

        strict_hit = (mod_z is not None and mod_z >= mod_strict) or (f"tukey_iqr>{iqr_ext}" in methods)
        families = sorted({m.split(">")[0] for m in methods})
        if strict_hit and len(families) >= 2:
            consensus = "high_consensus"
        elif len(methods) >= 2:
            consensus = "threshold_sensitive"
        else:
            consensus = "borderline"

        m = meta_rows[i]
        out.append(
            {
                "column": col_name,
                "scope": scope,
                "row_1based": m["row_1based"],
                "cell_ref": m["cell_ref"],
                "row_id": m.get("row_id"),
                "group": m.get("group"),
                "value": x,
                "baseline_median": med,
                "baseline_mad_scaled": mad_scaled,
                "baseline_iqr": iqr,
                "delta_from_median": x - med,
                "modified_z": mod_z,
                "classic_z": z_val,
                "methods_triggered": methods,
                "method_families": families,
                "scale_used": mod_z_denom,
                "scale_method": "MAD*1.4826"
                if mad_scaled > 1e-12
                else "mean_absolute_deviation_from_median*1.253314",
                "groups": m.get("groups"),
                "baseline_n": n,
                "consensus_level": consensus,
            }
        )
    return out


def _analyze_splits_mode(
    headers: List[str],
    data_rows: List[List[str]],
    row_numbers: List[int],
    lower_is_better: Sequence[str],
    split_col: str,
    estimator_col: Optional[str],
    value_cols: Optional[Sequence[str]],
    cfg_splits: Dict[str, Any],
    min_replicates: int,
) -> Dict[str, Any]:
    h_idx = {h: i for i, h in enumerate(headers)}
    si = h_idx[split_col]
    wide_format = estimator_col is None

    # Candidate numeric columns excluding split_col (& estimator_col if long format)
    numeric_cols: List[str] = []
    for ci, h in enumerate(headers):
        if h == split_col or (estimator_col and h == estimator_col):
            continue
        if value_cols and h not in value_cols:
            continue
        nums = 0
        non_empty = 0
        for row in data_rows:
            cell = row[ci] if ci < len(row) else ""
            kind, _ = _classify_token(cell)
            if kind != "missing":
                non_empty += 1
            if kind == "numeric":
                nums += 1
        if value_cols or (non_empty > 0 and nums >= max(1, math.ceil(0.6 * non_empty))):
            numeric_cols.append(h)

    alpha = float(cfg_splits.get("alpha", 0.05))
    n_boot = int(cfg_splits.get("bootstrap_iterations", 2000))
    seed = int(cfg_splits.get("bootstrap_seed", 42))
    small_n = int(cfg_splits.get("small_split_caution_n", 10))
    diff_mad_z = float(cfg_splits.get("split_diff_mad_z", 3.0))

    metrics_out: Dict[str, Any] = {}
    # Require a unique source cell per (metric, estimator, split). Never take the last duplicate.
    for mcol in ["wide_estimators"] if wide_format and numeric_cols else numeric_cols:
        cells = {}
        for r1, row in zip(row_numbers, data_rows):

            def get(i):
                return row[i].strip() if i < len(row) else ""

            fold = get(si)
            for col in numeric_cols if wide_format else [mcol]:
                est = col if wide_format else get(h_idx[estimator_col])
                ci = h_idx[col]
                cells.setdefault((est, fold), []).append(
                    {"ref": f"{index_to_col_letters(ci)}{r1}", "raw": get(ci)}
                )
        by_est = {}
        duplicate_pairs, excluded = [], []
        for (est, fold), src in cells.items():
            if est:
                by_est.setdefault(est, {})
            kind, v = _classify_token(src[0]["raw"])
            if len(src) > 1:
                duplicate_pairs.append(f"{est}:{fold}")
            if not est or not fold or len(src) != 1 or kind != "numeric":
                excluded.append(
                    {
                        "estimator": est,
                        "split": fold,
                        "cells": src,
                        "reason": "duplicate"
                        if len(src) > 1
                        else ("missing_key" if not est or not fold else kind),
                    }
                )
                continue
            by_est[est][fold] = v
        lower = mcol in lower_is_better
        est_summaries: Dict[str, Any] = {}
        for est, smap in sorted(by_est.items()):
            arr = np.array(list(smap.values()), dtype=float)
            st = _robust_stats(arr)
            st["insufficient_replicates"] = st["n"] < min_replicates
            st["small_split_caution"] = st["n"] < small_n
            est_summaries[est] = st

        est_names = sorted(by_est.keys())
        pairwise: List[Dict[str, Any]] = []
        rng = np.random.default_rng(seed)

        for idx_a in range(len(est_names)):
            for idx_b in range(idx_a + 1, len(est_names)):
                ea, eb = est_names[idx_a], est_names[idx_b]
                common_splits = sorted(set(by_est[ea].keys()) & set(by_est[eb].keys()))
                only_a = sorted(set(by_est[ea].keys()) - set(by_est[eb].keys()))
                only_b = sorted(set(by_est[eb].keys()) - set(by_est[ea].keys()))
                if not common_splits:
                    pairwise.append(
                        {
                            "estimator_a": ea,
                            "estimator_b": eb,
                            "n_matched_splits": 0,
                            "only_in_a": only_a,
                            "only_in_b": only_b,
                        }
                    )
                    continue

                va = np.array([by_est[ea][s] for s in common_splits], dtype=float)
                vb = np.array([by_est[eb][s] for s in common_splits], dtype=float)
                diffs = va - vb
                n_m = len(common_splits)
                diff_stats = _robust_stats(diffs)

                wins_a = int(np.sum(diffs > 1e-12))
                wins_b = int(np.sum(diffs < -1e-12))
                ties = int(n_m - wins_a - wins_b)

                if lower:
                    wins_a, wins_b = wins_b, wins_a
                ttest_p: Optional[float] = None
                wilcoxon_p: Optional[float] = None
                if n_m >= 3 and float(np.std(diffs, ddof=1)) > 1e-12:
                    _, p_t = stats.ttest_rel(va, vb)
                    ttest_p = float(p_t)
                nz = diffs[np.abs(diffs) > 1e-12]
                if n_m >= 3 and nz.size >= 1:
                    try:
                        _, p_w = stats.wilcoxon(nz)
                        wilcoxon_p = float(p_w)
                    except ValueError:
                        wilcoxon_p = None

                # Seeded bootstrap 95% CI for mean difference
                boot_ci: Optional[List[float]] = None
                if n_m >= 2:
                    idx_samples = rng.integers(0, n_m, size=(n_boot, n_m))
                    boot_means = diffs[idx_samples].mean(axis=1)
                    lo, hi = np.percentile(boot_means, [2.5, 97.5])
                    boot_ci = [float(lo), float(hi)]

                # Split-level anomaly & dominance check
                med_d = diff_stats["median"]
                mad_sd = diff_stats["mad_scaled"]
                split_outliers: List[Dict[str, Any]] = []
                loo_sign_flip = False
                mean_d = diff_stats["mean"]
                for k, sp in enumerate(common_splits):
                    d_val = float(diffs[k])
                    mz = abs(d_val - med_d) / mad_sd if mad_sd > 1e-12 else None
                    if mz is not None and mz >= diff_mad_z:
                        split_outliers.append(
                            {
                                "split": sp,
                                "diff": d_val,
                                "val_a": float(va[k]),
                                "val_b": float(vb[k]),
                                "modified_z": float(mz),
                            }
                        )
                    if n_m >= 3 and abs(mean_d) > 1e-12:
                        loo_mean = float((diffs.sum() - diffs[k]) / (n_m - 1))
                        if (loo_mean > 0 > mean_d) or (loo_mean < 0 < mean_d) or abs(loo_mean) <= 1e-12:
                            loo_sign_flip = True

                largest = float(np.max(np.abs(diffs)))
                per_split_deltas = [
                    {
                        "split": sp,
                        "val_a": float(va[k]),
                        "val_b": float(vb[k]),
                        "diff": float(diffs[k]),
                        "cell_a": cells[ea, sp][0]["ref"],
                        "cell_b": cells[eb, sp][0]["ref"],
                        "mean_without_split": float((diffs.sum() - diffs[k]) / (n_m - 1))
                        if n_m > 1
                        else None,
                    }
                    for k, sp in enumerate(common_splits)
                ]

                pairwise.append(
                    {
                        "estimator_a": ea,
                        "estimator_b": eb,
                        "n_matched_splits": n_m,
                        "only_in_a": only_a,
                        "only_in_b": only_b,
                        "diff_a_minus_b": diff_stats,
                        "zero_mad_deviations": [
                            s
                            for s, d in zip(common_splits, diffs)
                            if mad_sd <= 1e-12 and abs(d - med_d) > 1e-12
                        ],
                        "leave_one_out_range": [
                            min(d["mean_without_split"] for d in per_split_deltas),
                            max(d["mean_without_split"] for d in per_split_deltas),
                        ]
                        if n_m > 1
                        else None,
                        "largest_abs_difference_splits": [
                            s for s, d in zip(common_splits, diffs) if abs(abs(d) - largest) <= 1e-12
                        ],
                        "wins_a": wins_a,
                        "ties": ties,
                        "wins_b": wins_b,
                        "paired_t_pvalue": ttest_p,
                        "wilcoxon_pvalue": wilcoxon_p,
                        "bootstrap_mean_diff_95ci": boot_ci,
                        "alpha": alpha,
                        "small_split_caution": n_m < small_n,
                        "leave_one_split_out_sign_flip": loo_sign_flip,
                        "split_outliers": split_outliers,
                        "per_split_deltas": per_split_deltas,
                    }
                )

        metrics_out[mcol] = {
            "duplicate_estimator_split_pairs": duplicate_pairs,
            "excluded": excluded,
            "direction": "minimize" if lower else "maximize",
            "inference": "Exploratory only. Overlapping splits need not be independent.",
            "estimators": est_summaries,
            "pairwise_comparisons": pairwise,
        }

    unknown = set(lower_is_better) - set(metrics_out)
    if unknown:
        raise ValueError(f"Unknown --minimize metrics {sorted(unknown)}. Available: {list(metrics_out)}")
    return {
        "format": "wide" if wide_format else "long",
        "split_col": split_col,
        "estimator_col": estimator_col,
        "metrics": metrics_out,
    }


def _profile_single_table(
    source_path: str,
    sheet_name: Optional[str],
    rows_raw: List[List[str]],
    extra_meta: Dict[str, Any],
    group_cols: Optional[Sequence[str]],
    value_cols: Optional[Sequence[str]],
    mode: str,
    split_col: Optional[str],
    estimator_col: Optional[str],
    thresholds: Dict[str, Any],
    lower_is_better: Sequence[str] = (),
    contrast: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    cfg_tab = thresholds.get("tabular", {})
    cfg_splits = thresholds.get("splits_comparison", {})
    min_rep = int(cfg_tab.get("min_replicates", 3))
    min_grp = int(cfg_tab.get("min_group_size_for_within_group_outlier", 4))
    sp_alpha = float(cfg_tab.get("spearman_trend_alpha", 0.05))
    sp_min_n = int(cfg_tab.get("spearman_min_points", 5))

    if not rows_raw:
        return {
            "sheet": sheet_name,
            "empty": True,
            **extra_meta,
        }

    header_idx = _infer_header_row(rows_raw)
    preamble_rows = [
        {"row_1based": i + 1, "cells": [c.strip() for c in rows_raw[i] if c.strip() != ""]}
        for i in range(header_idx)
        if any(c.strip() != "" for c in rows_raw[i])
    ][:20]

    n_cols = max((len(r) for r in rows_raw), default=0)
    headers = _make_unique_headers(rows_raw[header_idx], n_cols)

    data_start_idx = header_idx + 1
    unit_row: Optional[List[str]] = None
    if data_start_idx < len(rows_raw) and _is_unit_row(rows_raw[data_start_idx]):
        unit_row = rows_raw[data_start_idx]
        data_start_idx += 1

    # Filter completely empty trailing/spacer rows while tracking true 1-based Excel row index
    data_rows_with_idx: List[Tuple[int, List[str]]] = []
    for r_idx in range(data_start_idx, len(rows_raw)):
        row = rows_raw[r_idx]
        if any(c.strip() != "" for c in row):
            data_rows_with_idx.append((r_idx + 1, row))

    # Determine grouping columns
    resolved_group_cols: List[str] = []
    if group_cols:
        resolved_group_cols = [g for g in group_cols if g in headers]
    else:
        for ci, h in enumerate(headers):
            hl = h.lower()
            if any(hint in hl for hint in GROUP_COL_HINTS):
                vals = {(row[ci].strip() if ci < len(row) else "") for _, row in data_rows_with_idx} - {""}
                if 2 <= len(vals) < len(data_rows_with_idx) and len(vals) <= max(
                    20, int(0.6 * len(data_rows_with_idx))
                ):
                    resolved_group_cols.append(h)

    # Identify row ID column for anomaly provenance
    id_col_idx: Optional[int] = None
    for ci, h in enumerate(headers):
        if any(
            re.search(r"(?:^|[ _-])" + k + r"(?:$|[ _-])", h.lower()) or (not k.isascii() and k in h)
            for k in ID_COL_HINTS
        ):
            id_col_idx = ci
            break
    if id_col_idx is None:
        for ci, h in enumerate(headers):
            non_empty = [r[ci].strip() for _, r in data_rows_with_idx[:20] if ci < len(r) and r[ci].strip()]
            if non_empty and sum(1 for v in non_empty if _try_float(v) is None) >= max(
                1, int(0.7 * len(non_empty))
            ):
                id_col_idx = ci
                break

    # Auto-detect split & estimator columns
    eff_split_col = split_col if (split_col and split_col in headers) else None
    eff_est_col = estimator_col if (estimator_col and estimator_col in headers) else None
    if eff_split_col is None:
        # Prefer the actual split identifier over an earlier seed or a CV metric.
        for key in SPLIT_COL_HINTS:
            eff_split_col = next(
                (h for h in headers if h.lower() in (key, key + "_id", key + "_index", key + " id")), None
            )
            if eff_split_col:
                break
        if not eff_split_col:
            eff_split_col = next(
                (h for h in headers if re.search(r"(?i)(?:^|[ _-])(split|fold|partition)(?:$|[ _-])", h)),
                None,
            )
    if eff_est_col is None:
        for h in headers:
            if value_cols and h in value_cols:
                continue
            if any(
                h.lower() in (k, k + "_id", k + "_name", k + " id", k + " name") for k in ESTIMATOR_COL_HINTS
            ):
                eff_est_col = h
                break

    h_to_i = {h: i for i, h in enumerate(headers)}
    requested = [*(group_cols or []), *(value_cols or []), split_col, estimator_col]
    missing_cols = [k for k in requested if k and k not in headers]
    if missing_cols:
        raise ValueError(
            f"{sheet_name}: missing columns {missing_cols}, inferred {headers}. Select --sheets or reshape."
        )
    active_group_cols = resolved_group_cols if group_cols else resolved_group_cols[:3]
    if contrast and (
        len(contrast) != 3
        or contrast[0] not in (group_cols or [])
        or not value_cols
        or contrast[1] == contrast[2]
        or set(group_cols) & set(value_cols)
    ):
        raise ValueError(
            "--contrast needs two distinct levels of one --group-cols column and explicit --value-cols"
        )
    control_baseline_detected: List[Dict[str, str]] = []
    for gcol in active_group_cols:
        gi = h_to_i[gcol]
        gvals = sorted({(row[gi].strip() if gi < len(row) else "") for _, row in data_rows_with_idx} - {""})
        for gv in gvals:
            if any(
                (ch in gv if not ch.isascii() else re.search(r"(?<![a-z])" + ch + r"(?![a-z])", gv.lower()))
                for ch in (*CONTROL_VAL_HINTS, "reference")
            ):
                control_baseline_detected.append({"group_col": gcol, "value": gv})

    columns_summary: List[Dict[str, Any]] = []
    anomalies: List[Dict[str, Any]] = []
    edge_flags: List[Dict[str, Any]] = []

    for ci, col_name in enumerate(headers):
        col_letter = index_to_col_letters(ci)
        unit_str = unit_row[ci].strip() if (unit_row and ci < len(unit_row)) else ""
        n_total = len(data_rows_with_idx)
        n_missing = 0
        n_censored = 0
        n_saturated = 0
        n_errors = 0
        special_tokens: List[Dict[str, Any]] = []
        numeric_vals: List[float] = []
        numeric_meta: List[Dict[str, Any]] = []
        text_vals: List[str] = []

        for r1, row in data_rows_with_idx:
            raw_cell = row[ci] if ci < len(row) else ""
            kind, num_v = _classify_token(raw_cell)
            cell_ref = f"{col_letter}{r1}"
            if kind == "missing":
                n_missing += 1
                special_tokens.append({"cell_ref": cell_ref, "row": r1, "kind": kind, "raw": raw_cell})
            elif kind == "censored":
                n_censored += 1
                special_tokens.append({"cell_ref": cell_ref, "row": r1, "kind": kind, "raw": raw_cell})
            elif kind == "saturated":
                n_saturated += 1
                special_tokens.append({"cell_ref": cell_ref, "row": r1, "kind": kind, "raw": raw_cell})
            elif kind == "excel_error":
                n_errors += 1
                special_tokens.append({"cell_ref": cell_ref, "row": r1, "kind": kind, "raw": raw_cell})
            elif kind == "numeric" and num_v is not None:
                numeric_vals.append(num_v)
                grp_map = {
                    gc: (row[h_to_i[gc]].strip() if h_to_i[gc] < len(row) else "") for gc in active_group_cols
                }
                primary_grp = grp_map[active_group_cols[0]] if active_group_cols else None
                row_id_val = (
                    row[id_col_idx].strip()
                    if (id_col_idx is not None and id_col_idx < len(row) and row[id_col_idx].strip())
                    else None
                )
                numeric_meta.append(
                    {
                        "row_1based": r1,
                        "cell_ref": cell_ref,
                        "row_id": row_id_val,
                        "group": primary_grp,
                        "groups": grp_map,
                    }
                )
            else:
                text_vals.append(raw_cell.strip())

        is_target_value = (not value_cols) or (col_name in value_cols)
        col_info: Dict[str, Any] = {
            "name": col_name,
            "col_letter": col_letter,
            "unit_hint": unit_str or None,
            "n_rows": n_total,
            "n_text": len(text_vals),
            "n_numeric": len(numeric_vals),
            "n_missing": n_missing,
            "n_censored": n_censored,
            "n_saturated": n_saturated,
            "n_excel_errors": n_errors,
            "special_tokens_sample": special_tokens[:10],
            "special_tokens": special_tokens,
        }

        if group_cols and len(group_cols) >= 2 and is_target_value and col_name not in group_cols:
            # Count all original records, including strata with no valid numeric readings.
            strata = {}
            for r1, row in data_rows_with_idx:
                key = tuple(row[h_to_i[g]].strip() if h_to_i[g] < len(row) else "" for g in group_cols)
                slot = strata.setdefault(
                    key, {"levels": dict(zip(group_cols, key)), "cells": [], "counts": {}, "values": []}
                )
                kind, v = _classify_token(row[ci] if ci < len(row) else "")
                slot["counts"][kind] = slot["counts"].get(kind, 0) + 1
                slot["cells"].append(f"{col_letter}{r1}")
                if kind == "numeric":
                    slot["values"].append(v)
            for slot in strata.values():
                slot["stats"] = _robust_stats(np.asarray(slot.pop("values")))
                slot["n_rows"] = len(slot["cells"])
                slot["limited_numeric_n"] = slot["stats"]["n"] < min_rep
            col_info["joint_groups"] = list(strata.values())

        if contrast and is_target_value:
            col_info["contrast"] = _contrast(contrast, group_cols, h_to_i, data_rows_with_idx, ci, col_letter)

        if n_missing:
            edge_flags.append({"type": "missing", "column": col_name, "count": n_missing})
        if n_censored > 0:
            edge_flags.append(
                {
                    "type": "censored_readings",
                    "column": col_name,
                    "count": n_censored,
                    "sample": [t for t in special_tokens if t["kind"] == "censored"][:5],
                }
            )
        if n_saturated > 0:
            edge_flags.append(
                {
                    "type": "saturated_or_over_range",
                    "column": col_name,
                    "count": n_saturated,
                    "sample": [t for t in special_tokens if t["kind"] == "saturated"][:5],
                }
            )
        if n_errors > 0:
            edge_flags.append(
                {
                    "type": "excel_formula_errors",
                    "column": col_name,
                    "count": n_errors,
                    "sample": [t for t in special_tokens if t["kind"] == "excel_error"][:5],
                }
            )

        if len(numeric_vals) > 0 and len(numeric_vals) >= len(text_vals):
            arr = np.array(numeric_vals, dtype=float)
            st = _robust_stats(arr)
            if st["n"] < min_rep:
                edge_flags.append(
                    {
                        "type": "insufficient_replicates",
                        "column": col_name,
                        "scope": "global",
                        "n": st["n"],
                        "min_required": min_rep,
                    }
                )

            # Monotonic trend across row order
            trend_info: Optional[Dict[str, Any]] = None
            if arr.size >= sp_min_n and float(np.std(arr)) > 1e-12:
                rho, pval = stats.spearmanr(np.arange(arr.size), arr)
                if not math.isnan(rho) and not math.isnan(pval):
                    trend_info = {
                        "spearman_rho_vs_row": float(rho),
                        "p_value": float(pval),
                        "significant": bool(pval < sp_alpha and abs(rho) >= 0.5),
                    }
            col_info["stats"] = st
            col_info["trend_vs_row_order"] = trend_info

            # Within-group summary & anomalies across detected group dimensions
            if (
                is_target_value
                and col_name not in (eff_split_col, eff_est_col, *active_group_cols)
                and (value_cols or ci != id_col_idx)
            ):
                anomalies.extend(_detect_outliers_in_vector(arr, numeric_meta, col_name, "global", cfg_tab))
                if active_group_cols:
                    by_group_all: Dict[str, Any] = {}
                    for gcol in active_group_cols:
                        by_g: Dict[str, List[int]] = {}
                        for idx_n, m in enumerate(numeric_meta):
                            gv = m.get("groups", {}).get(gcol) or "(blank)"
                            by_g.setdefault(gv, []).append(idx_n)
                        group_stats: Dict[str, Any] = {}
                        for gv, idxs in sorted(by_g.items()):
                            sub_arr = arr[idxs]
                            gst = _robust_stats(sub_arr)
                            group_stats[gv] = gst
                            if gst["n"] < min_rep:
                                edge_flags.append(
                                    {
                                        "type": "insufficient_replicates",
                                        "column": col_name,
                                        "scope": f"{gcol}={gv}",
                                        "n": gst["n"],
                                        "min_required": min_rep,
                                    }
                                )
                            if gst["n"] >= min_grp:
                                sub_meta = [numeric_meta[k] for k in idxs]
                                anomalies.extend(
                                    _detect_outliers_in_vector(
                                        sub_arr, sub_meta, col_name, f"within_group:{gcol}={gv}", cfg_tab
                                    )
                                )
                        by_group_all[gcol] = group_stats
                    col_info["by_group"] = by_group_all
        else:
            uniq = sorted(set(text_vals))
            col_info["n_unique_text"] = len(uniq)
            col_info["sample_values"] = uniq[:10]

        columns_summary.append(col_info)

    if mode == "splits" and not eff_split_col:
        raise ValueError("No split column found. Supply --split-col with an exact header.")
    splits_analysis: Optional[Dict[str, Any]] = None
    if (mode == "splits" and eff_split_col) or (mode == "auto" and eff_split_col and eff_est_col):
        splits_analysis = _analyze_splits_mode(
            headers=headers,
            data_rows=[r for _, r in data_rows_with_idx],
            row_numbers=[r1 for r1, _ in data_rows_with_idx],
            lower_is_better=lower_is_better,
            split_col=eff_split_col,
            estimator_col=eff_est_col,
            value_cols=value_cols,
            cfg_splits=cfg_splits,
            min_replicates=min_rep,
        )

    # Sort anomalies by consensus priority then modified_z
    rank_map = {"high_consensus": 0, "threshold_sensitive": 1, "borderline": 2}
    anomalies.sort(
        key=lambda a: (
            rank_map.get(a["consensus_level"], 3),
            -(a["modified_z"] if a["modified_z"] is not None else 0.0),
        )
    )

    return {
        "source_file": source_path,
        "sheet": sheet_name,
        "empty": False,
        "header_row_1based": header_idx + 1,
        "unit_row_1based": (header_idx + 2) if unit_row is not None else None,
        "preamble_rows": preamble_rows,
        "n_data_rows": len(data_rows_with_idx),
        "n_cols": len(headers),
        "headers": headers,
        "group_cols_detected": resolved_group_cols,
        "control_baseline_detected": control_baseline_detected,
        **extra_meta,
        "columns": columns_summary,
        "anomalies": anomalies,
        "anomaly_summary": {
            "total": len(anomalies),
            "unique_cells": len({a["cell_ref"] for a in anomalies}),
            "high_consensus": sum(1 for a in anomalies if a["consensus_level"] == "high_consensus"),
            "threshold_sensitive": sum(1 for a in anomalies if a["consensus_level"] == "threshold_sensitive"),
            "borderline": sum(1 for a in anomalies if a["consensus_level"] == "borderline"),
        },
        "edge_case_flags": [f for f in edge_flags if not value_cols or f.get("column") in value_cols],
        "splits_analysis": splits_analysis,
    }


def profile_tabular(
    path: str | Path,
    sheets: Optional[Sequence[str]] = None,
    group_cols: Optional[Sequence[str]] = None,
    value_cols: Optional[Sequence[str]] = None,
    mode: str = "auto",
    split_col: Optional[str] = None,
    estimator_col: Optional[str] = None,
    thresholds_path: Optional[str | Path] = None,
    lower_is_better: Sequence[str] = (),
    contrast: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Profile an .xlsx workbook (all sheets) or CSV/TSV file."""
    p = Path(path)
    thresholds = load_thresholds(thresholds_path)
    ext = p.suffix.lower()

    if ext in (".xlsx", ".xlsm"):
        wb = read_xlsx_workbook(p, target_sheets=sheets)
        sheet_reports = []
        for sh in wb["sheets"]:
            extra = {
                "merged_cells": sh["merged_cells"],
                "formula_count": sh["formula_count"],
                "sample_formulas": sh["sample_formulas"],
                "formulas": sh["formulas"],
                "uncached_formulas": [f["cell"] for f in sh["formulas"] if not f["cached_value"]],
                "comments": sh["comments"],
            }
            rep = _profile_single_table(
                source_path=str(p),
                sheet_name=sh["name"],
                rows_raw=sh["rows_raw"],
                extra_meta=extra,
                group_cols=group_cols,
                value_cols=value_cols,
                mode=mode,
                split_col=split_col,
                estimator_col=estimator_col,
                thresholds=thresholds,
                lower_is_better=lower_is_better,
                contrast=contrast,
            )
            sheet_reports.append(rep)
        if sheets and set(sheets) - {sh["name"] for sh in wb["sheets"]}:
            raise ValueError(f"Sheet selection not found: {sheets}")
        return {
            "path": str(p),
            "kind": "workbook",
            "backend": wb["backend"],
            "warning": wb.get("warning"),
            "n_sheets": len(sheet_reports),
            "sheet_names": [s["name"] for s in wb["sheets"]],
            "sheets": sheet_reports,
        }

    if ext == ".xls":
        try:
            import pandas as pd  # type: ignore

            xls_map = pd.read_excel(p, sheet_name=None, dtype=str, keep_default_na=False)
            sheet_reports = []
            for sname, df in xls_map.items():
                if sheets and sname not in sheets:
                    continue
                rows_raw = [list(df.columns.astype(str))] + df.values.tolist()
                rep = _profile_single_table(
                    source_path=str(p),
                    sheet_name=sname,
                    rows_raw=rows_raw,
                    extra_meta={
                        "merged_cells": [],
                        "formula_count": 0,
                        "sample_formulas": [],
                        "comments": [],
                    },
                    group_cols=group_cols,
                    value_cols=value_cols,
                    mode=mode,
                    split_col=split_col,
                    estimator_col=estimator_col,
                    thresholds=thresholds,
                    lower_is_better=lower_is_better,
                    contrast=contrast,
                )
                sheet_reports.append(rep)
            return {
                "path": str(p),
                "kind": "workbook_xls",
                "backend": "pandas_read_excel",
                "n_sheets": len(sheet_reports),
                "sheet_names": list(xls_map.keys()),
                "sheets": sheet_reports,
            }
        except Exception as exc:
            return {
                "path": str(p),
                "kind": "workbook_xls",
                "error": f"Failed to parse .xls: {exc}",
                "sheets": [],
            }

    delim_data = read_delimited_rows(p)
    rep = _profile_single_table(
        source_path=str(p),
        sheet_name=None,
        rows_raw=delim_data["rows_raw"],
        extra_meta={"encoding": delim_data["encoding"], "delimiter": delim_data["delimiter"]},
        group_cols=group_cols,
        value_cols=value_cols,
        mode=mode,
        split_col=split_col,
        estimator_col=estimator_col,
        thresholds=thresholds,
        lower_is_better=lower_is_better,
        contrast=contrast,
    )
    return {
        "path": str(p),
        "kind": "delimited_table",
        "sheets": [rep],
    }


def _contrast(contrast, groups, columns, rows, ci, letter):
    """Describe numeric rows only. Avoid pretending a pairing or independent replicates."""
    field, test, ref = contrast
    strata = [g for g in groups if g != field]
    buckets = {None: {test: [], ref: []}}
    omitted = []
    for row_no, row in rows:

        def get(j):
            return row[j].strip() if j < len(row) else ""

        level = get(columns[field])
        if level not in (test, ref):
            omitted.append(row_no)
            continue
        kind, value = _classify_token(get(ci))
        datum = (f"{letter}{row_no}", kind, value)
        buckets[None][level].append(datum)
        if strata:
            key = tuple(get(columns[g]) for g in strata)
            buckets.setdefault(key, {test: [], ref: []})[level].append(datum)
    if not all(buckets[None].values()):
        raise ValueError(f"Check {field} levels {test!r}, {ref!r}")
    summaries = []
    for key, arms in buckets.items():
        values = {}
        record = dict(stratum=dict(zip(strata, key)) if key is not None else None, arms={})
        for level, points in arms.items():
            vals = [(v, cell) for cell, k, v in points if k == "numeric"]
            values[level] = vals
            record["arms"][level] = dict(
                n_all=len(points),
                numeric_cells=[c for v, c in vals],
                excluded=[(c, k) for c, k, v in points if k != "numeric"],
                stats=_robust_stats(np.array([v for v, c in vals])),
            )
        summaries.append(record)
        if not all(values.values()) or (key and "" in key):
            record["status"] = "missing arm, stratum or numeric values"
            continue
        record["status"] = "descriptive"
        for method in ("mean", "median"):

            def center(g):
                return record["arms"][g]["stats"][method]

            delta = center(test) - center(ref)
            flips = []
            changes = []
            for arm, sign in [(test, 1), (ref, -1)]:
                vals = sorted(values[arm])
                n = len(vals)
                if n == 1:
                    continue
                for i, (v, cell) in enumerate(vals):
                    if method == "mean":
                        shift = (center(arm) - v) / (n - 1)
                    else:

                        def remaining(j):
                            return vals[j + int(i <= j)][0]

                        shifted = (remaining((n - 2) // 2) + remaining((n - 1) // 2)) / 2
                        shift = shifted - center(arm)
                    new = delta + sign * shift
                    changes.append((abs(shift), cell, new))
                    if delta * new < 0 and min(abs(delta), abs(new)) > 1e-12:
                        flips.append(cell)
            record[method] = dict(
                delta=delta,
                opposite_to_pooled=bool(
                    key
                    and delta * summaries[0][method]["delta"] < 0
                    and min(abs(delta), abs(summaries[0][method]["delta"])) > 1e-12
                ),
                reversal_cells=flips,
                most_influential=[],
            )
            if changes:
                biggest = max(changes)[0]
                record[method]["leave_one_range"] = [
                    min(z for _, _, z in changes),
                    max(z for _, _, z in changes),
                ]
                record[method]["most_influential"] = [
                    dict(cell=c, delta_without=z)
                    for change, c, z in changes
                    if biggest > 1e-12 and abs(change - biggest) < 1e-12
                ]
    return dict(field=field, test=test, reference=ref, other_level_rows=omitted, comparisons=summaries)
