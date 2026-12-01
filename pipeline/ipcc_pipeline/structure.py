"""Raw Docling JSON -> structured tables (sections, elements, figures, tables, cells, edges) -> chunks.

Ported from notebooks/preprocessing.ipynb and generalized from the SYR to every AR6 unit
(SPM, TS, chapters, cross-chapter papers, annexes).

    out = structure(unit, raw_json, figures_dir, tables_dir)   # dict of DataFrames + figure rows
    out["chunks"] = build_chunks(out, max_chars=1500)
    write_parquet(out, parquet_dir)
"""
import datetime
import re
import unicodedata
from collections import defaultdict
from pathlib import Path

import pandas as pd
import pypdfium2 as pdfium
from docling_core.types.doc import (
    DocItemLabel, DoclingDocument, PictureItem, SectionHeaderItem, TableItem,
)

# --- Patterns (IPCC conventions, all reports) -----------------------------------------------------
_PREFIX = r"(?:(?:Cross-(?:Section|Chapter|Working\s+Group)\s+)?(?:Box|FAQ)\s*[A-Za-z]*\.?\s*\d+(?:\.\d+)?,?\s+)?"
_NUM = r"([A-Za-z]{0,5}\.?\d+(?:\.\d+)?)"
_FIG = r"(" + _PREFIX + r"Figure\s+" + _NUM + r")"
FIG_CAPTION_START = re.compile(r"^" + _FIG + r"\s*[:.|]?\s")          # "Figure 2.1 | ...", "Figure SPM.1: ..."
FIG_CAPTION_MID = re.compile(r"(?<=\s)" + _FIG + r"\s*[:|]\s")          # "...figure text Figure SPM.5: ..."
TAB_CAPTION = re.compile(r"^(" + _PREFIX + r"Table\s+" + _NUM + r")")
BOX = re.compile(r"^((?:Cross-(?:Section|Chapter|Working\s+Group)\s+)?Box\s*[A-Za-z]*\.?\s*\d+(?:\.\d+)?|FAQ\s+[\w.]+)", re.I)
BOX_ID = re.compile(r"Box\s*\.?\s*([A-Za-z]*\.?\d+(?:\.\d+)?)", re.I)
NUM_DIGITS = re.compile(r"(?:^|(?<=\s))(\d+\.\d+(?:\.\d+)*)\.?\s+(?=[A-Z])")          # 2.1 / 2.1.1.
NUM_PREFIXED = re.compile(r"^((?:TS|SPM|Atlas|CCP\d*)\.\d+(?:\.\d+)*)\.?\s+(?=[A-Z])")  # TS.2.1 / Atlas.4
NUM_LETTER = re.compile(r"^([A-F])[.:]\s+(?=[A-Z])")                                 # A. Current Status
STATEMENT = re.compile(r"^([A-F]\.\d+(?:\.\d+)*)\s+(?=\S)")                          # A.1 headline statements
PANEL = re.compile(r"^[a-h]\d?\)\s")                                                 # "b) Risks differ by system"
FRONT_PARTS = {"Front matter", "Foreword", "Preface"}
REPORTS = r"(?:WGIII|WGII|WGI|SR1\.5|SRCCL|SROCC|AR5|SYR)"
REF_PART = r"(?:SPM|TS|Chapter|Annex|Cross-Chapter Box|CCB|FAQ)"

CONFIDENCE_TERMS = [
    "very high confidence", "high confidence", "medium confidence", "low confidence", "very low confidence",
    "virtually certain", "extremely likely", "very likely", "more likely than not", "about as likely as not",
    "exceptionally unlikely", "extremely unlikely", "very unlikely", "unlikely", "likely",
    "robust evidence", "medium evidence", "limited evidence",
    "high agreement", "medium agreement", "low agreement",
]
CONF_RE = re.compile(r"\b(" + "|".join(map(re.escape, CONFIDENCE_TERMS)) + r")\b", re.I)
ANNOT_FIELDS = {"figure_type": None, "description": None, "key_findings": [], "variables": [],
                "regions": [], "scenarios": [], "time_period": None}


def clean_text(s):
    s = unicodedata.normalize("NFKC", s).replace("­", "")
    return re.sub(r"\s+", " ", s).strip()


