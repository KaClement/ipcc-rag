"""Split the full IPCC AR6 reports into processing units (SPM, TS, chapters, annexes).

A unit is a page range of a full-report PDF. Each unit becomes one `doc_id` (e.g. AR6_WGI_Ch02).
Reference lists, contributor/reviewer lists, indexes and front matter are left out: they are
20-30% of the pages and only add noise to retrieval.
Page numbers are 0-based PDF page indexes, `end` inclusive.
"""
import re
from dataclasses import dataclass, asdict
from pathlib import Path

import pypdfium2 as pdfium


@dataclass
class Unit:
    doc_id: str
    report: str
    kind: str          # spm | ts | chapter | ccp (cross-chapter paper) | atlas | annex | syr
    title: str
    pdf: str
    start: int
    end: int

    @property
    def pages(self):
        return self.end - self.start + 1

    def as_dict(self):
        return {**asdict(self), "pages": self.pages}


def _toc(pdf, depth=2):
    out = []
    for bm in pdf.get_toc(max_depth=depth):
        dest = bm.get_dest()
        if dest is not None:
            out.append((bm.level, bm.get_title().strip(), dest.get_index()))
    return out


def _lines(pdf, i, n=12):
    text = pdf[i].get_textpage().get_text_range()
    return [l.strip() for l in text.splitlines() if l.strip()][:n]


def _references_page(pdf, start, end):
    """First page in [start, end] whose top lines contain a 'References' heading."""
    for i in range(start + 2, end + 1):
        if "References" in _lines(pdf, i, 8):
            return i
    return None


def _units_wgi(path):
    pdf = pdfium.PdfDocument(path)
    toc = _toc(pdf)
    top = [(t, p) for l, t, p in toc if l == 0]
    units = []
    for k, (title, start) in enumerate(top):
        end = (top[k + 1][1] - 1) if k + 1 < len(top) else len(pdf) - 1
        if title in ("Report Cover", "Front Matter", "Index") or re.match(r"Annex (IX|X):", title):
            continue
        refs = [p for l, t, p in toc if l == 1 and t == "References" and start < p <= end]
        end = refs[0] if refs else end
        if title == "Summary for Policymakers":
            units.append(Unit("AR6_WGI_SPM", "WGI", "spm", title, path, start, end))
        elif title == "Technical Summary":
            units.append(Unit("AR6_WGI_TS", "WGI", "ts", title, path, start, end))
        elif m := re.match(r"(\d+): (.*)", title):
            units.append(Unit(f"AR6_WGI_Ch{int(m[1]):02d}", "WGI", "chapter", m[2], path, start, end))
        elif title == "Atlas":
            units.append(Unit("AR6_WGI_Atlas", "WGI", "atlas", title, path, start, end))
        elif m := re.match(r"Annex ([IVX]+): (.*)", title):
            units.append(Unit(f"AR6_WGI_Annex{m[1]}", "WGI", "annex", m[2], path, start, end))
    pdf.close()
    return units


def _units_wgii(path):
    pdf = pdfium.PdfDocument(path)
    toc = _toc(pdf)
    entries = [(l, t, p) for l, t, p in toc]
    units = []
    starts = sorted({p for _, _, p in entries} | {len(pdf)})
    def next_start(p):
        return min(s for s in starts if s > p) - 1
    for l, title, start in entries:
        title = re.sub(r"\s+", " ", title)
        end = next_start(start)
        if l == 0 and title == "Summary for Policymakers":
            units.append(Unit("AR6_WGII_SPM", "WGII", "spm", title, path, start, end))
        elif l == 0 and title == "Technical Summary":
            units.append(Unit("AR6_WGII_TS", "WGII", "ts", title, path, start, end))
        elif l == 1 and (m := re.match(r"Chapter (\d+) (.*)", title)):
            end = _references_page(pdf, start, end) or end
            units.append(Unit(f"AR6_WGII_Ch{int(m[1]):02d}", "WGII", "chapter", m[2], path, start, end))
        elif l == 1 and (m := re.match(r"Cross-Chapter Paper (\d+) (.*)", title)):
            end = _references_page(pdf, start, end) or end
            units.append(Unit(f"AR6_WGII_CCP{m[1]}", "WGII", "ccp", m[2], path, start, end))
        elif l == 1 and (m := re.match(r"Annex (I|II|III) (.*)", title)):
            units.append(Unit(f"AR6_WGII_Annex{m[1]}", "WGII", "annex", m[2], path, start, end))
    pdf.close()
    return units


