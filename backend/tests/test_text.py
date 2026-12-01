from ipcc_rag.text import search_text, tokenize


def test_search_text_strips_refs_and_normalises_units():
    s = search_text("Warming of 1.1 °C since 1850 {WGI SPM A.1.2} and CO 2 rose")
    assert s == "Warming of 1.1°C since 1850 and CO2 rose"


def test_tokenize_keeps_scenario_codes_and_hedges():
    toks = tokenize("Under SSP1-2.6 warming is very likely below 2°C")
    assert "ssp1-2.6" in toks
    assert "very" in toks and "likely" in toks
    assert "is" not in toks
