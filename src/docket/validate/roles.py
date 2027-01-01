"""Who is who: a party the page prints under the other party's label.

With seller and buyer swapped every name is still on the page and every sum
still adds up. What gives it away is the label nearest to the name ("Bill to",
"Käufer", "Cliente:"). Only a contradiction is reported: a page without labels,
or one that prints a name under both, proves nothing.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterator

from pydantic import BaseModel

from ..catalog.models import PurchaseOrder, Receipt, Waybill
from ..schemas import ValidationIssue
from .text import _core_name, _normalize, value_at

# Labels as `_plain` writes them: lowercase, without accents.
_SELLER = (
    "seller", "vendor", "supplier", "sold by", "issued by", "issuer", "bill from", "verkaufer", "lieferant",
    "rechnungssteller", "leistungserbringer", "fournisseur", "vendeur", "emetteur", "proveedor", "vendedor",
    "emisor", "fornitore", "venditore", "cedente", "fornecedor", "emitente", "leverancier", "verkoper",
    "sprzedawca", "dostawca",
)
_BUYER = (
    "buyer", "customer", "client", "bill to", "billed to", "sold to", "invoice to", "ship to", "deliver to",
    "delivery address", "shipping address", "billing address", "customer name", "kaufer", "kunde",
    "leistungsempfanger", "rechnungsempfanger", "rechnungsadresse", "rechnungsanschrift", "lieferadresse",
    "lieferanschrift", "acheteur", "destinataire", "facture a", "adresse de livraison", "adresse de facturation",
    "cliente", "comprador", "destinatario", "facturar a", "direccion de envio", "direccion de facturacion",
    "acquirente", "cessionario", "nome cliente", "nome do cliente", "adquirente", "klant", "koper", "factuuradres",
    "nabywca", "odbiorca",
)
_SHIPPER = ("shipper", "consignor", "sender", "ship from", "absender", "versender", "expediteur", "remitente",
            "mittente", "expedidor", "remetente", "afzender", "nadawca")
_CONSIGNEE = ("consignee", "receiver", "recipient", "ship to", "deliver to", "empfanger", "destinataire",
              "destinatario", "consignatario", "geadresseerde", "odbiorca")
_ID_WORDS = r"(?:vat|tax|nif|nipc|cif|nie|contribuinte|ust|uid|tva|siret|p\.? ?iva|btw|nip|id|no|nr|number|numero|reg)"
# How far above a name its label may stand: a number and an address between.
_LABEL_REACH = 6

# "Nome ........: ACME LDA": dots that lead to the value.
_LEADER_RE = re.compile(r"\.{2,}")

_Roles = tuple[str, str]
_Labels = dict[str, re.Pattern[str]]
_Shows = Callable[[str], bool]


def _plain(text: str) -> str:
    letters = unicodedata.normalize("NFKD", text.casefold())
    return re.sub(r"[*_#`]+", "", "".join(c for c in letters if not unicodedata.combining(c)))


def _label_pattern(words: tuple[str, ...]) -> re.Pattern[str]:
    """A cell that is the label ("Käufer/Leistungsempfänger", "Kunde:") or
    opens with it and a colon ("Cliente: 1934", "Customer VAT no: 12")."""
    names = "|".join(sorted(map(re.escape, words), key=len, reverse=True))
    label = rf"(?:{names})"
    with_id = rf"(?:{_ID_WORDS}[. ]*)*{label}(?:[ .\-]*{_ID_WORDS}[.]?)*"
    return re.compile(rf"^\W*{with_id}(?:\s*/\s*{label})*\s*(?:$|[:/]\s*(?P<rest>.*)$)")


_TRADE: _Labels = {"seller": _label_pattern(_SELLER), "buyer": _label_pattern(_BUYER)}
_FREIGHT: _Labels = {"shipper": _label_pattern(_SHIPPER), "consignee": _label_pattern(_CONSIGNEE)}


# On a till slip the shop stands in the heading without a label; a bare
# "Nome:" is the customer's line.
_TILL_SLIP: _Labels = {"buyer": _label_pattern((*_BUYER, "nome"))}


def _cells(line: str) -> list[str]:
    return [cell for cell in re.split(r"\s*\|\s*|\t+|\s{3,}", line.strip()) if cell]


def _role_of(cell: str, labels: _Labels) -> str | None:
    roles = [role for role, pattern in labels.items() if pattern.match(_plain(cell))]
    return roles[0] if len(roles) == 1 else None


def _names_someone(cells: list[str], column: int, labels: _Labels) -> bool:
    """Whether the label already has its name beside it ("Seller: Acme"); a
    number there ("Cliente: 1934") is not one."""
    rest = [m["rest"] or "" for pattern in labels.values() if (m := pattern.match(_plain(cells[column])))]
    beside = cells[column + 1] if column + 1 < len(cells) and not _role_of(cells[column + 1], labels) else ""
    return bool(re.search(r"[^\W\d_]{2,}", " ".join([*rest, beside])))


def _role_above(lines: list[list[str]], row: int, column: int, labels: _Labels, other: _Shows) -> str | None:
    """The role of the nearest label over a cell. A label claims one name: the
    other party's between them, or beside this one with the label over
    neither column, leaves the question open."""
    shared = any(other(cell) for cell in lines[row])
    for above in range(row - 1, max(row - 1 - _LABEL_REACH, -1), -1):
        found = [(n, role) for n, cell in enumerate(lines[above]) if (role := _role_of(cell, labels))]
        if not found:
            if any(other(cell) for cell in lines[above]):
                return None
            continue
        if any(_names_someone(lines[above], n, labels) for n, _ in found):
            return None
        if len({role for _, role in found}) == 1 and not shared:
            return found[0][1]
        # "Seller | Buyer" over "Acme | Beta": the label of the same column.
        same_width = len(lines[above]) == len(lines[row])
        return next((role for n, role in found if n == column), None) if same_width else None
    return None


def _printed_roles(raw_text: str, shows: _Shows, labels: _Labels, *, other: _Shows | None = None) -> set[str]:
    """The roles of the labels at every cell that shows the value. Labels on
    the lines above count only for a name, given how to tell the `other`."""
    lines = [_cells(line) for line in raw_text.splitlines()]
    roles: set[str] = set()
    for row, cells in enumerate(lines):
        for column, cell in enumerate(cells):
            if not shows(cell):
                continue
            role = _role_of(cell, labels) or (_role_of(cells[column - 1], labels) if column else None)
            if role is None and other is not None:
                role = _role_above(lines, row, column, labels, other)
            if role is not None:
                roles.add(role)
    return roles


def _shows_name(name: str) -> _Shows:
    core = _core_name(name)
    return lambda cell: bool(core) and re.search(rf"(?<!\w){re.escape(core)}(?!\w)", _normalize(cell)) is not None


def _shows_any_name(names: list[str]) -> _Shows:
    checks = [_shows_name(name) for name in names]
    return lambda cell: any(shows(cell) for shows in checks)


def _shows_number(number: str) -> _Shows:
    digits = "".join(c for c in number.casefold() if c.isalnum())
    return lambda cell: len(digits) > 4 and digits in "".join(c for c in cell.casefold() if c.isalnum())


def _contradiction(path: str, value: str, own: str, printed: set[str]) -> ValidationIssue | None:
    if not printed or own in printed:
        return None
    return ValidationIssue(field=path, message=f"{value!r} is printed as the {' and '.join(sorted(printed))}, "
                                               f"not as the {own} — the parties may be swapped")


def _tax_numbers(document: BaseModel, party: str) -> Iterator[tuple[str, str]]:
    for n, tax in enumerate(value_at(document, f"{party}.tax_ids") or []):
        yield f"{party}.tax_ids[{n}]", tax.value


def _nearest_party(raw_text: str, number: str, names: dict[str, str]) -> str | None:
    """The party named on the number's line or closest above it."""
    last: str | None = None
    shows = _shows_number(number)
    for line in raw_text.splitlines():
        named = [party for party, name in names.items() if _shows_name(name)(line)]
        if len(named) == 1:
            last = named[0]
        elif named:
            last = None
        if shows(line):
            return last
    return None


