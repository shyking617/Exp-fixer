"""PDF text extraction, scanned-page detection, optional OCR fallback, and unit/evidence search."""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from io_utils import load_thresholds

DEFAULT_SCIENTIFIC_QUERIES = [
    r"(?:LOD|LOQ|ULOQ|limit of detection|quantitation|cut-?off|threshold|acceptance|criteria|specification)",
    r"(?:control|blank|placebo|vehicle|reference|baseline|calibration|standard)",
    r"(?:replicate|triplicate|duplicate|n\s*=|sample size|batch|lot|split|fold|CV)",
    r"(?:outlier|anomaly|deviation|excluded|saturated|missing|error|artifact|drift)",
    r"(?:p\s*[<>=]|ANOVA|t-?test|Wilcoxon|Spearman|Pearson|bootstrap|confidence interval|CI|SD|IQR|MAD)",
    r"(?:mg/mL|ug/mL|µg/mL|ng/mL|kN|MPa|GPa|mm|rpm|°C|mmol|µM|mM)",
]

NUM_UNIT_RE = re.compile(
    r"(?P<val>[+-]?\d+(?:\.\d+)?(?:\s*(?:±|\+/-)\s*\d+(?:\.\d+)?)?)\s*"
    r"(?P<unit>mg/mL|ug/mL|µg/mL|ng/mL|pg/mL|mg/L|ug/L|mmol/L|µmol/L|mol/L|mg|µg|ug|ng|g|kg|"
    r"mL|µL|uL|L|mm|cm|µm|um|nm|m|kN|N|MPa|GPa|kPa|Pa|Hz|kHz|ms|min|hr|h|s|mV|V|mA|A|ppm|ppb|°C|%)\b"
)


