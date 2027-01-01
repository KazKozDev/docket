"""A seller printed under "Bill to" is the buyer: roles the page contradicts."""
import pytest

from docket import verify

TAIL = "Subtotal: 100.00\nTotal: 100.00 EUR"


def _invoice(head: str, seller: dict, buyer: dict, document_type: str = "invoice"):
    page = f"Invoice no: INV-7\nDate: 2026-03-02\n{head}\n{TAIL}"

    def line_of(text: str) -> str:
        return next((line for line in page.splitlines() if text in line), text)

    document = {
        "invoice_number": "INV-7", "issue_date": "2026-03-02", "seller": seller, "buyer": buyer, "currency": "EUR",
        "subtotal": 100.0, "total_amount": 100.0,
        "field_locations": {path: {"page": 1, "quote": quote} for path, quote in {
            "invoice_number": "Invoice no: INV-7", "issue_date": "Date: 2026-03-02", "subtotal": "Subtotal: 100.00",
            "total_amount": "Total: 100.00 EUR", "seller.name": line_of(seller["name"]),
            "buyer.name": line_of(buyer["name"])}.items()},
    }
    return verify(document, page, document_type=document_type)


def _swapped(result) -> set[str]:
    return {i.field for i in result.validation_issues if i.severity == "error" and "printed as" in i.message}


ACME, BETA = {"name": "Acme GmbH"}, {"name": "Beta SA"}
LAYOUTS = [
    "Seller: Acme GmbH\nBuyer: Beta SA",
    "Acme GmbH\nBerlin\nBill to:\nBeta SA\nMadrid",
    "Verkäufer\nNummer: | 5499\nName: | Acme GmbH\nKäufer/Leistungsempfänger\nNummer: | 1625\nName: | Beta SA",
    "Verkáufer | Káufer\nAcme GmbH | Beta SA\nBerlin | Madrid",
    "Au 1 rue X - Acme GmbH\n**Adresse de livraison**\nBeta SA",
    "| Fournisseur : | Acme GmbH |\n| Client : | Beta SA |",
    "Proveedor: Acme GmbH\nCliente: 1934\nBeta SA",
]


@pytest.mark.parametrize("head", LAYOUTS)
def test_right_roles_pass_and_swapped_ones_go_to_review(head):
    assert not _swapped(_invoice(head, ACME, BETA))
    swapped = _invoice(head, BETA, ACME)
    assert swapped.needs_review
    assert "seller.name" in _swapped(swapped)


@pytest.mark.parametrize("head", [
    "Acme GmbH\nBeta SA",  # no labels
    "Beta SA\nOur customer service is happy to help\nAcme GmbH",  # a word, not a label
    "Customer: Beta SA\nSeller: Beta SA\nAcme GmbH",  # the page itself is of two minds
])
def test_without_a_clear_label_nothing_is_claimed(head):
    assert not _swapped(_invoice(head, ACME, BETA))
    assert not _swapped(_invoice(head, BETA, ACME))


def _with_id(party: dict, value: str) -> dict:
    return {**party, "tax_ids": [{"value": value, "scheme": "other"}]}


@pytest.mark.parametrize("head", [
    "Acme GmbH\nTax no 111222333\nBeta SA\nTax no 444555666",
    "Acme GmbH, tax no 111222333\nCustomer tax no: 444555666\nBeta SA",
])
def test_tax_numbers_given_to_the_wrong_party(head):
    right = _invoice(head, _with_id(ACME, "111222333"), _with_id(BETA, "444555666"))
    wrong = _invoice(head, _with_id(ACME, "444555666"), _with_id(BETA, "111222333"))
    assert not _swapped(right)
    assert "seller.tax_ids[0]" in _swapped(wrong)


def test_a_seller_number_in_the_footer_is_not_the_buyers():
    head = "Acme GmbH\nBill to:\nBeta SA\nMadrid\nThank you\nTax no 111222333"
    assert not _swapped(_invoice(head, _with_id(ACME, "111222333"), BETA))


def _receipt(page: str, name: str, tax_id: str):
    document = {
        "merchant_name": name, "merchant_tax_id": tax_id, "transaction_date": "2026-03-02", "currency": "EUR",
        "total_amount": 5.0, "field_locations": {
            "merchant_name": {"page": 1, "quote": name}, "transaction_date": {"page": 1, "quote": "2026-03-02"},
            "total_amount": {"page": 1, "quote": "TOTAL 5,00 EUR"}}}
    return verify(document, page, document_type="receipt")


def test_a_customers_number_is_not_the_merchants():
    page = "Cafe Sol\nNIF: 503513709\n2026-03-02\nNIF Cliente: 510776914\nTOTAL 5,00 EUR"
    assert not _swapped(_receipt(page, "Cafe Sol", "503513709"))
    assert "merchant_tax_id" in _swapped(_receipt(page, "Cafe Sol", "510776914"))


