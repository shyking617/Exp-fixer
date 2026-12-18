#!/usr/bin/env python3
"""Unified stateless CLI for experimental result interpretation, anomaly attribution, and contract audit."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from io_utils import discover_inputs, dump_json  # noqa: E402
from reconcile_audit import check_deliverables, reconcile_sources  # noqa: E402


def _split_csv_arg(val: Optional[str]) -> Optional[List[str]]:
    if not val:
        return None
    parts = [x.strip() for x in val.split(",") if x.strip()]
    return parts or None


def _summarize_scan(res: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "scanned_roots": res["scanned_roots"],
        "total_files": res["total_files"],
        "counts_by_kind": res["counts_by_kind"],
        "case_json_path": res["case_json_path"],
        "case_summary": res["case_summary"],
        "task_md_path": res["task_md_path"],
        "resources_yaml_path": res["resources_yaml_path"],
        "batch_directories": res.get("batch_directories", []),
        "key_files": res.get("key_files", [])[:50],
    }


def _summarize_tabular(res: Dict[str, Any]) -> Dict[str, Any]:
    sheets_compact = []
    for sh in res.get("sheets", []):
        if sh.get("empty"):
            sheets_compact.append({"sheet": sh.get("sheet"), "empty": True})
            continue
        cols_compact = [
            {
                "name": c["name"],
                "unit_hint": c.get("unit_hint"),
                "n_numeric": c["n_numeric"],
                "n_missing": c["n_missing"],
                "n_censored": c["n_censored"],
                "n_saturated": c["n_saturated"],
                "median": c.get("stats", {}).get("median"),
                "iqr": c.get("stats", {}).get("iqr"),
                "mean": c.get("stats", {}).get("mean"),
                "sd": c.get("stats", {}).get("sd"),
                "trend_significant": (c.get("trend_vs_row_order") or {}).get("significant"),
                "contrast": c.get("contrast"),
            }
            for c in sh.get("columns", [])[:25]
        ]
        sheets_compact.append(
            {
                "sheet": sh.get("sheet"),
                "header_row_1based": sh.get("header_row_1based"),
                "unit_row_1based": sh.get("unit_row_1based"),
                "preamble_rows": sh.get("preamble_rows", [])[:15],
                "n_data_rows": sh.get("n_data_rows"),
                "n_cols": sh.get("n_cols"),
                "group_cols_detected": sh.get("group_cols_detected"),
                "control_baseline_detected": sh.get("control_baseline_detected"),
                "formula_count": sh.get("formula_count"),
                "merged_cells_count": len(sh.get("merged_cells", [])),
                "anomaly_summary": sh.get("anomaly_summary"),
                "top_anomalies": sh.get("anomalies", [])[:15],
                "edge_case_flags": sh.get("edge_case_flags", [])[:15],
                "splits_analysis": sh.get("splits_analysis"),
                "columns_preview": cols_compact,
            }
        )
    return {
        "path": res.get("path"),
        "kind": res.get("kind"),
        "backend": res.get("backend"),
        "warning": res.get("warning"),
        "error": res.get("error"),
        "n_sheets": len(sheets_compact),
        "sheets": sheets_compact,
    }


def _summarize_curves(res: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "input_path": res.get("input_path"),
        "trace_columns_info": res.get("trace_columns_info"),
        "n_trace_files": res.get("n_trace_files"),
        "n_valid_traces": res.get("n_valid_traces"),
        "n_invalid_traces": res.get("n_invalid_traces"),
        "invalid_traces": res.get("invalid_traces", [])[:10],
        "envelope_summary": res.get("envelope_summary"),
        "cohort_feature_summary": res.get("cohort_feature_summary"),
        "anomaly_counts": res.get("anomaly_counts"),
        "top_ranked_anomalies": res.get("ranked_anomalies", [])[:20],
        "diagnostic_plot_path": res.get("diagnostic_plot_path"),
        "metadata_link": res.get("metadata_link"),
        "matlab_data": res.get("matlab_data"),
        "matlab_scripts": res.get("matlab_scripts"),
    }


def _summarize_pdf(res: Dict[str, Any]) -> Dict[str, Any]:
    if "error" in res:
        return res
    return {
        "path": res.get("path"),
        "backend": res.get("backend"),
        "n_pages": res.get("n_pages"),
        "low_text_pages": res.get("low_text_pages"),
        "ocr_status": res.get("ocr_status"),
        "ocr_pages_done": res.get("ocr_pages_done"),
        "dumped_text_path": res.get("dumped_text_path"),
        "selected_pages_text": res.get("selected_pages_text"),
        "query_hits": res.get("query_hits"),
        "unit_mentions_sample": res.get("unit_mentions_sample", [])[:25],
    }


def _emit(
    full_res: Dict[str, Any],
    summary_res: Dict[str, Any],
    out_path: Optional[str],
    full_json: bool,
    brief: bool,
) -> None:
    if out_path:
        dump_json(full_res, out_path=out_path)
    payload = full_res if full_json else summary_res
    if out_path and not full_json and brief:
        payload = {
            "full_report": out_path,
            "summary_limited": True,
            "keys": list(full_res),
            "error": full_res.get("error"),
            "warning": full_res.get("warning"),
            "overall_status": full_res.get("overall_status"),
            "counts": full_res.get("anomaly_counts", full_res.get("counts")),
            "trace_valid_total": [full_res.get("n_valid_traces"), full_res.get("n_trace_files")]
            if "traces" in full_res
            else None,
            "axes": full_res.get("trace_columns_info"),
            "metadata_error": (full_res.get("metadata_link") or {}).get("error"),
            "envelope_skip": (full_res.get("envelope_summary") or {}).get("skipped"),
            "sheet_index": [
                {
                    "sheet": s.get("sheet"),
                    "header": s.get("header_row_1based"),
                    "rows": s.get("n_data_rows"),
                    "flags": s.get("anomaly_summary"),
                }
                for s in full_res.get("sheets", [])
            ][:50],
        }
    print(dump_json(payload))


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="exp_audit.py",
        description="Stateless experimental result interpretation, anomaly attribution, and contract audit CLI.",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    # scan
    p_scan = sub.add_parser("scan", help="Inventory input files, case.json output_contract, and task.md.")
    p_scan.add_argument("paths", nargs="*", help="Optional paths/directories to scan.")
    p_scan.add_argument("--out", help="Write full JSON output to path.")
    p_scan.add_argument("--full-json", action="store_true", help="Print full JSON to stdout.")

    ranges = sub.add_parser("ranges", help="List worksheet blocks and recompute explicit raw ranges.")
    ranges.add_argument("path")
    ranges.add_argument("--plan", help="JSON array of A1 range checks")
    ranges.add_argument("--out")
    ranges.add_argument("--full-json", action="store_true")

    # tabular
    p_tab = sub.add_parser(
        "tabular", help="Profile .xlsx (all sheets) or .csv/.tsv tables and split experiments."
    )
    p_tab.add_argument("path", help="Path to .xlsx, .csv, or .tsv file.")
    p_tab.add_argument("--sheets", help="Comma-separated sheet names (default: all).")
    p_tab.add_argument("--group-cols", help="Comma-separated grouping column names.")
    p_tab.add_argument(
        "--contrast",
        nargs=3,
        metavar=("FIELD", "TEST", "REFERENCE"),
        help="Unpaired descriptive differences within other --group-cols strata.",
    )
    p_tab.add_argument("--value-cols", help="Comma-separated target numeric column names.")
    p_tab.add_argument("--mode", choices=["auto", "tabular", "splits"], default="auto")
    p_tab.add_argument("--split-col", help="Split/fold column name for splits mode.")
    p_tab.add_argument("--estimator-col", help="Estimator/model column name for splits mode.")
    p_tab.add_argument("--minimize", help="Comma-separated lower-is-better metrics (wide: wide_estimators).")
    p_tab.add_argument("--thresholds", help="Custom thresholds JSON file.")
    p_tab.add_argument("--out", help="Write full JSON output to path.")
    p_tab.add_argument("--full-json", action="store_true")

    # curves
    p_cur = sub.add_parser(
        "curves", help="Profile batch 1D traces, MATLAB files, metadata linking, and plots."
    )
    p_cur.add_argument("input_path", help="Directory of trace files (or single trace file).")
    p_cur.add_argument("--metadata", help="Optional metadata .xlsx or .csv file.")
    p_cur.add_argument("--metadata-sheet", help="Optional sheet name in metadata .xlsx.")
    p_cur.add_argument("--matlab", nargs="*", help="Optional additional .mat / .m paths.")
    p_cur.add_argument("--id-col", help="Sample ID column in metadata.")
    p_cur.add_argument("--group-col", help="Batch/group column in metadata.")
    p_cur.add_argument("--x-col", help="Trace X column index (0-based) or name substring.")
    p_cur.add_argument("--y-col", help="Trace Y column index (0-based) or name substring.")
    p_cur.add_argument("--decimal-comma", action="store_true", help="Decimal comma in semicolon/tab traces.")
    p_cur.add_argument(
        "--peak-direction",
        choices=("min", "max"),
        default="max",
        help="Select signed minimum or maximum; retain original values.",
    )
    p_cur.add_argument(
        "--fit-window",
        type=float,
        nargs=2,
        metavar=("X_LO", "X_HI"),
        help="Fit y = slope*x + intercept on this closed x interval.",
    )
    p_cur.add_argument("--plot-dir", help="Directory to save curves_diagnostic.png.")
    p_cur.add_argument("--thresholds", help="Custom thresholds JSON file.")
    p_cur.add_argument("--out", help="Write full JSON output to path.")
    p_cur.add_argument("--full-json", action="store_true")

    # pdf
    p_pdf = sub.add_parser("pdf", help="Extract PDF text per page, check scanned pages, and search evidence.")
    p_pdf.add_argument("pdf_path", help="Path to PDF file.")
    p_pdf.add_argument("--queries", nargs="*", help="Custom regex/keyword queries.")
    p_pdf.add_argument("--max-hits", type=int, default=15)
    p_pdf.add_argument("--pages", help="Page numbers/ranges to return full text for (e.g. '1-3,5').")
    p_pdf.add_argument("--dump-text", help="Write full page-delimited PDF text to this path.")
    p_pdf.add_argument(
        "--ocr", action="store_true", help="Enable OCR fallback on low-text pages if tools exist."
    )
    p_pdf.add_argument("--thresholds", help="Custom thresholds JSON file.")
    p_pdf.add_argument("--out", help="Write full JSON output to path.")
    p_pdf.add_argument("--full-json", action="store_true")

    # reconcile
    p_rec = sub.add_parser("reconcile", help="Reconcile IDs and numeric values across two sources.")
    p_rec.add_argument("left_path")
    p_rec.add_argument("right_path")
    p_rec.add_argument("--left-id-col")
    p_rec.add_argument("--right-id-col")
    p_rec.add_argument("--left-val-col")
    p_rec.add_argument("--right-val-col")
    p_rec.add_argument("--left-sheet")
    p_rec.add_argument("--right-sheet")
    p_rec.add_argument("--rel-tol", type=float)
    p_rec.add_argument("--abs-tol", type=float)
    p_rec.add_argument("--thresholds", help="Custom thresholds JSON file.")
    p_rec.add_argument("--out", help="Write full JSON output to path.")
    p_rec.add_argument("--full-json", action="store_true")

    # check
    p_chk = sub.add_parser("check", help="Read-only audit of output directory and result.json contract.")
    p_chk.add_argument("output_dir", help="Path to output directory (e.g. /app/output).")
    p_chk.add_argument("--case-json", help="Path to case.json (auto-checks /input/case.json if omitted).")
    p_chk.add_argument("--strict", action="store_true", help="Exit with code 2 if overall_status is FAIL.")
    p_chk.add_argument("--out", help="Write full JSON output to path.")
    p_chk.add_argument("--full-json", action="store_true")

    for command in sub.choices.values():
        command.add_argument("--brief", action="store_true", help="Print just the index when saving --out.")
    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.brief and (not args.out or args.full_json):
        parser.error("--brief requires --out and excludes --full-json")
    if args.cmd == "scan":
        full = discover_inputs(args.paths or None)
        _emit(full, _summarize_scan(full), args.out, args.full_json, args.brief)
        return 0

    if args.cmd == "ranges":
        import json

        from range_audit import audit

        plan = json.loads(Path(args.plan).read_text(encoding="utf-8-sig")) if args.plan else None
        report = audit(args.path, plan)
        summary = {
            "checks": report["counts"],
            "sheets": [[i["sheet"], i["shape"], len(i["blocks"])] for i in report["inventory"]],
        }
        _emit(report, summary if args.out else report, args.out, args.full_json, args.brief)
        return 0

    if args.cmd == "tabular":
        from tabular_engine import profile_tabular

        full = profile_tabular(
            args.path,
            sheets=_split_csv_arg(args.sheets),
            group_cols=_split_csv_arg(args.group_cols),
            value_cols=_split_csv_arg(args.value_cols),
            mode=args.mode,
            split_col=args.split_col,
            lower_is_better=_split_csv_arg(args.minimize) or (),
            contrast=args.contrast,
            estimator_col=args.estimator_col,
            thresholds_path=args.thresholds,
        )
        _emit(full, _summarize_tabular(full), args.out, args.full_json, args.brief)
        return 2 if full.get("error") else 0

    if args.cmd == "curves":
        from curves_engine import profile_curves

        full = profile_curves(
            args.input_path,
            metadata_path=args.metadata,
            matlab_paths=args.matlab,
            id_col=args.id_col,
            group_col=args.group_col,
            x_col=args.x_col,
            y_col=args.y_col,
            metadata_sheet=args.metadata_sheet,
            decimal_comma=args.decimal_comma,
            peak_direction=args.peak_direction,
            fit_window=args.fit_window,
            plot_dir=args.plot_dir,
            thresholds_path=args.thresholds,
        )
        _emit(full, _summarize_curves(full), args.out, args.full_json, args.brief)
        return 0

    if args.cmd == "pdf":
        from pdf_engine import inspect_pdf

        full = inspect_pdf(
            args.pdf_path,
            queries=args.queries,
            max_hits_per_query=args.max_hits,
            ocr_fallback=args.ocr,
            pages_spec=args.pages,
            dump_text_path=args.dump_text,
            thresholds_path=args.thresholds,
        )
        _emit(full, _summarize_pdf(full), args.out, args.full_json, args.brief)
        return 2 if full.get("error") else 0

    if args.cmd == "reconcile":
        full = reconcile_sources(
            args.left_path,
            args.right_path,
            left_id_col=args.left_id_col,
            right_id_col=args.right_id_col,
            left_val_col=args.left_val_col,
            right_val_col=args.right_val_col,
            left_sheet=args.left_sheet,
            right_sheet=args.right_sheet,
            rel_tol=args.rel_tol,
            abs_tol=args.abs_tol,
            thresholds_path=args.thresholds,
        )
        _emit(full, full, args.out, args.full_json, args.brief)
        return 0

    if args.cmd == "check":
        full = check_deliverables(args.output_dir, case_json_path=args.case_json)
        _emit(full, full, args.out, args.full_json, args.brief)
        if args.strict and full.get("overall_status") == "FAIL":
            return 2
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
