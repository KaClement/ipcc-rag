"""Guards: personal data scrubbing, citation verification."""
import json

from ipcc_rag.guard import parse_citations, scrub_pii, verify_answer


def test_scrub_pii_catches_identifiers():
    for text, kind in [("mail me at jane.doe@example.org", "EMAIL"), ("call +33 6 12 34 56 78", "PHONE"),
                       ("tel 06 12 34 56 78", "PHONE"), ("IBAN FR76 3000 6000 0112 3456 7890 189", "IBAN"),
                       ("card 4111 1111 1111 1111", "CARD")]:
        clean, kinds = scrub_pii(text)
        assert kinds == [kind] and f"[{kind}]" in clean


def test_scrub_pii_leaves_climate_numbers_alone():
    for text in ["Sea level rise by 2100 under SSP1-2.6 and SSP5-8.5",
                 "1.09 [0.95 to 1.20] °C in 2011-2020 relative to 1850-1900",
                 "Section 2.3.1.4, Table 9.10, p. 1303", "59 ± 6.6 GtCO2-eq, 2081 2100 2150 2300"]:
        assert scrub_pii(text) == (text, [])


def test_parse_citations_splits_groups():
    assert parse_citations("[SYR, 2.1.1, p. 42; WGI, TS.1, p. 59] [WGII, Ch. 3, pp. 400-402] [WGIII, SPM]") == [
        ("SYR", "42"), ("WGI", "59"), ("WGII", "400-402"), ("WGIII", None)]


CTX = [json.dumps([{"report": "WGI", "page": "4", "text": "..."}]),
       json.dumps({"report": "SYR", "elements": [{"page_printed": "42"}]}), "Error: not json"]


def test_verify_answer():
    assert verify_answer("1.1°C [WGI, SPM A.1, p. 4] and [SYR, 2.1, p. 42].", CTX).ok
    v = verify_answer("1.1°C [WGI, SPM A.1, p. 4] [WGII, 3.1, p. 9] [WGIII, 2, p. 7].", CTX)
    assert not v.ok and v.supported == 1 and v.citations == 3
    assert verify_answer("It is 5°C, trust me.", CTX).reason == "no citations"
    assert not verify_answer("x [WGI, p. 4] " * 400, CTX).ok                       # too long
