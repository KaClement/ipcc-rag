"""Figure annotation with Claude (vision): synchronous for a few figures, Batches API for thousands.

Results are cached in output/annotations/{doc_id}.json, keyed by sha1(model + image bytes + caption):
re-running never pays twice, and the notebook and the pipeline share the cache.
"""
import base64
import hashlib
import io
import json
import time
from pathlib import Path

import anthropic

MODEL = "claude-haiku-5-5"
PRICE_IN, PRICE_OUT = 0.10 / 1e6, 0.50 / 1e6          # standard; the Batches API costs half
MAX_IMAGE_BYTES = 3_500_000

SYSTEM = (
    "You annotate figures from IPCC assessment reports for a retrieval system. "
    "Describe only what the figure and its caption show; do not add outside knowledge. "
    "Report numbers, units, scenarios, regions and confidence levels exactly as shown. Be concise."
)
FIELDS = ["figure_type", "description", "key_findings", "variables", "regions", "scenarios", "time_period"]
SCHEMA = {
    "type": "object",
    "properties": {
        "figure_type": {"type": "string", "description": "e.g. line chart, bar chart, map, burning-embers diagram, flow diagram, infographic"},
        "description": {"type": "string", "description": "What the figure shows: panels, variables, axes and units, legend"},
        "key_findings": {"type": "array", "items": {"type": "string"},
                         "description": "Main messages read from the figure, with numbers, scenarios and confidence levels where shown"},
        "variables": {"type": "array", "items": {"type": "string"}},
        "regions": {"type": "array", "items": {"type": "string"}},
        "scenarios": {"type": "array", "items": {"type": "string"},
                      "description": "SSPs, warming levels or pathways shown, e.g. SSP1-2.6, 1.5°C, C1"},
        "time_period": {"type": "string"},
    },
    "required": FIELDS,
    "additionalProperties": False,
}


def _s(v):
    """Text field or None (missing values come back from Parquet as NaN)."""
    return v if isinstance(v, str) and v else None


def _image_block(path):
    data = Path(path).read_bytes()
    media = "image/png"
    if len(data) > MAX_IMAGE_BYTES:                       # large full-page figures: downscale + JPEG
        from PIL import Image
        img = Image.open(io.BytesIO(data)).convert("RGB")
        img.thumbnail((2000, 2000))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=85)
        data, media = buf.getvalue(), "image/jpeg"
    return {"type": "image", "source": {"type": "base64", "media_type": media, "data": base64.standard_b64encode(data).decode()}}


def cache_key(fig, model=MODEL):
    images = b"".join(Path(p).read_bytes() for p in fig["image_paths"])
    return hashlib.sha1(model.encode() + images + (_s(fig.get("caption")) or "").encode()).hexdigest()


def request_params(fig, context, model=MODEL):
    content = [_image_block(p) for p in fig["image_paths"]]
    content.append({"type": "text", "text": context + "\n\nAnnotate this figure."})
    return {"model": model, "max_tokens": 16000, "system": SYSTEM,
            "messages": [{"role": "user", "content": content}],
            "output_config": {"format": {"type": "json_schema", "schema": SCHEMA}}}


def figure_context(report, section_path, fig, citing):
    return "\n".join([
        f"Report: IPCC AR6 {report}",
        f"Section: {' > '.join(section_path) if section_path is not None and len(section_path) else 'unknown'}",
        f"Figure label: {_s(fig.get('label')) or 'unlabelled'}",
        f"Caption: {_s(fig.get('caption')) or 'none'}",
        "Text found inside the figure (partial): " + " | ".join(list(fig.get("inner_text") if fig.get("inner_text") is not None else []))[:3000],
        ("Paragraphs citing this figure:\n- " + "\n- ".join(citing)) if citing else "",
    ])


class Cache:
    def __init__(self, annot_dir: Path):
        self.dir = annot_dir
        annot_dir.mkdir(parents=True, exist_ok=True)
        self.docs = {}

    def _load(self, doc_id):
        if doc_id not in self.docs:
            p = self.dir / f"{doc_id}.json"
            self.docs[doc_id] = json.loads(p.read_text()) if p.exists() else {}
        return self.docs[doc_id]

    def get(self, doc_id, key):
        return self._load(doc_id).get(key)

    def put(self, doc_id, key, value):
        d = self._load(doc_id)
        d[key] = value
        (self.dir / f"{doc_id}.json").write_text(json.dumps(d, indent=1, ensure_ascii=False))


def _parse(message):
    if message.stop_reason == "refusal":
        return None
    text = next((b.text for b in message.content if b.type == "text"), None)
    try:
        out = json.loads(text) if text else None
    except json.JSONDecodeError:
        return None
    return {k: out.get(k) for k in FIELDS} if out else None


def annotate_batch(jobs, cache: Cache, model=MODEL, batch_size=200, poll=30, log=print):
    """jobs: list of (doc_id, key, params). Submits the uncached ones to the Batches API and waits."""
    client = anthropic.Anthropic()
    todo = [(d, k, p) for d, k, p in jobs if cache.get(d, k) is None]
    usage = [0, 0]
    log(f"{len(jobs)} figures, {len(todo)} to annotate with {model} (Batches API)")
    for start in range(0, len(todo), batch_size):
        part = todo[start:start + batch_size]
        ids = {f"f{start + i:06d}": (d, k) for i, (d, k, _) in enumerate(part)}
        batch = client.messages.batches.create(
            requests=[{"custom_id": cid, "params": p} for cid, (_, _, p) in zip(ids, part)])
        log(f"  batch {batch.id}: {len(part)} requests submitted")
        while client.messages.batches.retrieve(batch.id).processing_status != "ended":
            time.sleep(poll)
        ok = 0
        for r in client.messages.batches.results(batch.id):
            d, k = ids[r.custom_id]
            if r.result.type == "succeeded":
                msg = r.result.message
                usage[0] += msg.usage.input_tokens
                usage[1] += msg.usage.output_tokens
                if (res := _parse(msg)) is not None:
                    cache.put(d, k, res)
                    ok += 1
        log(f"  batch {batch.id}: {ok}/{len(part)} annotated | cost so far ≈ ${(usage[0] * PRICE_IN + usage[1] * PRICE_OUT) / 2:.2f}")
    return usage
