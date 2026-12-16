#!/usr/bin/env python3
"""Comprehensive local verification suite for challenge-8354c69a skill."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from xml.sax.saxutils import escape

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
import numpy as np
from scipy import io as sio

SKILL_DIR = Path(__file__).resolve().parent.parent / "skill"
EXP_AUDIT = SKILL_DIR / "scripts" / "exp_audit.py"
TEMP_DIR = tempfile.TemporaryDirectory(prefix="audit8354-")
WORK_TMP = Path(TEMP_DIR.name)


def write_minimal_xlsx(
    path: Path,
    sheets: List[Tuple[str, List[List[Any]], Optional[List[str]]]],
) -> None:
    """Create a valid .xlsx file with shared strings, numbers, formulas (=...), and mergedCells using stdlib only."""
    shared_strings: List[str] = []
    ss_idx: Dict[str, int] = {}

    def _get_ss(s: str) -> int:
        if s not in ss_idx:
            ss_idx[s] = len(shared_strings)
            shared_strings.append(s)
        return ss_idx[s]

    def _col_let(c0: int) -> str:
        n = c0 + 1
        out = []
        while n > 0:
            n, r = divmod(n - 1, 26)
            out.append(chr(ord("A") + r))
        return "".join(reversed(out))

    sheet_xmls: List[str] = []
    for _, rows, merges in sheets:
        row_xml_parts: List[str] = []
        for r0, row in enumerate(rows):
            c_parts: List[str] = []
            for c0, val in enumerate(row):
                if val is None or val == "":
                    continue
                ref = f"{_col_let(c0)}{r0 + 1}"
                if isinstance(val, tuple) and len(val) == 2 and str(val[0]).startswith("="):
                    formula_str = escape(str(val[0])[1:])
                    cached = val[1]
                    c_parts.append(f'<c r="{ref}"><f>{formula_str}</f><v>{cached}</v></c>')
                elif isinstance(val, (int, float)) and not isinstance(val, bool):
                    c_parts.append(f'<c r="{ref}"><v>{val}</v></c>')
                else:
                    s_i = _get_ss(str(val))
                    c_parts.append(f'<c r="{ref}" t="s"><v>{s_i}</v></c>')
            row_xml_parts.append(f'<row r="{r0 + 1}">{"".join(c_parts)}</row>')

        merge_xml = ""
        if merges:
            m_tags = "".join(f'<mergeCell ref="{escape(m)}"/>' for m in merges)
            merge_xml = f'<mergeCells count="{len(merges)}">{m_tags}</mergeCells>'

        sxml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f'<sheetData>{"".join(row_xml_parts)}</sheetData>'
            f"{merge_xml}"
            "</worksheet>"
        )
        sheet_xmls.append(sxml)

    si_tags = "".join(f"<si><t>{escape(s)}</t></si>" for s in shared_strings)
    ss_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="{len(shared_strings)}" uniqueCount="{len(shared_strings)}">'
        f"{si_tags}</sst>"
    )

    wb_sheets = "".join(
        f'<sheet name="{escape(name)}" sheetId="{i+1}" r:id="rId{i+1}"/>'
        for i, (name, _, _) in enumerate(sheets)
    )
    wb_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f"<sheets>{wb_sheets}</sheets></workbook>"
    )

    rels = "".join(
        f'<Relationship Id="rId{i+1}" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        f'Target="worksheets/sheet{i+1}.xml"/>'
        for i in range(len(sheets))
    )
    rels += (
        f'<Relationship Id="rId{len(sheets)+1}" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" '
        'Target="sharedStrings.xml"/>'
    )
    wb_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f"{rels}</Relationships>"
    )

    ct_sheets = "".join(
        f'<Override PartName="/xl/worksheets/sheet{i+1}.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        for i in range(len(sheets))
    )
    ct_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>'
        f"{ct_sheets}</Types>"
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        "</Relationships>"
    )

    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", ct_xml)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", wb_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels_xml)
        zf.writestr("xl/sharedStrings.xml", ss_xml)
        for i, sxml in enumerate(sheet_xmls):
            zf.writestr(f"xl/worksheets/sheet{i+1}.xml", sxml)


def run_cli(args: List[str], expect_rc: int = 0) -> Dict[str, Any]:
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    proc = subprocess.run(
        [sys.executable, "-B", str(EXP_AUDIT), *args],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    if proc.returncode != expect_rc:
        raise AssertionError(
            f"CLI failed: args={args}\nrc={proc.returncode} (expected {expect_rc})\nstdout={proc.stdout}\nstderr={proc.stderr}"
        )
    return json.loads(proc.stdout)


def test_case_a_curves_matlab() -> Dict[str, Any]:
    case_dir = WORK_TMP / "case_a"
    traces_dir = case_dir / "traces"
    traces_dir.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(123)
    x = np.linspace(0.0, 10.0, 100)

    meta_rows: List[List[Any]] = [["sample_id", "batch", "reported_peak_N"]]
    for i in range(1, 61):
        sid = f"T{i:03d}"
        batch = "Batch_1" if i <= 30 else "Batch_2"
        y = 500.0 * np.sin(np.pi * np.clip(x / 12.0, 0.0, 1.0)) + rng.normal(0.0, 4.0, size=x.size)
        x_use = x.copy()

        if sid in ("T056", "T057"):
            # Low stiffness / shifted anomaly
            y = 240.0 * np.sin(np.pi * np.clip(x / 10.0, 0.0, 1.0)) + rng.normal(0.0, 3.0, size=x.size)
        elif sid == "T058":
            # Sensor saturation plateau at 450 N
            y = np.minimum(y, 430.0)
        elif sid == "T059":
            # Irregular step + NaNs
            x_use = np.sort(np.concatenate([np.linspace(0, 3, 20), np.linspace(3.5, 10, 80)]))
            y[10:15] = np.nan

        lines = ["# Bending trace", "disp_mm,force_N"]
        for xv, yv in zip(x_use, y):
            y_str = "NaN" if np.isnan(yv) else f"{yv:.4f}"
            lines.append(f"{xv:.4f},{y_str}")
        (traces_dir / f"{sid}.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")

        if sid != "T060":  # T060 intentionally orphan
            meta_rows.append([sid, batch, float(np.nanmax(y))])

    meta_xlsx = case_dir / "samples.xlsx"
    write_minimal_xlsx(meta_xlsx, [("Samples", meta_rows, None)])

    m_file = case_dir / "process_bending.m"
    m_file.write_text(
        "% Bending postprocessing\n"
        "scale_to_kN = 0.001;\n"
        "cutoff_N = 400.0;\n"
        "tbl = readtable('samples.xlsx');\n",
        encoding="utf-8",
    )
    mat_file = case_dir / "calibration.mat"
    sio.savemat(str(mat_file), {"calib_factor": np.array([1.0, 0.001]), "rig_offset": 0.05})

    plot_dir = case_dir / "plots"
    out_json = case_dir / "curves_out.json"
    res = run_cli([
        "curves", str(traces_dir),
        "--metadata", str(meta_xlsx),
        "--matlab", str(m_file), str(mat_file),
        "--plot-dir", str(plot_dir),
        "--out", str(out_json),
    ])

    assert res["n_trace_files"] == 60, res
    assert res["n_valid_traces"] == 60, res
    flagged = {a["stem"]: a for a in res["top_ranked_anomalies"]}
    for must_hit in ("T056", "T057", "T058", "T059"):
        assert must_hit in flagged, f"Expected {must_hit} in flagged anomalies, got {list(flagged.keys())}"
    assert flagged["T058"]["saturation_suspected"] is True
    assert flagged["T059"]["nan_count"] == 5
    assert res["metadata_link"]["orphan_traces"] == ["T060"]
    assert Path(res["diagnostic_plot_path"]).exists()
    assert len(res["matlab_scripts"]) == 1 and res["matlab_scripts"][0]["numeric_assignments_sample"]
    assert len(res["matlab_data"]) == 1 and len(res["matlab_data"][0]["variables"]) == 2
    return {
        "n_traces": res["n_trace_files"],
        "flagged_count": res["anomaly_counts"]["total_flagged"],
        "orphan_traces": res["metadata_link"]["orphan_traces"],
        "plot_created": Path(res["diagnostic_plot_path"]).exists(),
    }


def test_case_b_splits_and_low_rep() -> Dict[str, Any]:
    case_dir = WORK_TMP / "case_b"
    case_dir.mkdir(parents=True, exist_ok=True)
    splits_csv = case_dir / "iris_5split_2est.csv"
    rows = [
        "split,estimator,accuracy,f1_macro",
        "split_0,ModelA,0.920,0.915",
        "split_0,ModelB,0.960,0.958",
        "split_1,ModelA,0.930,0.928",
        "split_1,ModelB,0.965,0.963",
        "split_2,ModelA,0.910,0.908",
        "split_2,ModelB,0.950,0.949",
        "split_3,ModelA,0.940,0.939",
        "split_3,ModelB,0.750,0.740",  # single-split reversal outlier
        "split_4,ModelA,0.925,0.922",
        "split_4,ModelB,0.960,0.959",
    ]
    splits_csv.write_text("\n".join(rows) + "\n", encoding="utf-8")
    res = run_cli(["tabular", str(splits_csv), "--mode", "splits", "--out", str(case_dir / "splits.json")])
    sp = res["sheets"][0]["splits_analysis"]
    assert sp is not None
    pw = sp["metrics"]["accuracy"]["pairwise_comparisons"][0]
    assert pw["n_matched_splits"] == 5
    assert pw["small_split_caution"] is True
    assert pw["leave_one_split_out_sign_flip"] is True
    assert len(pw["split_outliers"]) >= 1
    assert pw["bootstrap_mean_diff_95ci"] is not None

    # Low replicate edge case (n=2)
    low_csv = case_dir / "low_rep.csv"
    low_csv.write_text("group,val\nCtrl,10.1\nCtrl,10.3\n", encoding="utf-8")
    res_low = run_cli(["tabular", str(low_csv)])
    flags = res_low["sheets"][0]["edge_case_flags"]
    assert any(f["type"] == "insufficient_replicates" for f in flags), flags
    return {
        "n_matched_splits": pw["n_matched_splits"],
        "split_outliers": len(pw["split_outliers"]),
        "loo_sign_flip": pw["leave_one_split_out_sign_flip"],
        "low_rep_flagged": True,
    }


def test_case_c_workbook_pdf_reconcile_check() -> Dict[str, Any]:
    case_dir = WORK_TMP / "case_c"
    case_dir.mkdir(parents=True, exist_ok=True)
    wb_path = case_dir / "cefixime_6sheet.xlsx"

    assay_rows: List[List[Any]] = [
        ["sample_id", "batch", "conc", "recovery_pct"],
        ["(ID)", "(Lot)", "(ug/mL)", "(%)"],
        ["C01", "Lot1", 12.1, 99.2],
        ["C02", "Lot1", 12.3, 100.4],
        ["C03", "Lot1", 11.9, 98.7],
        ["C04", "Lot1", 12.2, 99.8],
        ["C05", "Lot2", 148.5, 101.0],  # high-consensus outlier
        ["C06", "Lot2", 12.0, 99.5],
        ["C07", "Lot2", "<LOD", ""],
        ["C08", "Lot2", ">ULOQ", ""],
        ["SummaryMean", "", ("=AVERAGE(C3:C6)", 12.125), ""],
    ]
    sheets = [
        ("Overview", [["Study", "Cefixime Assay"], ["Sponsor", "Internal"]], ["A1:B1"]),
        ("Assay_Data", assay_rows, None),
        ("Batch_QC", [["batch", "qc_pass"], ["Lot1", "PASS"], ["Lot2", "CHECK"]], None),
        ("Stability", [["day", "conc_ug_mL"], [0, 12.2], [7, 12.1], [14, 11.8]], None),
        ("Calculations", [["metric", "val"], ["mean_lot1", ("=AVERAGE(Assay_Data!C3:C6)", 12.125)]], None),
        ("Notes", [["note"], ["Verify C05 dilution and Lot2 calibration"]], None),
    ]
    write_minimal_xlsx(wb_path, sheets)

    # 3-page PDF via matplotlib PdfPages
    pdf_path = case_dir / "cefixime_paper.pdf"
    with PdfPages(pdf_path) as pdf:
        for pno, body in enumerate([
            "Cefixime Bioanalytical Method Validation\nMethods: Calibration range LLOQ = 0.5 ug/mL, ULOQ = 100 ug/mL.\nAcceptance criteria: +/- 15% recovery, triplicate n = 3.",
            "Results & Batch Comparison\nLot1 mean concentration was 12.1 ug/mL (SD = 0.17 ug/mL).\nPotential outlier C05 requires dilution re-check.",
            "Discussion & Limitations\nOne reading reported as 121.0 mg/L in Table S2 reflects a 10x unit mismatch vs 12.1 ug/mL.",
        ], start=1):
            fig = plt.figure(figsize=(8.27, 11.69))
            fig.text(0.1, 0.85, f"Page {pno}\n\n{body}", fontsize=11, va="top")
            pdf.savefig(fig)
            plt.close(fig)

    res_tab = run_cli(["tabular", str(wb_path), "--out", str(case_dir / "wb.json")])
    assert res_tab["n_sheets"] == 6
    assay_sh = [s for s in res_tab["sheets"] if s["sheet"] == "Assay_Data"][0]
    assert assay_sh["formula_count"] == 1
    assert any(a["value"] == 148.5 and a["consensus_level"] == "high_consensus" for a in assay_sh["top_anomalies"])
    edge_types = {f["type"] for f in assay_sh["edge_case_flags"]}
    assert "censored_readings" in edge_types and "saturated_or_over_range" in edge_types

    res_pdf = run_cli(["pdf", str(pdf_path), "--out", str(case_dir / "pdf.json")])
    assert res_pdf["n_pages"] == 3
    assert sum(q["hit_count"] for q in res_pdf["query_hits"]) > 0

    # Reconcile 10x unit mismatch
    left_csv = case_dir / "recalc.csv"
    right_csv = case_dir / "reported.csv"
    left_csv.write_text("id,val\nC01,121.0\nC02,12.3\n", encoding="utf-8")
    right_csv.write_text("id,val\nC01,12.1\nC02,12.3\n", encoding="utf-8")
    res_rec = run_cli([
        "reconcile", str(left_csv), str(right_csv),
        "--left-id-col", "id", "--right-id-col", "id",
        "--left-val-col", "val", "--right-val-col", "val",
    ])
    assert res_rec["numeric_summary"]["n_unit_scale_alerts"] == 1

    # Deliverable check: valid vs invalid
    case_json = case_dir / "case.json"
    case_json.write_text(json.dumps({
        "case_id": "cefixime-test-01",
        "output_contract": {
            "type": "object",
            "required": ["case_id", "status", "trends", "anomalies", "sources", "uncertainty"],
            "additionalProperties": False,
            "properties": {
                "case_id": {"type": "string"},
                "status": {"type": "string"},
                "trends": {"type": "object"},
                "anomalies": {"type": "array"},
                "sources": {"type": "array"},
                "uncertainty": {"type": "array"},
            },
        },
    }), encoding="utf-8")

    out_ok = case_dir / "out_ok"
    out_ok.mkdir(exist_ok=True)
    (out_ok / "result.json").write_text(json.dumps({
        "case_id": "cefixime-test-01",
        "status": "complete",
        "trends": {"summary": "Stable baseline except C05."},
        "anomalies": [{"sample": "C05", "value": 148.5}],
        "sources": [{"file": "cefixime_6sheet.xlsx", "sheet": "Assay_Data"}],
        "uncertainty": ["Unit mismatch 121.0 mg/L vs 12.1 ug/mL unresolved."],
    }), encoding="utf-8")
    chk_ok = run_cli(["check", str(out_ok), "--case-json", str(case_json), "--strict"], expect_rc=0)
    assert chk_ok["overall_status"] == "PASS", chk_ok

    out_bad = case_dir / "out_bad"
    out_bad.mkdir(exist_ok=True)
    (out_bad / "result.json").write_text(json.dumps({
        "case_id": "wrong-id",
        "status": "TODO fill",
        "extra_field": 123,
    }), encoding="utf-8")
    chk_bad = run_cli(["check", str(out_bad), "--case-json", str(case_json), "--strict"], expect_rc=2)
    assert chk_bad["overall_status"] == "FAIL"

    return {
        "sheets_parsed": res_tab["n_sheets"],
        "pdf_pages": res_pdf["n_pages"],
        "unit_scale_alerts": res_rec["numeric_summary"]["n_unit_scale_alerts"],
        "check_ok": chk_ok["overall_status"],
        "check_bad": chk_bad["overall_status"],
    }


def test_minimal_example() -> Dict[str, Any]:
    ex_dir = SKILL_DIR / "examples" / "minimal_example"
    res_scan = run_cli(["scan", str(ex_dir)])
    res_tab = run_cli(["tabular", str(ex_dir / "sample_assay.csv"), "--group-cols", "batch"])
    assert res_tab["sheets"][0]["anomaly_summary"]["high_consensus"] >= 1
    out_min = WORK_TMP / "min_out"
    out_min.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ex_dir / "sample_result_example.json", out_min / "result.json")
    res_chk = run_cli(["check", str(out_min), "--case-json", str(ex_dir / "sample_case.json"), "--strict"])
    assert res_chk["overall_status"] == "PASS", res_chk
    return {"scan_files": res_scan["total_files"], "check": res_chk["overall_status"]}


def verify_skill_package_compliance() -> Dict[str, Any]:
    files = []
    total_bytes = 0
    max_file_bytes = 0
    bad_utf8 = []
    symlinks = []
    secret_hits = []
    banned_exts = {".pdf", ".docx", ".pptx", ".xlsx", ".png", ".jpg", ".pyc", ".pyo", ".zip"}

    for p in sorted(SKILL_DIR.rglob("*")):
        if p.is_symlink():
            symlinks.append(str(p))
        if p.is_dir():
            assert p.name != "__pycache__", f"Forbidden __pycache__ in {p}"
            continue
        assert p.suffix.lower() not in banned_exts, f"Binary/forbidden file in skill/: {p}"
        sz = p.stat().st_size
        assert sz <= 500_000, f"File exceeds 500KB: {p} ({sz} bytes)"
        total_bytes += sz
        max_file_bytes = max(max_file_bytes, sz)
        files.append(str(p.relative_to(SKILL_DIR)))
        try:
            txt = p.read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            bad_utf8.append(str(p))
            continue
        if "asp_" in txt:
            secret_hits.append(str(p))

    assert not symlinks, f"Symlinks found: {symlinks}"
    assert not bad_utf8, f"Non-UTF8 files: {bad_utf8}"
    assert not secret_hits, f"Possible token leak in: {secret_hits}"
    assert len(files) <= 50, f"Too many files: {len(files)} > 50"
    assert total_bytes <= 2_000_000, f"Total size > 2MB: {total_bytes}"

    # Verify SKILL.md frontmatter
    skill_md = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    assert skill_md.startswith("---\n")
    fm_end = skill_md.index("\n---\n", 4)
    fm = skill_md[4:fm_end]
    assert "name: exp-fixer" in fm and "description:" in fm

    # py_compile check without leaving __pycache__
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    for pyf in sorted((SKILL_DIR / "scripts").glob("*.py")):
        proc = subprocess.run(
            [sys.executable, "-B", "-c", f"import py_compile; py_compile.compile({str(pyf)!r}, cfile={str(WORK_TMP / 'test.pyc')!r}, doraise=True)"],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        assert proc.returncode == 0, f"py_compile failed for {pyf}: {proc.stderr}"

    return {
        "file_count": len(files),
        "total_bytes": total_bytes,
        "max_file_bytes": max_file_bytes,
        "files": files,
    }


def test_stress_a2_197_3col_curves() -> Dict[str, Any]:
    """197 3-column bending traces (Time_s, Disp_mm, Force_N) with zero-tails + Sheet 2 banner metadata."""
    case_dir = WORK_TMP / "stress_a2"
    traces_dir = case_dir / "raw_traces"
    traces_dir.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(777)
    t = np.linspace(0.0, 20.0, 100)
    disp = np.linspace(0.0, 12.0, 100)

    meta_rows: List[List[Any]] = [
        ["Bending Study Log"],
        ["Generated 2026-12"],
        ["specimen_id", "batch", "note"],
    ]
    for i in range(1, 198):
        sid = f"B{i:03d}"
        batch = "Batch_X" if i <= 100 else "Batch_Y"
        # Normal bending curve with post-fracture zero tail (last 20% = 0.0)
        force = np.where(disp <= 9.5, 450.0 * np.sin(np.pi * disp / 9.5), 0.0)
        force = np.maximum(0.0, force + rng.normal(0.0, 2.5, size=disp.size))
        force[82:] = 0.0  # crisp zero post-fracture tail

        if sid in ("B194", "B195"):
            force = np.where(disp <= 9.5, 190.0 * np.sin(np.pi * disp / 9.5), 0.0)
        elif sid == "B196":
            # True upper-rail sensor clipping at 380 N
            force = np.minimum(force, 380.0)
        elif sid == "B197":
            pass  # orphan trace

        lines = ["Time_s,Disp_mm,Force_N"]
        for tv, dv, fv in zip(t, disp, force):
            lines.append(f"{tv:.3f},{dv:.4f},{fv:.4f}")
        (traces_dir / f"{sid}.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
        if sid != "B197":
            meta_rows.append([f"{sid}.csv", batch, "ok"])

    meta_xlsx = case_dir / "study_workbook.xlsx"
    write_minimal_xlsx(
        meta_xlsx,
        [
            ("Overview", [["Title", "197 Bending Traces"], ["Rig", "Instron"]], None),
            ("Specimens", meta_rows, None),
        ],
    )
    (case_dir / "case.json").write_text(json.dumps({"case_id": "stress-a2"}), encoding="utf-8")
    (case_dir / "postproc.m").write_text("gain = 1000;\n", encoding="utf-8")

    # Verify smart scan collapses 197 traces into batch_directories while surfacing workbook/case.json/m
    scan_res = run_cli(["scan", str(case_dir)])
    assert len(scan_res["batch_directories"]) == 1
    assert scan_res["batch_directories"][0]["count"] == 197
    key_names = {k["name"] for k in scan_res["key_files"]}
    assert {"case.json", "study_workbook.xlsx", "postproc.m"} <= key_names, key_names

    cur_res = run_cli([
        "curves", str(traces_dir),
        "--metadata", str(meta_xlsx),
        "--out", str(case_dir / "curves197.json"),
    ])
    assert cur_res["n_trace_files"] == 197
    assert cur_res["trace_columns_info"]["x_col_used"] == "Disp_mm"
    assert cur_res["trace_columns_info"]["y_col_used"] == "Force_N"
    # Critical check: zero-tail curves must NOT be flagged saturated; only B196 should be saturated!
    assert cur_res["anomaly_counts"]["saturated_count"] == 1, cur_res["anomaly_counts"]
    high = {a["stem"] for a in cur_res["top_ranked_anomalies"] if a["consensus_level"] == "high_consensus"}
    assert {"B194", "B195", "B196"} <= high, high
    assert cur_res["metadata_link"]["sheet_used"] == "Specimens"
    assert cur_res["metadata_link"]["header_row_1based"] == 3
    assert cur_res["metadata_link"]["n_matched"] == 196
    assert cur_res["metadata_link"]["orphan_traces"] == ["B197"]
    return {
        "n_traces": cur_res["n_trace_files"],
        "x_col": cur_res["trace_columns_info"]["x_col_used"],
        "y_col": cur_res["trace_columns_info"]["y_col_used"],
        "saturated_count": cur_res["anomaly_counts"]["saturated_count"],
        "meta_sheet": cur_res["metadata_link"]["sheet_used"],
        "n_matched": cur_res["metadata_link"]["n_matched"],
    }


def test_stress_b2_wide_splits() -> Dict[str, Any]:
    """Wide-format 5-split / 2-estimator table."""
    case_dir = WORK_TMP / "stress_b2"
    case_dir.mkdir(parents=True, exist_ok=True)
    wide_csv = case_dir / "iris_wide_splits.csv"
    wide_csv.write_text(
        "fold,LogisticRegression,RandomForest\n"
        "1,0.933,0.967\n"
        "2,0.967,0.967\n"
        "3,0.900,0.933\n"
        "4,0.933,0.967\n"
        "5,0.967,0.967\n",
        encoding="utf-8",
    )
    res = run_cli(["tabular", str(wide_csv), "--mode", "splits"])
    sp = res["sheets"][0]["splits_analysis"]
    assert sp["format"] == "wide", sp
    pw = sp["metrics"]["wide_estimators"]["pairwise_comparisons"][0]
    assert pw["n_matched_splits"] == 5
    assert len(pw["per_split_deltas"]) == 5
    return {"format": sp["format"], "n_matched": pw["n_matched_splits"], "deltas": len(pw["per_split_deltas"])}


def test_stress_c2_12sheet_preamble_sparse_pdf() -> Dict[str, Any]:
    """12-sheet workbook with 14-row preamble, sparse XML cells omitting r, shared formula, multi-group + pdf --pages."""
    case_dir = WORK_TMP / "stress_c2"
    case_dir.mkdir(parents=True, exist_ok=True)
    wb_path = case_dir / "cefixime_12sheet.xlsx"

    # Build 12 sheets cleanly; Sheet_12 uses raw custom XML with omitted cell 'r' and shared formula
    sheets_spec: List[Tuple[str, List[List[Any]], Optional[List[str]]]] = []
    for k in range(1, 11):
        sheets_spec.append((f"Sheet_{k}", [["Info", f"Section {k}"], ["Val", k * 10]], None))

    preamble_sheet: List[List[Any]] = [[f"Preamble line {r}", f"Note {r}"] for r in range(1, 15)]
    preamble_sheet.append(["sample_id", "batch", "group", "conc", "auc"])
    preamble_sheet.append(["(ID)", "(Lot)", "(Arm)", "(ug/mL)", "(ug*h/mL)"])
    preamble_sheet.extend([
        ["S01", "LotA", "Control", 10.2, 50.1],
        ["S02", "LotA", "Control", 10.0, 49.8],
        ["S03", "LotA", "Control", 10.3, 50.4],
        ["S04", "LotA", "Control", 10.1, 50.0],
        ["S05", "LotB", "Treated", 10.4, 51.0],
        ["S06", "LotB", "Treated", 10.2, 50.5],
        ["S07", "LotB", "Treated", 95.0, 50.2],  # high-consensus outlier
        ["S08", "LotB", "Treated", 10.1, 49.9],
    ])
    sheets_spec.append(("Primary_Assay", preamble_sheet, ["A1:B1"]))
    sheets_spec.append(("Summary_Shared", [["id", "x", "y"], ["R1", 5, 10]], None))

    write_minimal_xlsx(wb_path, sheets_spec)

    # Patch sheet12 XML inside the zip to test omitted cell 'r' and shared <f t="shared"/>
    patched_bytes = None
    with zipfile.ZipFile(wb_path, "r") as zin:
        buf_path = case_dir / "patched.xlsx"
        with zipfile.ZipFile(buf_path, "w", compression=zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                data = zin.read(item.filename)
                if item.filename == "xl/worksheets/sheet12.xml":
                    sparse_xml = (
                        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
                        '<row><c t="inlineStr"><is><t>id</t></is></c><c t="inlineStr"><is><t>val</t></is></c><c t="inlineStr"><is><t>calc</t></is></c></row>'
                        '<row><c t="inlineStr"><is><t>R1</t></is></c><c><v>5</v></c><c><f t="shared" si="0"/><v>10</v></c></row>'
                        '</sheetData></worksheet>'
                    ).encode("utf-8")
                    zout.writestr(item, sparse_xml)
                else:
                    zout.writestr(item, data)
    shutil.move(str(buf_path), str(wb_path))

    res = run_cli(["tabular", str(wb_path), "--full-json"])
    assert res["n_sheets"] == 12
    prim = [s for s in res["sheets"] if s["sheet"] == "Primary_Assay"][0]
    assert prim["header_row_1based"] == 15, prim["header_row_1based"]
    assert len(prim["preamble_rows"]) == 14
    assert set(prim["group_cols_detected"]) >= {"batch", "group"}
    assert any(c["value"] == "Control" for c in prim["control_baseline_detected"])
    conc_col = [c for c in prim["columns"] if c["name"] == "conc"][0]
    assert "batch" in conc_col["by_group"] and "group" in conc_col["by_group"]
    assert any(a.get("row_id") == "S07" and a["consensus_level"] == "high_consensus" for a in prim["anomalies"])

    s12 = [s for s in res["sheets"] if s["sheet"] == "Summary_Shared"][0]
    assert s12["headers"] == ["id", "val", "calc"]
    assert s12["formula_count"] == 1

    # Test pdf --pages and --dump-text using case_c pdf
    pdf_p = WORK_TMP / "case_c" / "cefixime_paper.pdf"
    dump_txt = case_dir / "dumped.txt"
    pdf_res = run_cli(["pdf", str(pdf_p), "--pages", "1,3", "--dump-text", str(dump_txt)])
    assert [x["page"] for x in pdf_res["selected_pages_text"]] == [1, 3]
    assert dump_txt.exists() and "=== PAGE 2 ===" in dump_txt.read_text(encoding="utf-8")

    return {
        "n_sheets": res["n_sheets"],
        "primary_header_row": prim["header_row_1based"],
        "sparse_s12_headers": s12["headers"],
        "pdf_pages_selected": [x["page"] for x in pdf_res["selected_pages_text"]],
    }


def main() -> int:

    report = {
        "case_a": test_case_a_curves_matlab(),
        "case_b": test_case_b_splits_and_low_rep(),
        "case_c": test_case_c_workbook_pdf_reconcile_check(),
        "stress_a2": test_stress_a2_197_3col_curves(),
        "stress_b2": test_stress_b2_wide_splits(),
        "stress_c2": test_stress_c2_12sheet_preamble_sparse_pdf(),
        "minimal_example": test_minimal_example(),
        "package_compliance": verify_skill_package_compliance(),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
