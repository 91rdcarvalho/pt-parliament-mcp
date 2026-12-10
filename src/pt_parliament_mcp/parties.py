"""Party and legislature name normalisation."""

from __future__ import annotations

import re
import unicodedata

PARTY_NAMES: dict[str, str] = {
    "PS": "Partido Socialista",
    "PSD": "Partido Social Democrata",
    "CH": "Chega",
    "IL": "Iniciativa Liberal",
    "BE": "Bloco de Esquerda",
    "PCP": "Partido Comunista Português",
    "L": "Livre",
    "PAN": "Pessoas–Animais–Natureza",
    "CDS-PP": "CDS – Partido Popular",
    "PEV": 'Partido Ecologista "Os Verdes"',
    "JPP": "Juntos pelo Povo",
}

GOVERNMENT = "Governo"

_ALIASES: dict[str, str] = {
    "partido socialista": "PS",
    "socialistas": "PS",
    "ppd/psd": "PSD",
    "ppd-psd": "PSD",
    "ppd": "PSD",
    "social democratas": "PSD",
    "partido social democrata": "PSD",
    "chega": "CH",
    "iniciativa liberal": "IL",
    "liberais": "IL",
    "bloco": "BE",
    "bloco de esquerda": "BE",
    "pcp": "PCP",
    "partido comunista": "PCP",
    "partido comunista portugues": "PCP",
    "comunistas": "PCP",
    "livre": "L",
    "pessoas animais natureza": "PAN",
    "cds": "CDS-PP",
    "cdspp": "CDS-PP",
    "cds pp": "CDS-PP",
    "partido popular": "CDS-PP",
    "verdes": "PEV",
    "os verdes": "PEV",
    "juntos pelo povo": "JPP",
    "governo": GOVERNMENT,
    "government": GOVERNMENT,
    "gov": GOVERNMENT,
}

# Official start/end dates (the JSON's DataInicioleg/DataFimleg are legislative-session dates)
LEGISLATURE_DATES: dict[str, tuple[str, str | None]] = {
    "X": ("2005-03-10", "2009-10-14"),
    "XI": ("2009-10-15", "2011-06-19"),
    "XII": ("2011-06-20", "2015-10-22"),
    "XIII": ("2015-10-23", "2019-10-24"),
    "XIV": ("2019-10-25", "2022-03-28"),
    "XV": ("2022-03-29", "2024-03-25"),
    "XVI": ("2024-03-26", "2025-06-02"),
    "XVII": ("2025-06-03", None),
}

ROMAN = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100}


def fold(text: str) -> str:
    """Lower-case and strip accents/punctuation noise."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.lower().replace("–", " ").replace("-", " ")
    return re.sub(r"\s+", " ", text).strip()


def normalise_party(name: str, known: set[str] | None = None) -> str | None:
    """Map a user-supplied party name to its code (e.g. 'Livre' -> 'L').

    ``known`` is the set of actor names present in the database; when given,
    an exact (case-insensitive) match against it wins, and a unique partial
    match is accepted for non-inscribed deputies (e.g. 'Joacine').
    """
    if not name or not name.strip():
        return None
    raw = name.strip()
    known = known or set()

    for code in list(PARTY_NAMES) + sorted(known):
        if raw.lower() == code.lower():
            return code
    folded = fold(raw)
    if folded in _ALIASES:
        return _ALIASES[folded]
    for code, full in PARTY_NAMES.items():
        if folded == fold(full) or folded == fold(code):
            return code
    partial = [k for k in known if folded and folded in fold(k)]
    if len(partial) == 1:
        return partial[0]
    return None


def roman_to_int(s: str) -> int:
    total, prev = 0, 0
    for ch in reversed(s.upper()):
        val = ROMAN[ch]
        total = total - val if val < prev else total + val
        prev = max(prev, val)
    return total


def int_to_roman(n: int) -> str:
    out = []
    for val, sym in ((50, "L"), (40, "XL"), (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")):
        while n >= val:
            out.append(sym)
            n -= val
    return "".join(out)


def normalise_legislature(leg: str | int | None) -> str | None:
    """'17', 17, 'xvii', 'XVII Legislatura' -> 'XVII'."""
    if leg is None:
        return None
    s = str(leg).strip().upper().replace("LEGISLATURA", "").strip()
    if not s:
        return None
    if s.isdigit():
        return int_to_roman(int(s))
    if re.fullmatch(r"[IVXL]+", s):
        return int_to_roman(roman_to_int(s))
    raise ValueError(f"Not a legislature: {leg!r}. Use a Roman numeral such as 'XVII' or a number such as 17.")