def confidence_terms(text):
    return sorted({m.lower() for m in CONF_RE.findall(text)})


def match_fig_caption(text):
    if m := FIG_CAPTION_START.match(text):
        return m, 0
    if m := FIG_CAPTION_MID.search(text[:120]):
        return m, m.start()
    return None, None


def part_name(unit):
    """Top-level node of a unit: 'SPM' / 'TS' / 'Chapter 2: Changing State ...' (SYR: from page headers)."""
    kind, doc_id, title = unit["kind"], unit["doc_id"], unit["title"]
    if kind == "spm":
        return "SPM", "Summary for Policymakers"
    if kind == "ts":
        return "TS", "Technical Summary"
    if kind == "chapter":
        n = int(re.search(r"Ch(\d+)", doc_id)[1])
        return f"Chapter {n}", f"Chapter {n}: {title}"
    if kind == "ccp":
        n = re.search(r"CCP(\d+)", doc_id)[1]
        return f"CCP{n}", f"Cross-Chapter Paper {n}: {title}"
    if kind == "annex":
        n = re.search(r"Annex([IVX]+)", doc_id)[1]
        return f"Annex {n}", f"Annex {n}: {title}"
    return title, title                                    # atlas


def structure(unit, raw_json, figures_dir: Path, tables_dir: Path, verbose=True):
    """unit: dict with doc_id, report, kind, title, pdf. Returns a dict of DataFrames and lists."""
    DOC_ID, REPORT, KIND = unit["doc_id"], unit["report"], unit["kind"]
    doc = DoclingDocument.load_from_json(raw_json)
    pages_all = sorted(doc.pages)

    def make_id(kind, n):
        return f"{DOC_ID}__{kind}_{n:05d}"

    def bbox_bl(item):
        prov = item.prov[0]
        return prov.bbox.to_bottom_left_origin(doc.pages[prov.page_no].size.height)

    def parent_kind(item):
        return item.parent.cref.split("/")[1] if item.parent else None

    # --- page context ---------------------------------------------------------------------------
    header_part, printed_page, running_headers = {}, {}, set()

    def part_from_header(text):
        t = text.strip()
        if t == "Summary for Policymakers": return "SPM"
        if m := re.match(r"^Section (\d+)$", t): return f"Section {m[1]}"
        if t in ("Foreword", "Preface", "Index"): return t
        if t.startswith("Annex"): return "Annexes"
        return None

    for t in doc.texts:
        p = t.prov[0].page_no if t.prov else None
        if t.label == DocItemLabel.PAGE_HEADER:
            running_headers.add(clean_text(t.text))
            if KIND == "syr" and (part := part_from_header(t.text)) and p not in header_part:
                header_part[p] = part
        elif t.label == DocItemLabel.PAGE_FOOTER and re.fullmatch(r"\d{1,4}", t.text.strip()):
            printed_page[p] = t.text.strip()

    if KIND == "syr":
        page_part = pd.Series(header_part).reindex(pages_all).bfill().ffill()
        page_part[page_part.index < min(header_part)] = "Front matter"
        page_part = page_part.to_dict()
        part_start = {}
        for p, part in sorted(header_part.items()):
            part_start.setdefault(part, p)
        first_part, first_title = "Front matter", "Front matter"
    else:
        first_part, first_title = part_name(unit)
        page_part = {p: first_part for p in pages_all}
        part_start = {first_part: pages_all[0]}

    # --- figures ----------------------------------------------------------------------------------
    MIN_W, MIN_H, PAD, SCALE = 60, 40, 4, 2.0
    for old in [*figures_dir.glob(f"{DOC_ID}__*"), *tables_dir.glob(f"{DOC_ID}__*")]:
        old.unlink()

    def descendants(item):
        for ref in item.children:
            child = ref.resolve(doc)
            yield child
            yield from descendants(child)

    captions, seen = [], set()
    for t in doc.texts:
        if not t.prov or parent_kind(t) == "tables" or t.label in (DocItemLabel.PAGE_HEADER, DocItemLabel.PAGE_FOOTER):
            continue
        text = clean_text(t.text)
        m, start = match_fig_caption(text)
        if m and m[1] not in seen:
            seen.add(m[1])
            captions.append({"item": t, "label": clean_text(m[1]), "number": m[2], "page": t.prov[0].page_no,
                             "y": bbox_bl(t).t, "text": text[start:], "prefix": text[:start].strip()})

    pics = [p for p in doc.pictures if p.prov]
    candidates = [p for p in pics if bbox_bl(p).width >= MIN_W and bbox_bl(p).height >= MIN_H
                  and page_part[p.prov[0].page_no] not in FRONT_PARTS]

    assign, method = {}, {}
    for p in candidates:
        page, y = p.prov[0].page_no, (bbox_bl(p).t + bbox_bl(p).b) / 2
        same = [c for c in captions if c["page"] == page]
        if same:
            assign[p.self_ref] = min(same, key=lambda c: abs(c["y"] - y))["label"]
            method[p.self_ref] = "same_page"
    used_pages = {c["label"]: set() for c in captions}
    for p in candidates:
        if p.self_ref in assign:
            used_pages[assign[p.self_ref]].add(p.prov[0].page_no)
    for p in sorted((p for p in candidates if p.self_ref not in assign), key=lambda p: p.prov[0].page_no):
        page = p.prov[0].page_no
        later = [c for c in captions if page < c["page"] <= page + 2
                 and all(c["page"] - 2 <= q <= c["page"] for q in used_pages[c["label"]])]
        if later:
            assign[p.self_ref], method[p.self_ref] = later[0]["label"], "next_page"
            used_pages[later[0]["label"]].add(page)

    groups = defaultdict(list)
    for p in candidates:
        groups[assign.get(p.self_ref, p.self_ref)].append(p)

    caption_by_label = {c["label"]: c for c in captions}
    pdf = pdfium.PdfDocument(unit["pdf"])
    figure_rows, figure_regions, caption_refs = [], [], set()
    for k, (key, members) in enumerate(sorted(groups.items(), key=lambda kv: (kv[1][0].prov[0].page_no, -bbox_bl(kv[1][0]).t))):
        figure_id = make_id("fig", k)
        cap = caption_by_label.get(key)
        if cap:
            caption_refs.add(cap["item"].self_ref)
        pages, image_paths, inner = sorted({p.prov[0].page_no for p in members}), [], []
        for page in pages:
            on_page = [p for p in members if p.prov[0].page_no == page]
            l = min(bbox_bl(p).l for p in on_page) - PAD; r = max(bbox_bl(p).r for p in on_page) + PAD
            b = min(bbox_bl(p).b for p in on_page) - PAD; t = max(bbox_bl(p).t for p in on_page) + PAD
            on_page += [q for q in pics if q not in candidates and q.prov[0].page_no == page
                        and l <= bbox_bl(q).l and bbox_bl(q).r <= r and b <= bbox_bl(q).b and bbox_bl(q).t <= t]
            members += [q for q in on_page if q not in members]
            figure_regions.append({"figure_id": figure_id, "page": page, "l": l, "r": r, "b": b, "t": t})
            H = doc.pages[page].size.height
            img = pdf[page - 1].render(scale=SCALE).to_pil()
            crop = img.crop((l * SCALE, (H - t) * SCALE, r * SCALE, (H - b) * SCALE))
            out = figures_dir / f"{figure_id}_p{page}.png"
            crop.save(out)
            image_paths.append(str(out))
        for p in members:
            inner += [clean_text(x.text) for x in descendants(p) if hasattr(x, "text") and x.text.strip()]
        if cap and cap["prefix"]:
            inner.append(cap["prefix"])
        figure_rows.append({
            "figure_id": figure_id, "doc_id": DOC_ID,
            "label": cap["label"] if cap else None, "number": cap["number"] if cap else None,
            "caption": cap["text"] if cap else (clean_text(members[0].caption_text(doc)) or None),
            "pages": pages, "page_printed": printed_page.get(pages[0]), "image_paths": image_paths,
            "n_pictures": len(members),
            "assignment": "caption" if cap and all(method.get(p.self_ref) == "same_page" for p in members if p in candidates)
                          else ",".join(sorted({method.get(p.self_ref, "none") for p in members if p in candidates})),
            "inner_text": inner, **{k: (list(v) if isinstance(v, list) else v) for k, v in ANNOT_FIELDS.items()},
        })
    pdf.close()
    picture_text_refs = {x.self_ref for p in pics for x in descendants(p)}

    # --- walk: sections, elements, tables -----------------------------------------------------------
    def in_figure(item, header=False):
        if not item.prov:
            return None
        bb, page = bbox_bl(item), item.prov[0].page_no
        cx, cy = (bb.l + bb.r) / 2, (bb.t + bb.b) / 2
        for reg in figure_regions:
            if reg["page"] != page:
                continue
            if reg["l"] - 6 <= cx <= reg["r"] + 6 and reg["b"] - 6 <= cy <= reg["t"] + 6:
                return reg["figure_id"]
            overlap = min(bb.r, reg["r"]) - max(bb.l, reg["l"])
            if header and overlap > 0.5 * bb.width and 0 <= bb.b - reg["t"] <= 45:
                return reg["figure_id"]
        return None

    def part_from_heading(text):
        if KIND != "syr":
            return None
        if text.endswith("Summary for Policymakers"): return "SPM"
        if m := re.match(r"^Section (\d+)\b", text): return f"Section {m[1]}"
        if m := re.match(r"^(\d)\.\s+[A-Z][a-z]", text): return f"Section {m[1]}"
        if text in ("Foreword", "Preface", "Index", "Annexes"): return text
        return None

    sections, elements, tables, table_cells = [], [], [], []
    figures_by_id = {f["figure_id"]: f for f in figure_rows}
    stack = []
    state = {"order": 0, "part": first_part}

    def open_section(kind, title, level, page, number=None, part=None):
        while stack and (stack[-1]["level"] >= level
                         or (kind in ("section", "statement") and stack[-1]["kind"] in ("box", "box_heading"))
                         # a numbered section sits under a numbered section or the part, never under an
                         # unnumbered heading (front matter, table of contents, executive-summary headings)
                         or (kind == "section" and stack[-1]["kind"] not in ("section", "part"))):
            stack.pop()
        sec = {"section_id": make_id("sec", len(sections)), "doc_id": DOC_ID,
               "parent_id": stack[-1]["section_id"] if stack else None,
               "part": part or (stack[0]["part"] if stack else title), "kind": kind, "number": number,
               "title": title[:200], "level": level, "depth": len(stack),
               "path": [s["title"][:80] for s in stack] + [title[:80]], "page_start": page, "seq": state["order"]}
        sections.append(sec)
        stack.append(sec)
        return sec

    def switch_part(part, title, page):
        state["part"] = part
        open_section("part", title, 0, page, part=part)

    def base_level():
        return max([s["level"] for s in stack if s["kind"] in ("part", "section")] or [0])

    open_section("part", first_title, 0, pages_all[0], part=first_part)

    for item, _ in doc.iterate_items():
        state["order"] += 1
        order = state["order"]
        page = item.prov[0].page_no if item.prov else None
        if KIND == "syr" and page and page_part[page] != state["part"] and part_start.get(page_part[page]) == page \
                and page_part[page] not in {s["part"] for s in sections if s["kind"] == "part"}:
            switch_part(page_part[page], page_part[page], page)

        if isinstance(item, PictureItem):
            continue
        if isinstance(item, TableItem):
            caption = clean_text(item.caption_text(doc)) or None
            table_id = make_id("tab", len(tables))
            csv_path = tables_dir / f"{table_id}.csv"
            item.export_to_dataframe(doc=doc).to_csv(csv_path, index=False)
            body = [c.text for c in item.data.table_cells if not c.column_header and c.text.strip()]
            numeric = sum(bool(re.fullmatch(r"[\s\d.,±%\-–−\[\]()to]+", c)) for c in body) / max(len(body), 1)
            tm = TAB_CAPTION.match(caption) if caption else None
            tables.append({
                "table_id": table_id, "doc_id": DOC_ID, "section_id": stack[-1]["section_id"], "seq": order,
                "kind": "toc" if item.label == DocItemLabel.DOCUMENT_INDEX else "data",
                "label": clean_text(tm[1]) if tm else None, "number": tm[2] if tm else None,
                "caption": caption, "page_pdf": page, "page_printed": printed_page.get(page),
                "n_rows": item.data.num_rows, "n_cols": item.data.num_cols,
                "numeric_ratio": round(numeric, 2), "markdown": item.export_to_markdown(doc=doc),
                "csv_path": str(csv_path),
            })
            table_cells += [{"table_id": table_id, "row": c.start_row_offset_idx, "col": c.start_col_offset_idx,
                             "row_span": c.row_span, "col_span": c.col_span, "text": clean_text(c.text),
                             "is_col_header": c.column_header, "is_row_header": c.row_header}
                            for c in item.data.table_cells]
            continue

        if not hasattr(item, "text") or not item.text.strip():
            continue
        if item.self_ref in picture_text_refs or parent_kind(item) == "tables" or item.self_ref in caption_refs:
            continue
        text = clean_text(item.text)
        cur = state["part"]

        if isinstance(item, SectionHeaderItem):
            if text in running_headers or re.fullmatch(r"(Section|Chapter) \d+", text):
                continue
            if PANEL.match(text):
                if fig := in_figure(item, header=True):
                    figures_by_id[fig]["inner_text"].append(text)
                continue
            if fig := in_figure(item, header=True):
                figures_by_id[fig]["inner_text"].append(text)
                continue
            if (part := part_from_heading(text)) and part in {page_part.get(page + d) for d in (0, 1, 2)}:
                if part != cur and part not in {s["part"] for s in sections if s["kind"] == "part"}:
                    switch_part(part, text, page)
                continue
            if KIND == "syr" and (m := re.match(r"^(Annex\s+[IVX]+)\b", text)):
                open_section("section", text, 0.5, page, number=m[1], part=cur)
                continue
            if m := BOX.match(text):
                open_section("box", text, base_level() + 0.5, page, number=clean_text(m[1]), part=cur)
            elif m := NUM_PREFIXED.match(text):
                open_section("section", text, m[1].count("."), page, number=m[1], part=cur)
            elif m := NUM_DIGITS.search(text):
                open_section("section", text[m.start(1):], m[1].count("."), page, number=m[1], part=cur)
            elif m := NUM_LETTER.match(text):
                open_section("section", text, 1, page, number=m[1], part=cur)
            else:
                in_box = next((s for s in reversed(stack) if s["kind"] == "box"), None)
                if in_box:
                    open_section("box_heading", text, in_box["level"] + 0.25, page, part=cur)
                else:
                    open_section("heading", text, base_level() + 0.5, page, part=cur)
            continue

        if fig := in_figure(item):
            figures_by_id[fig]["inner_text"].append(text)
            continue
        label = item.label.value
        if cur == "SPM" and (m := STATEMENT.match(text)):
            open_section("statement", text.split(". ")[0][:200], m[1].count(".") + 1, page, number=m[1], part=cur)
            label = "statement"
        bb = bbox_bl(item)
        elements.append({
            "element_id": make_id("el", len(elements)), "doc_id": DOC_ID,
            "section_id": stack[-1]["section_id"], "seq": order, "label": label, "text": text,
            "page_pdf": page, "page_printed": printed_page.get(page),
            "bbox_l": bb.l, "bbox_t": bb.t, "bbox_r": bb.r, "bbox_b": bb.b,
            "n_chars": len(text), "confidence_terms": confidence_terms(text),
        })

    for f in figure_rows:
        before = [e for e in elements if e["page_pdf"] <= f["pages"][0]]
        f["section_id"] = before[-1]["section_id"] if before else sections[0]["section_id"]

    # --- edges --------------------------------------------------------------------------------------
    def parse_braces(text):
        refs = []
        for body in re.findall(r"\{([^{}]{1,800})\}", text):
            for group in body.split(";"):
                prefix = (None, None)
                for raw in group.split(","):
                    raw = clean_text(raw)
                    if not raw:
                        continue
                    if m := re.match(rf"^({REPORTS})(?:\s+({REF_PART}))?\b\s*(.*)$", raw):
                        prefix, target = (m[1], m[2]), m[3]
                    elif m := re.match(r"^(SPM|TS)\s+(.*)$", raw):
                        prefix, target = (None, m[1]), m[2]
                    else:
                        target = raw
                    refs.append((prefix[0], prefix[1], target))
        return refs

    def classify(target):
        if m := re.match(r"^(Figure|Table)\s+(\S+)", target):
            return m[1].lower(), m[2]
        if re.match(r"^(?:Cross-(?:Section|Chapter)\s+)?(?:Box|CSB|CCB)\b", target) and (m := BOX_ID.search(target.replace("CSB", "Box").replace("CCB", "Box"))):
            return "box", m[1]
        if m := re.match(r"^(?:Sections?\s+)?((?:TS|Atlas)\.\d+(?:\.\d+)*|[A-F](?:\.\d+)*|\d+(?:\.\d+)*)$", target):
            return "section", m[1]
        return "other", target

    fig_by_number = {f["number"]: f["figure_id"] for f in figure_rows if f["number"]}
    tab_by_number = {t["number"]: t["table_id"] for t in tables if t["number"]}
    sec_by_number = {}
    for s in sections:
        if s["number"] and s["kind"] in ("section", "statement"):
            sec_by_number.setdefault((s["part"] == "SPM", s["number"].rstrip(".")), s["section_id"])
    box_by_number = {m[1]: s["section_id"] for s in sections
                     if s["kind"] == "box" and s["number"] and (m := BOX_ID.search(s["number"]))}

    edges = []

    def add_edges(src_id, src_type, text):
        refs = parse_braces(text)
        free = re.sub(r"\{[^{}]*\}", " ", text)
        refs += [(m[1], None, f"{m[2]} {m[3]}")
                 for m in re.finditer(rf"(?:\b({REPORTS})\s+)?\b(Figure|Table)\s+([A-Za-z]{{0,5}}\.?\d+(?:\.\d+)?)", free)]
        refs += [(None, None, m[1]) for m in re.finditer(r"\bSections?\s+((?:TS\.)?\d+\.\d+(?:\.\d+)*)", free)]
        refs += [(None, None, clean_text(m[1])) for m in re.finditer(r"\b((?:Cross-Chapter\s+)?Box\s+[A-Z]*\.?\d+(?:\.\d+)?)", free)]
        for report, part, target in refs:
            kind, num = classify(target)
            num = num.rstrip(".")
            external = report not in (None, REPORT)
            dst_id = None
            if not external:
                dst_id = {"figure": fig_by_number.get(num), "table": tab_by_number.get(num),
                          "box": box_by_number.get(num)}.get(kind)
                if kind == "section":
                    dst_id = sec_by_number.get((part == "SPM" or num[0].isalpha() and not num.startswith(("TS", "Atlas")), num))
            edges.append({"src_id": src_id, "src_type": src_type,
                          "edge_type": "cross_ref_external" if external else
                                       {"figure": "cites_figure", "table": "cites_table"}.get(kind, "cross_ref"),
                          "dst_type": "section" if kind in ("section", "box") else kind,
                          "dst_id": dst_id, "dst_report": report or REPORT,
                          "dst_kind": kind, "dst_part": part, "dst_number": num if kind != "other" else None,
                          "dst_ref": " ".join(x for x in (report, part, target) if x)})

    for e in elements:
        add_edges(e["element_id"], "element", e["text"])
    for f in figure_rows:
        add_edges(f["figure_id"], "figure", f["caption"] or "")
    for t in tables:
        add_edges(t["table_id"], "table", t["caption"] or "")

    edges_df = pd.DataFrame(edges, columns=["src_id", "src_type", "edge_type", "dst_type", "dst_id", "dst_report",
                                            "dst_kind", "dst_part", "dst_number", "dst_ref"])
    edges_df = edges_df.drop_duplicates(["src_id", "edge_type", "dst_ref"])
    edges_df = edges_df[~((edges_df.src_type == "figure") & (edges_df.dst_id == edges_df.src_id))].reset_index(drop=True)

    out = {
        "documents": pd.DataFrame([{
            "doc_id": DOC_ID, "report": REPORT, "kind": KIND, "title": first_title if KIND != "syr" else unit["title"],
            "source_path": str(unit["pdf"]), "page_start": pages_all[0], "page_end": pages_all[-1],
            "n_pages": len(pages_all), "raw_json": str(raw_json),
            "processed_at": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
        }]),
        "sections": pd.DataFrame(sections),
        "elements": pd.DataFrame(elements),
        "figure_rows": figure_rows,
        "tables": pd.DataFrame(tables, columns=["table_id", "doc_id", "section_id", "seq", "kind", "label", "number",
                                                "caption", "page_pdf", "page_printed", "n_rows", "n_cols",
                                                "numeric_ratio", "markdown", "csv_path"]),
        "table_cells": pd.DataFrame(table_cells, columns=["table_id", "row", "col", "row_span", "col_span", "text",
                                                          "is_col_header", "is_row_header"]),
        "edges": edges_df,
        "report": REPORT, "doc_id": DOC_ID,
    }
    if verbose:
        print(f"{DOC_ID}: {len(sections)} sections | {len(elements)} elements | {len(figure_rows)} figures "
              f"({sum(f['label'] is not None for f in figure_rows)} captioned) | {len(tables)} tables | "
              f"{len(edges_df)} edges ({edges_df.dst_id.notna().sum()} resolved locally)")
    return out