def _extract_pages_pdftotext(pdf_path: Path) -> Optional[List[str]]:
    if not shutil.which("pdftotext"):
        return None
    try:
        proc = subprocess.run(
            ["pdftotext", "-layout", str(pdf_path), "-"],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if proc.returncode != 0:
            return None
        raw = proc.stdout
        parts = raw.split("\x0c")
        if parts and parts[-1] == "":
            parts = parts[:-1]
        return parts
    except Exception:
        return None


def _extract_pages_pymupdf(pdf_path: Path) -> Optional[List[str]]:
    mod = None
    try:
        import pymupdf  # type: ignore
        mod = pymupdf
    except ImportError:
        try:
            import fitz  # type: ignore
            mod = fitz
        except ImportError:
            return None
    try:
        doc = mod.open(str(pdf_path))
        pages = [page.get_text("text") or "" for page in doc]
        doc.close()
        return pages
    except Exception:
        return None


def _extract_pages_pypdf(pdf_path: Path) -> Optional[List[str]]:
    try:
        import pypdf  # type: ignore
    except ImportError:
        return None
    try:
        reader = pypdf.PdfReader(str(pdf_path))
        return [(p.extract_text() or "") for p in reader.pages]
    except Exception:
        return None


def _extract_pages_pdfplumber(pdf_path: Path) -> Optional[List[str]]:
    try:
        import pdfplumber  # type: ignore
    except ImportError:
        return None
    try:
        with pdfplumber.open(str(pdf_path)) as pdf:
            return [(p.extract_text() or "") for p in pdf.pages]
    except Exception:
        return None


def _ocr_single_page(pdf_path: Path, page_1based: int) -> Optional[str]:
    if not (shutil.which("pdftoppm") and shutil.which("tesseract")):
        return None
    with tempfile.TemporaryDirectory() as tmpdir:
        prefix = str(Path(tmpdir) / "page")
        p1 = subprocess.run(
            ["pdftoppm", "-png", "-r", "200", "-f", str(page_1based), "-l", str(page_1based), str(pdf_path), prefix],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if p1.returncode != 0:
            return None
        imgs = sorted(Path(tmpdir).glob("page*.png"))
        if not imgs:
            return None
        p2 = subprocess.run(
            ["tesseract", str(imgs[0]), "stdout", "--psm", "6"],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if p2.returncode == 0:
            return p2.stdout
    return None


def _parse_page_spec(spec: Optional[str], max_page: int) -> List[int]:
    if not spec or not spec.strip():
        return []
    chosen: set[int] = set()
    for part in spec.split(","):
        p = part.strip()
        if not p:
            continue
        if "-" in p:
            a_s, b_s = p.split("-", 1)
            if a_s.strip().isdigit() and b_s.strip().isdigit():
                lo, hi = int(a_s.strip()), int(b_s.strip())
                for k in range(max(1, lo), min(max_page, hi) + 1):
                    chosen.add(k)
        elif p.isdigit():
            k = int(p)
            if 1 <= k <= max_page:
                chosen.add(k)
    return sorted(chosen)


def inspect_pdf(
    pdf_path: str | Path,
    queries: Optional[Sequence[str]] = None,
    max_hits_per_query: int = 15,
    ocr_fallback: bool = False,
    pages_spec: Optional[str] = None,
    dump_text_path: Optional[str | Path] = None,
    thresholds_path: Optional[str | Path] = None,
) -> Dict[str, Any]:
    """Extract PDF text per page, flag scanned pages, and search evidence with exact page/line citations."""
    p = Path(pdf_path)
    thresholds = load_thresholds(thresholds_path)
    low_thr = int(thresholds.get("pdf", {}).get("low_text_char_threshold", 40))

    backend_used = None
    pages: Optional[List[str]] = None
    for name, fn in (
        ("pdftotext", _extract_pages_pdftotext),
        ("pymupdf", _extract_pages_pymupdf),
        ("pypdf", _extract_pages_pypdf),
        ("pdfplumber", _extract_pages_pdfplumber),
    ):
        pages = fn(p)
        if pages is not None:
            backend_used = name
            break

    if pages is None:
        return {
            "path": str(p),
            "error": "No working PDF extraction backend found (tried pdftotext, pymupdf, pypdf, pdfplumber).",
        }

    low_text_pages: List[int] = []
    ocr_pages_done: List[int] = []
    ocr_status = "not_requested"
    page_stats: List[Dict[str, Any]] = []

    for idx, txt in enumerate(pages, start=1):
        stripped = txt.strip()
        is_low = len(stripped) < low_thr
        if is_low:
            low_text_pages.append(idx)
            if ocr_fallback:
                if shutil.which("pdftoppm") and shutil.which("tesseract"):
                    ocr_txt = _ocr_single_page(p, idx)
                    if ocr_txt:
                        pages[idx - 1] = ocr_txt
                        stripped = ocr_txt.strip()
                        ocr_pages_done.append(idx)
                        ocr_status = "completed"
                else:
                    ocr_status = "unavailable_missing_pdftoppm_or_tesseract"

        first_line = ""
        for ln in stripped.splitlines():
            if ln.strip():
                first_line = ln.strip()[:120]
                break
        page_stats.append({
            "page": idx,
            "char_count": len(stripped),
            "line_count": len(stripped.splitlines()),
            "low_text_suspected_scan": len(stripped) < low_thr,
            "preview_first_line": first_line,
        })

    active_queries = list(queries) if queries else DEFAULT_SCIENTIFIC_QUERIES
    query_hits: List[Dict[str, Any]] = []
    for q in active_queries:
        try:
            rx = re.compile(q, re.IGNORECASE)
        except re.error:
            rx = re.compile(re.escape(q), re.IGNORECASE)
        hits_for_q: List[Dict[str, Any]] = []
        for pno, txt in enumerate(pages, start=1):
            lines = txt.splitlines()
            for lno, line in enumerate(lines, start=1):
                if rx.search(line):
                    hits_for_q.append({
                        "page": pno,
                        "line_no": lno,
                        "excerpt": line.strip()[:220],
                    })
                    if len(hits_for_q) >= max_hits_per_query:
                        break
            if len(hits_for_q) >= max_hits_per_query:
                break
        query_hits.append({
            "query": q,
            "hit_count": len(hits_for_q),
            "hits": hits_for_q,
        })

    # Extract numeric + unit mentions for cross-source verification
    unit_mentions: List[Dict[str, Any]] = []
    for pno, txt in enumerate(pages, start=1):
        for lno, line in enumerate(txt.splitlines(), start=1):
            for m in NUM_UNIT_RE.finditer(line):
                unit_mentions.append({
                    "page": pno,
                    "line_no": lno,
                    "value_text": m.group("val"),
                    "unit": m.group("unit"),
                    "context": line.strip()[:160],
                })
                if len(unit_mentions) >= 120:
                    break
            if len(unit_mentions) >= 120:
                break
        if len(unit_mentions) >= 120:
            break

    selected_page_nums = _parse_page_spec(pages_spec, len(pages))
    selected_pages_text = [
        {"page": pno, "text": pages[pno - 1]}
        for pno in selected_page_nums
    ]

    dumped_path: Optional[str] = None
    if dump_text_path:
        dp = Path(dump_text_path)
        dp.parent.mkdir(parents=True, exist_ok=True)
        chunks = [f"=== PAGE {pno} ===\n{txt}\n" for pno, txt in enumerate(pages, start=1)]
        dp.write_text("\n".join(chunks), encoding="utf-8")
        dumped_path = str(dp)

    return {
        "path": str(p),
        "backend": backend_used,
        "n_pages": len(pages),
        "low_text_pages": low_text_pages,
        "ocr_status": ocr_status,
        "ocr_pages_done": ocr_pages_done,
        "dumped_text_path": dumped_path,
        "selected_pages_text": selected_pages_text,
        "pages": page_stats,
        "query_hits": query_hits,
        "unit_mentions_sample": unit_mentions[:60],
    }