WGIII_CHAPTERS = [
    "Introduction and Framing", "Emissions Trends and Drivers",
    "Mitigation Pathways Compatible with Long-term Goals", "Mitigation and Development Pathways in the Near to Mid-term",
    "Demand, Services and Social Aspects of Mitigation", "Energy Systems",
    "Agriculture, Forestry, and Other Land Uses (AFOLU)", "Urban Systems and Other Settlements", "Buildings",
    "Transport", "Industry", "Cross-sectoral Perspectives", "National and Sub-national Policies and Institutions",
    "International Cooperation", "Investment and Finance", "Innovation, Technology Development and Transfer",
    "Accelerating the Transition in the Context of Sustainable Development",
]


def _units_wgiii(path):
    """WGIII bookmarks are Word anchors; chapters are found from their 'Executive Summary' and
    'References' bookmarks, and the title page from the 'Coordinating Lead Authors' line."""
    pdf = pdfium.PdfDocument(path)
    toc = [(t, p) for l, t, p in _toc(pdf, 1) if not t.startswith(("_", "OLE_", "bbib", "bookmark="))]
    ts_start = next(p for t, p in toc if t.startswith("TS.1"))
    exec_summaries = [p for t, p in toc if t == "Executive Summary"]
    refs = sorted(p for t, p in toc if t == "References")

    def title_page(before, lookback=6):
        for i in range(before, max(before - lookback, 0), -1):
            if any(l.startswith("Coordinating Lead Authors") for l in _lines(pdf, i, 40)):
                return i
        return before - 2

    units = []
    # SPM and TS: their title pages precede the first section bookmark
    ts_title = title_page(ts_start, 10)
    spm_title = next(i for i in range(0, ts_title)                       # title page: "Summary for / Policymakers"
                     if " ".join(_lines(pdf, i, 3)).startswith("Summary for Policymakers"))
    units.append(Unit("AR6_WGIII_SPM", "WGIII", "spm", "Summary for Policymakers", path, spm_title, ts_title - 1))
    ch1_title = title_page(exec_summaries[0])
    units.append(Unit("AR6_WGIII_TS", "WGIII", "ts", "Technical Summary", path, ts_title, ch1_title - 1))
    for n, es in enumerate(exec_summaries, start=1):
        start = title_page(es)
        end = next(r for r in refs if r > es)
        title = WGIII_CHAPTERS[n - 1] if n <= len(WGIII_CHAPTERS) else f"Chapter {n}"
        units.append(Unit(f"AR6_WGIII_Ch{n:02d}", "WGIII", "chapter", title, path, start, end))
    pdf.close()
    return units


def discover_units(data_dir: Path):
    """All units of the AR6 reports found in data_dir (SYR is one unit)."""
    units = []
    syr = data_dir / "IPCC_AR6_SYR_FullVolume.pdf"
    if syr.exists():
        n = len(pdfium.PdfDocument(syr))
        units.append(Unit("AR6_SYR_FullVolume", "SYR", "syr", "Synthesis Report", str(syr), 0, n - 1))
    for name, fn in [("WGI", _units_wgi), ("WGII", _units_wgii), ("WGIII", _units_wgiii)]:
        path = data_dir / f"IPCC_AR6_{name}_FullReport.pdf"
        if path.exists():
            units += fn(str(path))
    return units