def _exchanged_numbers(document: BaseModel, raw_text: str, parties: _Roles) -> list[ValidationIssue]:
    """Each party's number stands with the other party's name. One alone is
    no sign: a seller's number is often printed in the footer."""
    names = {party: value_at(document, f"{party}.name") or "" for party in parties}
    first, second = ([(path, value, _nearest_party(raw_text, value, names))
                      for path, value in _tax_numbers(document, party)] for party in parties)
    crossed = [(path, value) for path, value, near in first if near == parties[1]]
    if not crossed or not any(near == parties[0] for _, _, near in second):
        return []
    return [ValidationIssue(field=path, message=f"{value!r} is printed as the number of {names[parties[1]]!r}, "
                                                f"not of {names[parties[0]]!r}") for path, value in crossed]


def _only_as_customer(name: str, raw_text: str) -> bool:
    """Every place that prints the name is the customer's line: the shop's
    own heading is torn off, covered or misread."""
    shows = _shows_name(name)
    lines = [_cells(_LEADER_RE.sub(" ", line)) for line in raw_text.splitlines()]
    roles = [_role_of(cell, _TILL_SLIP) or (_role_of(cells[n - 1], _TILL_SLIP) if n else None)
             for cells in lines for n, cell in enumerate(cells) if shows(cell)]
    return bool(roles) and all(role == "buyer" for role in roles)