MERCHANT_NIF, CUSTOMER_NIF = "503513709", "121653897"


def _number_errors(page: str, number: str) -> list[str]:
    return [i.message for i in _receipt(page, "Cafe Sol", number).validation_issues
            if i.field == "merchant_tax_id" and i.severity == "error"]


@pytest.mark.parametrize("first, second", [
    (f"3004-503 Coimbra - Cont: {MERCHANT_NIF}", f"NIF: {CUSTOMER_NIF}"),
    ("NIF: PT503 513 709", f"N. Contribuinte: {CUSTOMER_NIF}"),
])
def test_the_second_tax_number_of_a_receipt_is_the_customers(first, second):
    page = f"Cafe Sol\n{first}\n\n{second}\n2026-03-02\nTOTAL 5,00 EUR"
    assert not _number_errors(page, MERCHANT_NIF)
    assert any(MERCHANT_NIF in message for message in _number_errors(page, CUSTOMER_NIF))


@pytest.mark.parametrize("before", [
    f"NIF Cliente: {CUSTOMER_NIF}",  # the page says whose it is
    f"Tel: {CUSTOMER_NIF}",  # not a tax number
    "NIF: 121653898",  # fails its check digit
])
def test_a_number_before_the_merchants_may_be_something_else(before):
    page = f"Cafe Sol\n{before}\nNIF: {MERCHANT_NIF}\n2026-03-02\nTOTAL 5,00 EUR"
    assert not _number_errors(page, MERCHANT_NIF)


def test_a_shop_that_prints_its_own_number_in_the_footer():
    page = f"Cafe Sol\nLisboa\n2026-03-02\nContribuinte: {CUSTOMER_NIF}\nTOTAL 5,00 EUR\nNIF: {MERCHANT_NIF}"
    assert not _number_errors(page, MERCHANT_NIF)


def test_a_number_above_the_merchants_name_proves_nothing():
    page = f"NIF: {CUSTOMER_NIF}\nCafe Sol\nNIF: {MERCHANT_NIF}\n2026-03-02\nTOTAL 5,00 EUR"
    assert not _number_errors(page, MERCHANT_NIF)


def _named_as_customer(page: str) -> bool:
    return any(i.field == "merchant_name" and i.severity == "error" and "customer" in i.message
               for i in _receipt(page, "Cafe Sol", MERCHANT_NIF).validation_issues)


@pytest.mark.parametrize("line", ["Nome : Cafe Sol", "Nome ........: Cafe Sol", "| Nome: | Cafe Sol |"])
def test_a_name_printed_only_as_the_customers_is_not_the_shops(line):
    # The shop's own heading is torn off or covered, so the customer is the first name left.
    page = f"... SA,\nLisboa\n{line}\nN.I.F.: {MERCHANT_NIF}\n2026-03-02\nTOTAL 5,00 EUR"
    assert _named_as_customer(page)


def test_a_shop_that_buys_from_itself_is_still_the_shop():
    page = f"Cafe Sol\nNIF: {MERCHANT_NIF}\n2026-03-02\nNome: Cafe Sol\nTOTAL 5,00 EUR"
    assert not _named_as_customer(page)


def test_the_sender_of_a_waybill_is_not_its_receiver():
    page = "Waybill WB-7\n2026-03-02\nAbsender: Nordlager AB\nEmpfänger: Sur Obra SL"

    def waybill(shipper: str, consignee: str):
        cite = {"waybill_number": "Waybill WB-7", "waybill_date": "2026-03-02",
                "shipper_name": next(ln for ln in page.splitlines() if shipper in ln),
                "consignee_name": next(ln for ln in page.splitlines() if consignee in ln)}
        return verify({"waybill_number": "WB-7", "waybill_date": "2026-03-02", "shipper_name": shipper,
                       "consignee_name": consignee,
                       "field_locations": {k: {"page": 1, "quote": v} for k, v in cite.items()}},
                      page, document_type="waybill")

    assert not _swapped(waybill("Nordlager AB", "Sur Obra SL"))
    assert _swapped(waybill("Sur Obra SL", "Nordlager AB")) == {"shipper_name", "consignee_name"}


@pytest.mark.parametrize("head", [
    "Bill to:\nAcme GmbH | Beta SA\nBerlin | Madrid",
    "Invoice | Bill to:\nAcme GmbH | Beta SA",
    "Acme GmbH\nBill to:\nBeta SA\nMadrid\nAcme GmbH",
    "Bill to:\nBeta SA\nAcme GmbH, Berlin",
])
def test_a_label_claims_only_the_name_it_stands_over(head):
    assert not _swapped(_invoice(head, ACME, BETA))


def test_a_label_over_one_column_still_shows_a_swap():
    assert _swapped(_invoice("Invoice | Bill to:\nAcme GmbH | Beta SA", BETA, ACME)) == {"seller.name"}
