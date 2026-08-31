"""Specification for er/normalize.py.

Every case here is drawn from real strings in the raw layer. When these pass,
normalization is done.

The xfail marker keeps CI green while the module is a stub. Note `raises=`:
once you start implementing, an *assertion* failure is reported as a genuine
failure rather than an expected one, so you get real feedback immediately.
Delete the marker when the file passes.
"""

import pytest

from pv_pipeline.er.normalize import normalize_concept_name, normalize_mention

pytestmark = pytest.mark.xfail(
    reason="Phase 2: implement er/normalize.py, then delete this marker",
    raises=NotImplementedError,
    strict=False,
)


# ---------------------------------------------------------------------------
# Basic hygiene
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("raw", [None, "", "   ", "\t\n"])
def test_empty_input_is_empty_output(raw):
    result = normalize_mention(raw)
    assert result.text == ""
    assert result.tokens == ()
    assert result.is_empty


def test_lowercases():
    assert normalize_mention("LIPITOR").text == "lipitor"


def test_collapses_whitespace():
    assert normalize_mention("  ATORVASTATIN     CALCIUM  ").text == "atorvastatin"


def test_strips_trailing_punctuation():
    # "ATORVASTATIN CALCIUM." appears verbatim in the data.
    assert normalize_mention("ATORVASTATIN CALCIUM.").text == "atorvastatin"
    assert normalize_mention("WELLBUTRIN?").text == "wellbutrin"


def test_tokens_match_text():
    result = normalize_mention("AMOXICILLIN CLAVULANATE")
    assert result.tokens == tuple(result.text.split())


# ---------------------------------------------------------------------------
# Junk codes
# ---------------------------------------------------------------------------
def test_removes_embedded_product_code():
    # PROMETRIUM                         /00110701/
    assert normalize_mention("PROMETRIUM      /00110701/").text == "prometrium"


def test_removes_code_mid_string():
    assert normalize_mention("MAALOX /07357001/ TABLETS").text == "maalox"


# ---------------------------------------------------------------------------
# Parentheticals: extracted, not discarded
# ---------------------------------------------------------------------------
def test_parenthetical_is_extracted_and_removed_from_text():
    result = normalize_mention("LIPITOR (ATORVASTATIN)")
    assert result.text == "lipitor"
    assert result.parentheticals == ("atorvastatin",)


def test_parenthetical_is_normalized_the_same_way():
    result = normalize_mention("LIPITOR (ATORVASTATIN CALCIUM)")
    assert result.text == "lipitor"
    assert result.parentheticals == ("atorvastatin",)


def test_redundant_parenthetical_restatement():
    result = normalize_mention("ATORVASTATIN (ATORVASTATIN)")
    assert result.text == "atorvastatin"
    assert result.parentheticals == ("atorvastatin",)


def test_multiple_parentheticals_keep_order():
    result = normalize_mention("SERETIDE (FLUTICASONE) (SALMETEROL)")
    assert result.parentheticals == ("fluticasone", "salmeterol")


def test_empty_parenthetical_is_dropped():
    # "ATORVASTATIN CALCIUM (UNKNOWN)" - the parenthetical carries nothing.
    result = normalize_mention("ATORVASTATIN CALCIUM (UNKNOWN)")
    assert result.text == "atorvastatin"
    assert result.parentheticals == ()


def test_unbalanced_parentheses_do_not_crash():
    # Verbatim from the data, missing a closing paren.
    raw = "SPASFON (SPASFON (100765801)(SOLUTION FOR INJECTION) (PHLOROGLUCINOL"
    result = normalize_mention(raw)
    assert isinstance(result.text, str)


# ---------------------------------------------------------------------------
# Salt forms
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("ATORVASTATIN CALCIUM", "atorvastatin"),
        ("AMITRIPTYLINE HYDROCHLORIDE", "amitriptyline"),
        ("LOSARTAN POTASSIUM", "losartan"),
        ("METOPROLOL TARTRATE", "metoprolol"),
        ("TREPROSTINIL SODIUM", "treprostinil"),
        ("SALMETEROL XINAFOATE", "salmeterol"),
    ],
)
def test_strips_salt_forms(raw, expected):
    assert normalize_mention(raw).text == expected