def _customer_as_shop(receipt: Receipt, raw_text: str) -> ValidationIssue | None:
    if not _only_as_customer(receipt.merchant_name, raw_text):
        return None
    return ValidationIssue(field="merchant_name", message=(
        f"{receipt.merchant_name!r} is printed only on the customer's line — the shop's own name was not read"))


def check_roles(document: BaseModel, raw_text: str) -> list[ValidationIssue]:
    if isinstance(document, Receipt):
        found = [
            _contradiction("merchant_name", document.merchant_name, "seller",
                           _printed_roles(raw_text, _shows_name(document.merchant_name), _TRADE,
                                          other=_shows_any_name([]))),
            _contradiction("merchant_tax_id", document.merchant_tax_id or "", "seller",
                           _printed_roles(raw_text, _shows_number(document.merchant_tax_id or ""), _TRADE)),
        ]
        if found[0] is None:
            found = [_customer_as_shop(document, raw_text), *found[1:]]
        return [issue for issue in found if issue]
    labels = _FREIGHT if isinstance(document, Waybill) else _TRADE
    fields = _party_names(document)
    issues = []
    for path, (role, name) in fields.items():
        rivals = [rival for key, (_, rival) in fields.items() if key != path]
        issues.append(_contradiction(path, name, role, _printed_roles(
            raw_text, _shows_name(name), labels, other=_shows_any_name(rivals))))
    for party, role in (("seller", "seller"), ("supplier", "seller"), ("buyer", "buyer")):
        issues += [_contradiction(path, value, role, _printed_roles(raw_text, _shows_number(value), labels))
                   for path, value in _tax_numbers(document, party)]
    seller = "supplier" if isinstance(document, PurchaseOrder) else "seller"
    reported = [issue for issue in issues if issue]
    known = {issue.field for issue in reported}
    return reported + [i for i in _exchanged_numbers(document, raw_text, (seller, "buyer")) if i.field not in known]


def _party_names(document: BaseModel) -> dict[str, tuple[str, str]]:
    paths = {"seller.name": "seller", "supplier.name": "seller", "buyer.name": "buyer",
             "shipper_name": "shipper", "consignee_name": "consignee"}
    return {path: (role, name) for path, role in paths.items() if isinstance(name := value_at(document, path), str)}
