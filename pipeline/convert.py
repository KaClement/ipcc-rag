"""Convert every report unit (SPM, TS, chapters, annexes) to a raw Docling JSON.

    python pipeline/convert.py                 # all units not converted yet
    python pipeline/convert.py AR6_WGI_SPM     # only these doc_ids

Output: output/raw/{doc_id}.json (+ {doc_id}_artifacts/ images), output/units.csv, output/raw/convert.log
Same Docling settings as notebooks/preprocessing.ipynb. Page numbers stay those of the full-report PDF.
"""
import os
import sys
import time
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from ipcc_pipeline.units import discover_units  # noqa: E402

from docling.datamodel.base_models import InputFormat  # noqa: E402
from docling.datamodel.pipeline_options import (  # noqa: E402
    AcceleratorDevice, AcceleratorOptions, PdfPipelineOptions, TableFormerMode,
)
from docling.document_converter import DocumentConverter, PdfFormatOption  # noqa: E402
from docling_core.types.doc import ImageRefMode  # noqa: E402

RAW_DIR = ROOT / "output" / "raw"
RAW_DIR.mkdir(parents=True, exist_ok=True)
LOG = RAW_DIR / "convert.log"


def make_converter():
    opts = PdfPipelineOptions()
    opts.do_ocr = False
    opts.do_table_structure = True
    opts.table_structure_options.mode = TableFormerMode.ACCURATE
    opts.table_structure_options.do_cell_matching = True
    opts.generate_picture_images = True
    opts.images_scale = 2.0
    opts.accelerator_options = AcceleratorOptions(num_threads=int(os.environ.get("IPCC_THREADS", 10)), device=AcceleratorDevice.CPU)
    return DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)})


def log(msg):
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    print(line, flush=True)
    with LOG.open("a") as f:
        f.write(line + "\n")


def main(only):
    units = discover_units(ROOT / "data")
    pd.DataFrame([u.as_dict() for u in units]).to_csv(ROOT / "output" / "units.csv", index=False)
    todo = [u for u in units if (u.doc_id in only if only else not (RAW_DIR / f"{u.doc_id}.json").exists())]
    log(f"{len(todo)} units to convert, {sum(u.pages for u in todo)} pages")
    converter = make_converter()
    for u in todo:
        t0 = time.time()
        try:
            result = converter.convert(u.pdf, page_range=(u.start + 1, u.end + 1))   # Docling is 1-based
            out = RAW_DIR / f"{u.doc_id}.json"
            result.document.save_as_json(out, image_mode=ImageRefMode.REFERENCED)
            dt = time.time() - t0
            log(f"OK   {u.doc_id:<20} {u.pages:>4} pages in {dt:6.0f}s ({dt / u.pages:.1f} s/page) {result.status}")
        except Exception as e:                       # keep going; failed units can be re-run by name
            log(f"FAIL {u.doc_id:<20} {type(e).__name__}: {e}")


if __name__ == "__main__":
    main(set(sys.argv[1:]))
