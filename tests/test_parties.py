import pytest

from pt_parliament_mcp.parties import normalise_legislature, normalise_party


@pytest.mark.parametrize(
    "raw, code",
    [
        ("PS", "PS"),
        ("ps", "PS"),
        ("Livre", "L"),
        ("Chega", "CH"),
        ("Bloco de Esquerda", "BE"),
        ("CDS", "CDS-PP"),
        ("cds-pp", "CDS-PP"),
        ("PPD/PSD", "PSD"),
        ("Iniciativa Liberal", "IL"),
        ("Partido Comunista Português", "PCP"),
        ("Governo", "Governo"),
    ],
)
def test_normalise_party(raw, code):
    assert normalise_party(raw) == code


def test_normalise_party_non_inscribed_partial_match():
    known = {"PS", "Joacine Katar Moreira (Ninsc)"}
    assert normalise_party("Joacine", known) == "Joacine Katar Moreira (Ninsc)"
    assert normalise_party("Partido Inexistente", known) is None


@pytest.mark.parametrize(
    "raw, leg", [("XVII", "XVII"), ("xiv", "XIV"), (15, "XV"), ("16", "XVI"), ("XVII Legislatura", "XVII")]
)
def test_normalise_legislature(raw, leg):
    assert normalise_legislature(raw) == leg


def test_normalise_legislature_invalid():
    with pytest.raises(ValueError):
        normalise_legislature("abc")
