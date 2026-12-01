"""Text normalization and tokenization shared by retrieval evaluation and ingestion.

- `search_text`: the chunk text that gets indexed (BM25) and embedded (dense). It stays readable
  English: only reference noise is removed and IPCC notation is made consistent.
- `tokenize`: BM25 tokens. Keeps IPCC terms whole (ssp1-2.6, co2-eq, 1.5°c), uses a stopword list
  that keeps negations and calibrated-language words, and stems if a stemmer is given.
"""
import re
import unicodedata

# {WGI SPM A.1, 2.3; WGII 4.2} -> removed: already stored as edges / cross_refs metadata.
BRACE_REF = re.compile(r"\{[^{}]{0,800}\}")
# "1.5 °C" -> "1.5°C", "2 ºC" -> "2°C"
DEGREES = re.compile(r"([\d\]])\s*[°º]\s*C\b")          # also "[0.95 to 1.20] °C"
# "CO 2" / "CH 4" (subscripts split by the PDF) -> "CO2" / "CH4"
SPLIT_FORMULA = re.compile(r"\b(CO|CH|N|SF|NF)\s+(\d)\b")


def search_text(text: str) -> str:
    t = unicodedata.normalize("NFKC", text)          # CO₂ -> CO2, ligatures
    t = BRACE_REF.sub(" ", t)
    t = DEGREES.sub(r"\1°C", t)
    t = SPLIT_FORMULA.sub(r"\1\2", t)
    return re.sub(r"\s+", " ", t).strip()


# Standard English stopwords, minus the words that carry meaning in IPCC text:
# negations (not, no, nor), calibrated language (very, high, low, more, most, less),
# and direction words (above, below, over, under, up, down).
STOPWORDS = frozenset("""
a about after again all also am an and any are as at be because been before being between both but by
can could did do does doing during each else for from further had has have having he her here hers him
his how i if in into is it its itself just me my myself of off on once only or other our ours out own
same she should so some such than that the their theirs them themselves then there these they this
those through to too until was we were what when where which while who whom why will with would you
your yours
""".split())

# lowercase tokens: words, numbers, and compounds joined by '-' or '.' (ssp1-2.6, rcp8.5, co2-eq),
# optionally followed by °c or %.
TOKEN = re.compile(r"[a-z0-9]+(?:[.\-][a-z0-9]+)*(?:°c|%)?")


def tokenize(text: str, stopwords=STOPWORDS, stemmer=None) -> list[str]:
    tokens = []
    for tok in TOKEN.findall(text.lower()):
        # plain hyphenated words are split ("climate-resilient"), technical codes are kept whole
        parts = tok.split("-") if "-" in tok and not any(c.isdigit() for c in tok) else [tok]
        tokens += [p for p in parts if p and p not in stopwords and not (len(p) == 1 and p.isalpha())]
    if stemmer is not None:
        tokens = stemmer.stemWords(tokens)
    return tokens