def test_records_what_was_dropped():
    result = normalize_mention("ATORVASTATIN CALCIUM")
    assert "calcium" in result.dropped


def test_salt_stripping_never_empties_a_mention():
    """CALCIUM appears 95 times and POTASSIUM 67 times as mentions in their own
    right. People really do report taking calcium. Stripping unconditionally
    would erase them."""
    assert normalize_mention("CALCIUM").text == "calcium"
    assert normalize_mention("POTASSIUM").text == "potassium"
    assert normalize_mention("MAGNESIUM").text == "magnesium"


def test_guard_applies_when_every_token_is_a_salt():
    # Both tokens are salt words; dropping both would leave nothing.
    assert normalize_mention("CALCIUM CARBONATE").text == "calcium carbonate"


def test_nothing_recorded_as_dropped_when_guard_fires():
    assert normalize_mention("CALCIUM").dropped == ()


# ---------------------------------------------------------------------------
# Dosage forms
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("ATORVASTATIN CALCIUM TABLETS", "atorvastatin"),
        ("METFORMIN EXTENDED RELEASE", "metformin"),
        ("BUPROPION HYDROCHLORIDE TABLET CONTROLLED RELEASE", "bupropion"),
        ("INSULIN GLARGINE INJECTION", "insulin glargine"),
    ],
)
def test_strips_dosage_forms(raw, expected):
    assert normalize_mention(raw).text == expected


# ---------------------------------------------------------------------------
# Null tokens - always removed, no guard
# ---------------------------------------------------------------------------
def test_null_tokens_are_always_removed():
    assert normalize_mention("UNKNOWN").text == ""
    assert normalize_mention("ATORVASTATIN NOS").text == "atorvastatin"


# ---------------------------------------------------------------------------
# Combination products
# ---------------------------------------------------------------------------
def test_splits_on_slash():
    result = normalize_mention("SALMETEROL/FLUTICASONE")
    assert result.tokens == ("salmeterol", "fluticasone")


def test_splits_on_backslash():
    # AMOXICILLIN\ CLAVULANATE POTASSIUM TABLETS - verbatim from the data.
    result = normalize_mention("AMOXICILLIN\\ CLAVULANATE POTASSIUM TABLETS")
    assert result.text == "amoxicillin clavulanate"


# ---------------------------------------------------------------------------
# The payoff: surface forms collapsing onto each other
# ---------------------------------------------------------------------------
def test_atorvastatin_variants_converge():
    """Six of the sixteen real surface forms should land on one string."""
    variants = [
        "ATORVASTATIN",
        "ATORVASTATIN CALCIUM",
        "ATORVASTATIN CALCIUM.",
        "ATORVASTATIN CALCIUM TABLETS",
        "ATORVASTATIN (ATORVASTATIN)",
        "  atorvastatin   calcium  ",
    ]
    assert {normalize_mention(v).text for v in variants} == {"atorvastatin"}


def test_foreign_brand_keeps_its_generic_in_the_parenthetical():
    """TAHOR is a French brand for atorvastatin. No string metric will ever
    connect the two - the only link is the parenthetical, so it must survive."""
    result = normalize_mention("TAHOR (ATORVASTATIN CALCIUM)")
    assert result.text == "tahor"
    assert "atorvastatin" in result.parentheticals


# ---------------------------------------------------------------------------
# Concept side
# ---------------------------------------------------------------------------
def test_concept_names_normalize_consistently():
    """Both sides of a comparison must be normalized identically, or the scores
    are meaningless. This is the most common bug in this kind of code."""
    assert normalize_concept_name("Atorvastatin") == "atorvastatin"
    assert normalize_concept_name("Lipitor") == "lipitor"


def test_concept_normalizer_handles_empty():
    assert normalize_concept_name(None) == ""
    assert normalize_concept_name("") == ""
