"""Helpers that build the two-layer issue payload with the exact field casing
the API expects.

Gotcha the API imposes: the outer layer is snake_case (``document_type``,
``canonical``) but everything inside ``canonical`` is PascalCase (``Recipient``,
``Lines``, ``Totals``, ``VKNorTCKN`` …). A snake_case key inside ``canonical`` is
silently ignored. These builders encode that so callers never get it wrong.

Totals are computed from the lines with :class:`~decimal.Decimal` to avoid float
kuruş drift; ``LineTotal`` is the KDV-excl net used verbatim by the server.
"""

from dataclasses import asdict, is_dataclass
from decimal import Decimal


def _d(x):
    """Accept either a Party/Line dataclass or a plain dict."""
    return asdict(x) if is_dataclass(x) else x


def _party(p):
    p = _d(p)
    return {
        "VKNorTCKN": p["vkn_tckn"],
        "Title": p.get("title", ""),
        "Address": p.get("address", ""),
        "TaxOffice": p.get("tax_office", ""),
        "Email": p.get("email", ""),
        "Phone": p.get("phone", ""),
    }


def _lines_and_totals(lines):
    canon = []
    subtotal = Decimal("0")
    vat_total = Decimal("0")
    for l in lines:
        l = _d(l)
        qty = Decimal(str(l["qty"]))
        unit = Decimal(str(l["unit_price"]))
        rate = Decimal(str(l["vat_rate"]))  # 0.20 == %20
        line_net = (qty * unit).quantize(Decimal("0.01"))
        subtotal += line_net
        vat_total += (line_net * rate).quantize(Decimal("0.01"))
        canon.append({
            "Title": l["title"],
            "ProductCode": l.get("product_code", ""),
            "Quantity": float(qty),
            "UnitPrice": float(unit),
            "UnitCode": l.get("unit_code", "C62"),
            "VatRate": float(rate),
            "LineTotal": float(line_net),
        })
    totals = {
        "SubtotalExclVAT": float(subtotal),
        "VatTotal": float(vat_total),
        "DiscountTotal": 0,
        "GrandTotal": float(subtotal + vat_total),
    }
    return canon, totals


def build_payload(document_type, recipient, lines, *, transaction_header_id=None,
                  issuer=None, recipient_alias="", invoice_type_code="SATIS",
                  note=None):
    """Generic builder. ``recipient``/``issuer`` are dicts with ``vkn_tckn`` +
    optional ``title``/``address``/``tax_office``/``email``/``phone``. ``lines``
    are dicts with ``title``/``qty``/``unit_price``/``vat_rate`` (+ optional
    ``product_code``/``unit_code``).

    ``transaction_header_id`` is REQUIRED — the ``transaction_id`` returned by
    :meth:`~finansfatura.FinansfaturaClient.create_order`. Every document hangs
    off a sale: that is what feeds the turnover report, the current account and
    stock. The server rejects a sale-less document for API clients too; this
    raises before the request so you don't burn a round trip.

    The one exception is a refund (``invoice_type_code="IADE"``): attaching it to
    the sale would count that sale twice, so it is issued unattached.

    Leave ``recipient_alias`` empty unless you know the mailbox handle: the
    server looks the VKN up at GİB and upgrades ``EARSIV`` to ``EFATURA`` (with
    the right alias) when the recipient turns out to be registered.

    Do NOT pass ``issuer`` in production — the server fills seller identity from
    the company profile. It exists only for testing before the profile VKN is set.
    """
    if not transaction_header_id and str(invoice_type_code).upper() != "IADE":
        raise ValueError(
            "transaction_header_id is required — create the sale first with "
            "create_order() and pass its transaction_id"
        )
    canon_lines, totals = _lines_and_totals(lines)
    canonical = {
        "DocumentType": document_type,
        "InvoiceTypeCode": invoice_type_code,
        "Currency": "TRY",
        "RecipientAlias": recipient_alias or "",
        "Recipient": _party(recipient),
        "Lines": canon_lines,
        "Totals": totals,
    }
    if issuer is not None:
        canonical["Issuer"] = _party(issuer)
    if note:
        canonical["Note"] = note
    payload = {"document_type": document_type, "canonical": canonical}
    if transaction_header_id:
        payload["transaction_header_id"] = transaction_header_id
    return payload


def build_earsiv_payload(recipient, lines, **kwargs):
    """e-Arşiv (final consumer / non-registered recipient — TCKN is fine).

    The safe default for e-commerce: if the buyer turns out to be a registered
    e-Fatura taxpayer, the server upgrades the document for you."""
    return build_payload("EARSIV", recipient, lines, **kwargs)


def build_efatura_payload(recipient, lines, recipient_alias="", **kwargs):
    """e-Fatura (GİB-registered recipient). ``recipient_alias`` is optional — the
    server resolves the mailbox handle from the VKN when you leave it empty."""
    return build_payload("EFATURA", recipient, lines,
                         recipient_alias=recipient_alias, **kwargs)
