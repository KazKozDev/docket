"""A buyer's name taken out of the seller's column of contact details."""
import pytest

from docket.catalog.models import Invoice
from docket.layout.models import BoundingBox, PageLayout, TextLine, WordToken
from docket.validate import validate
from docket.validate.columns import check_party_columns

LEFT, RIGHT = 0.1, 0.7
CHAR_WIDTH, LINE_HEIGHT, LINE_STEP = 0.01, 0.01, 0.03


def _page(rows: list[tuple[str, str]]) -> PageLayout:
    """A page of two columns, one (left, right) pair per line."""
    words, lines = [], []
    for row, cells in enumerate(rows):
        top, members = 0.05 + row * LINE_STEP, []
        for start, text in zip((LEFT, RIGHT), cells, strict=True):
            x = start
            for part in text.split():
                box = BoundingBox(x0=x, y0=top, x1=x + len(part) * CHAR_WIDTH, y1=top + LINE_HEIGHT)
                members.append(WordToken(id=f"p1-w{len(words) + len(members)}", text=part, bbox=box, page=1))
                x = box.x1 + CHAR_WIDTH
        if members:
            words += members
            lines.append(TextLine(id=f"p1-l{row}", text=" | ".join(c for c in cells if c),
                                  bbox=BoundingBox.union(w.bbox for w in members), word_ids=[w.id for w in members]))
    return PageLayout(page_number=1, width=1000, height=1000, unit="px", backend="tesseract", words=words, lines=lines,
                      text="\n".join(line.text for line in lines))


def _invoice(buyer_name: str, seller_name: str = "Acme GmbH") -> Invoice:
    return Invoice.model_validate({
        "invoice_number": "INV-7", "issue_date": "2026-03-02", "currency": "EUR", "subtotal": 100, "total_amount": 100,
        "seller": {"name": seller_name, "address": {"street": "Ecke 12", "postal_code": "12345"},
                   "email": "info@acme.example"},
        "buyer": {"name": buyer_name, "address": {"street": "Bahnstr. 42", "postal_code": "88802"}},
    })


CONTACT_COLUMN = [
    ("", "Acme GmbH"),
    ("", "Ecke 12"),
    ("Theodor Est", "12345 Stadthausen"),
    ("Bahnstr. 42", "http://acme.example/"),
    ("", "Ingmar Fo"),
    ("88802 Spielkreis", "info@acme.example"),
]


def _fields(document: Invoice, rows: list[tuple[str, str]]) -> list[str]:
    return [issue.field for issue in check_party_columns(document, [_page(rows)])]


def test_a_contact_in_the_sellers_column_is_not_the_buyer():
    assert _fields(_invoice("Ingmar Fo"), CONTACT_COLUMN) == ["buyer.name"]


def test_the_name_over_its_own_address_passes():
    assert _fields(_invoice("Theodor Est"), CONTACT_COLUMN) == []


@pytest.mark.parametrize("rows", [
    # the seller's logo on the left, its address on the right, the buyer below the logo
    [("Acme GmbH", "Ecke 12"), ("", "12345 Stadthausen"), ("", "info@acme.example"),
     ("Beta SA", ""), ("Bahnstr. 42", ""), ("88802 Spielkreis", "")],
    # the name and the address side by side
    [("", "Acme GmbH"), ("Bahnstr. 42", "Beta SA"), ("", "info@acme.example")],
    # printed twice, once over the address
    [("Beta SA", "Acme GmbH"), ("Bahnstr. 42", "Ecke 12"), ("", "Beta SA"), ("", "info@acme.example")],
    # no address of the buyer on the page
    [("", "Acme GmbH"), ("", "Beta SA"), ("", "info@acme.example")],
])
def test_ordinary_layouts_are_left_alone(rows):
    assert _fields(_invoice("Beta SA"), rows) == []


def test_validate_reports_it_as_an_error_only_with_page_geometry():
    document, page = _invoice("Ingmar Fo"), _page(CONTACT_COLUMN)

    def reported(**extra) -> list[str]:
        return [i.field for i in validate(document, pages=[page.text], **extra)
                if i.severity == "error" and "column" in i.message]

    assert reported(page_layouts=[page]) == ["buyer.name"]
    assert reported() == []
