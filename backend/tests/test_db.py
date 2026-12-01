from ipcc_rag.db import REF, vec_literal


def test_ref_regex():
    assert REF.match("WGI SPM A.1").groups() == ("WGI", "SPM", None, "A.1")
    assert REF.match("WGIII Figure SPM.5").groups() == ("WGIII", None, "Figure", "SPM.5")
    assert REF.match("3.3.1").groups()[3] == "3.3.1"


def test_vec_literal():
    assert vec_literal([0.5, 1]) == "[0.500000,1.000000]"