# --- chunks -------------------------------------------------------------------------------------------
SKIP_PARTS = {"Front matter", "Index"}
SKIP_SECTIONS = re.compile(r"^(Contents$|Table of Contents$|References$|Acknowledgements?$"
                           r"|(Coordinating Lead|Lead|Contributing|Drafting|Chapter|Review) (Authors|Editors|Scientists):?$"
                           r"|.*should be cited as:?$)", re.I)
NOISE = re.compile(r"[\d\s]+|(\d+\s+)?(Section|Chapter) \d+(\s+\w+)?(\s+\d+)?")


SYR_ONLY_SKIP = re.compile(r"^Annex\s+(III|IV|V)\b")       # SYR contributor/reviewer/publication lists


def build_chunks(out, max_chars=2000):
    """Text chunks never cross a section boundary; one chunk per figure and per data table."""
    REPORT, DOC_ID = out["report"], out["doc_id"]
    sections_df, elements_df, edges_df = out["sections"], out["elements"], out["edges"]
    sec = sections_df.set_index("section_id")

    def context_of(section_id):
        path = sec.at[section_id, "path"] if section_id in sec.index else []
        return " > ".join([f"IPCC AR6 {REPORT}", *path])

    def skipped(section_id):
        if section_id not in sec.index:
            return False
        path = sec.at[section_id, "path"]
        return (sec.at[section_id, "part"] in SKIP_PARTS or any(SKIP_SECTIONS.match(t) for t in path)
                or (REPORT == "SYR" and any(SYR_ONLY_SKIP.match(t) for t in path)))

    def split_long(text):
        if len(text) <= max_chars:
            return [text]
        pieces, cur = [], ""
        for sent in re.split(r"(?<=[.!?])\s+(?=[A-Z{(])", text):
            if cur and len(cur) + len(sent) > max_chars:
                pieces.append(cur)
                cur = ""
            cur = f"{cur} {sent}".strip()
        return pieces + [cur]

    edges_by_src = {k: g for k, g in edges_df.groupby("src_id")} if len(edges_df) else {}

    def linked(ids, edge_type, col):
        found = set()
        for i in ids:
            if i in edges_by_src:
                g = edges_by_src[i]
                found |= set(g.loc[g.edge_type == edge_type, col].dropna())
        return sorted(found)

    chunks = []

    def add_chunk(kind, section_id, text, **meta):
        context = context_of(section_id) if section_id else f"IPCC AR6 {REPORT}"
        chunks.append({
            "chunk_id": f"{DOC_ID}__chk_{len(chunks):05d}", "doc_id": DOC_ID, "report": REPORT, "kind": kind,
            "section_id": section_id, "figure_id": None, "table_id": None, "element_ids": [],
            "seq": None, "page_start": None, "page_end": None, "page_printed": None,
            "confidence_terms": [], "figure_ids": [], "table_ids": [], "cross_refs": [],
            **meta, "context": context, "text": text, "embed_text": f"{context}\n\n{text}", "n_chars": len(text),
        })

    if len(elements_df):
        for section_id, group in elements_df.sort_values("seq").groupby("section_id", sort=False):
            if skipped(section_id):
                continue
            pieces = [(r, piece) for r in group.itertuples() if not NOISE.fullmatch(r.text)
                      for piece in split_long(r.text)]
            batches, buf, size = [], [], 0
            for r, piece in pieces:
                if buf and size + len(piece) > max_chars:
                    batches.append(buf)
                    buf, size = [], 0
                buf.append((r, piece))
                size += len(piece) + 1
            if buf:
                batches.append(buf)
            for buf in batches:
                rows = [r for r, _ in buf]
                ids = list(dict.fromkeys(r.element_id for r in rows))
                add_chunk("text", section_id, "\n".join(p for _, p in buf),
                          element_ids=ids, seq=rows[0].seq,
                          page_start=rows[0].page_pdf, page_end=rows[-1].page_pdf, page_printed=rows[0].page_printed,
                          confidence_terms=sorted({t for r in rows for t in r.confidence_terms}),
                          figure_ids=linked(ids, "cites_figure", "dst_id"),
                          table_ids=linked(ids, "cites_table", "dst_id"),
                          cross_refs=linked(ids, "cross_ref", "dst_ref") + linked(ids, "cross_ref_external", "dst_ref"))

    for f in out["figure_rows"]:
        if f.get("section_id") and skipped(f["section_id"]):
            continue
        text_or = lambda v, d: v if isinstance(v, str) and v else d      # NaN/None from Parquet -> default
        caption, label = text_or(f.get("caption"), ""), text_or(f.get("label"), None)
        listed = lambda v: list(v) if v is not None and not isinstance(v, float) else []
        f = {**f, "key_findings": listed(f.get("key_findings")), "scenarios": listed(f.get("scenarios")),
             "regions": listed(f.get("regions")), "inner_text": listed(f.get("inner_text"))}
        body = [caption if label and caption.startswith(label) else f"{label or 'Figure'}: {caption}".strip()]
        if isinstance(f.get("description"), str) and f["description"]:   # NaN when read back from Parquet
            body += [f["description"], "Key findings:", *[f"- {k}" for k in f["key_findings"]]]
            if len(f["scenarios"]):
                body.append("Scenarios: " + ", ".join(f["scenarios"]))
            if len(f["regions"]):
                body.append("Regions: " + ", ".join(f["regions"]))
        else:
            body.append(" | ".join(f["inner_text"])[:max_chars])
        add_chunk("figure", f["section_id"], "\n".join(body), figure_id=f["figure_id"],
                  page_start=f["pages"][0], page_end=f["pages"][-1], page_printed=f.get("page_printed"),
                  cross_refs=linked([f["figure_id"]], "cross_ref", "dst_ref") + linked([f["figure_id"]], "cross_ref_external", "dst_ref"))

    for t in out["tables"].to_dict("records"):
        if t["kind"] != "data" or skipped(t["section_id"]):
            continue
        add_chunk("table", t["section_id"], f"{t['caption'] or 'Table'}\n\n{t['markdown'][:3 * max_chars]}",
                  table_id=t["table_id"], seq=t["seq"], page_start=t["page_pdf"], page_end=t["page_pdf"],
                  page_printed=t["page_printed"])
    return pd.DataFrame(chunks)


def load_parquet(doc_id, parquet_dir: Path):
    """Inverse of write_parquet: the dict that build_chunks() expects."""
    read = lambda name: pd.read_parquet(parquet_dir / f"{doc_id}__{name}.parquet")
    out = {name: read(name) for name in ("documents", "sections", "elements", "tables", "table_cells", "edges")}
    out["figure_rows"] = read("figures").to_dict("records")
    out["report"], out["doc_id"] = out["documents"].report.iloc[0], doc_id
    return out


def write_parquet(out, parquet_dir: Path):
    parquet_dir.mkdir(parents=True, exist_ok=True)
    tables = {k: out[k] for k in ("documents", "sections", "elements", "tables", "table_cells", "edges", "chunks")}
    tables["figures"] = pd.DataFrame(out["figure_rows"])
    for name, df in tables.items():
        df.to_parquet(parquet_dir / f"{out['doc_id']}__{name}.parquet", index=False)
