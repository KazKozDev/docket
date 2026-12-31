"""Company names and quotes, compared the way OCR and models rewrite them."""
from __future__ import annotations

import re
import unicodedata


def value_at(document, path: str):
    """Value at a dotted field path ('seller.name', 'items[0].price'); None
    where any step is missing."""
    current = document
    for part in path.split("."):
        name, _, index = part.partition("[")
        current = getattr(current, name, None)
        if current is None:
            return None
        if index:
            try:
                current = current[int(index.rstrip("]"))]
            except (IndexError, ValueError, TypeError):
                return None
    return current


def _alnum(text: str) -> str:
    return "".join(ch for ch in text.casefold() if ch.isalnum())


# Stripped before comparing company names, so that "Acme Corp" and
# "Acme Corporation" are recognised as one entity. Spanish, Catalan and the
# other EU forms are here because the target deployment is Barcelona.
_LEGAL_SUFFIXES = {
    "inc",
    "incorporated",
    "corp",
    "corporation",
    "company",
    "co",
    "ltd",
    "limited",
    "llc",
    "llp",
    "lp",
    "plc",
    "sa",
    "sau",
    "sl",
    "slu",
    "sca",
    "gmbh",
    "mbh",
    "bv",
    "nv",
    "ag",
    "as",
    "oy",
    "ab",
    "pte",
    "pty",
    "srl",
    "spa",
    "sarl",
    "kg",
    "ou",
}


def _core_name(name: str) -> str:
    """A company name with its legal form removed.

    "Acme Corp" and "Acme Corporation" are the same counterparty; comparing
    the raw strings says otherwise, which is how a contract with itself
    passes validation.
    """
    tokens = _CJK_LEGAL_FORM_RE.sub(" ", _normalize(name)).split()
    # Normalising drops the dots in "S.A.", leaving two single-letter tokens.
    # Glue trailing single letters back together so the suffix list can see
    # "sa" — otherwise every Spanish company name keeps its legal form.
    while len(tokens) >= 2 and len(tokens[-1]) == 1 and len(tokens[-2]) == 1:
        tokens[-2:] = [tokens[-2] + tokens[-1]]
    while tokens and tokens[-1] in _LEGAL_SUFFIXES:
        tokens.pop()
    return " ".join(tokens)


# Everything but letters and digits, and also accented Latin letters.
_NOT_ALNUM_RE = re.compile(r"(?:[\W_]|[\u00aa-\u024f\u1e00-\u1eff])+")


_FULL_WIDTH_RE = re.compile(r"[\uff00-\uffef]+")


# Legal forms written without a space, before or after the name.
_CJK_LEGAL_FORM_RE = re.compile("株式会社|有限会社|合同会社|股份有限公司|有限责任公司|有限公司|주식회사")


def _same_entity(a: str, b: str) -> bool:
    """One company under both names. Names with nothing left to compare
    are not evidence of anything."""
    core = _core_name(a)
    return bool(core) and core == _core_name(b)


def _normalize(text: str) -> str:
    """Collapse to lowercase alphanumerics so that "Acme Corp." and
    "ACME  Corp" compare equal. Punctuation and spacing are exactly what a
    model rewrites without changing meaning, so they can't be part of the
    comparison. Letters of every script count; accented Latin ones don't,
    since OCR drops and swaps accents. Full-width forms equal the plain ones.
    """
    plain = _FULL_WIDTH_RE.sub(lambda m: unicodedata.normalize("NFKC", m.group(0)), text)
    return _NOT_ALNUM_RE.sub(" ", plain.lower()).strip()


def _appears_in(value: str, normalized_text: str) -> bool:
    normalized = _normalize(value)
    return bool(normalized) and normalized in normalized_text
