"""Helpers that build the two-layer issue payload with the exact field casing
the API expects.

Gotcha the API imposes: the outer layer is snake_case (``document_type``,
``canonical``) but everything inside ``canonical`` is PascalCase (``Recipient``,
``Lines``, ``Totals``, ``VKNorTCKN`` …). A snake_case key inside ``canonical`` is
silently ignored. These builders encode that so callers never get it wrong.

The one exception is the ``*_info`` blocks (``return_info`` and the document-type
extras): those fields DO carry a json tag on the server, so there the snake_case
key is the correct one and PascalCase is the one that gets dropped.

Totals are computed from the lines with :class:`~decimal.Decimal` to avoid float
kuruş drift; ``LineTotal`` is the KDV-excl net used verbatim by the server.
"""

import re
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


def _lines_and_totals(lines, exemption_code="", exemption_reason=""):
    code = str(exemption_code or "").strip()
    reason = str(exemption_reason or "").strip()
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
        line = {
            "Title": l["title"],
            "ProductCode": l.get("product_code", ""),
            "Quantity": float(qty),
            "UnitPrice": float(unit),
            "UnitCode": l.get("unit_code", "C62"),
            "VatRate": float(rate),
            "LineTotal": float(line_net),
        }
        # TEVKİFAT — satır bazında, kod yeterli. ORAN GÖNDERİLMEZ: her GİB
        # kodunun yasal oranı sabittir ve sunucu oranı koddan türetir (612
        # temizlik 2023'te 7/10 → 9/10). Oranı istemciden almak eski
        # entegrasyonların yanlış beyanı demekti.
        if l.get("withholding_code"):
            line["WithholdingCode"] = str(l["withholding_code"]).strip()
            if l.get("withholding_name"):
                line["WithholdingName"] = str(l["withholding_name"])
        # ÖZEL MATRAH — KDV'nin hesaplanacağı taban satırın net tutarından
        # FARKLIYSA. İstisnayla karıştırma: orada KDV yoktur, burada vardır.
        if l.get("tax_base_amount"):
            line["TaxBaseAmount"] = float(Decimal(str(l["tax_base_amount"])))
            line["TaxBaseCode"] = str(l.get("tax_base_code", "")).strip()
            line["TaxBaseReason"] = str(l.get("tax_base_reason", "")).strip()
        # VAT EXEMPTION — zero-VAT lines only, exactly as the server does it:
        # attaching it to a VAT-bearing line would make the exemption look like
        # it covers that line too.
        if rate == 0:
            if not code or not reason:
                raise ValueError(
                    "a line with vat_rate 0 needs exemption_code and "
                    "exemption_reason — GİB rejects a zero-VAT line without an "
                    "exemption reason"
                )
            line["TaxExemptionReasonCode"] = code
            line["TaxExemptionReason"] = reason
        canon.append(line)
    totals = {
        "SubtotalExclVAT": float(subtotal),
        "VatTotal": float(vat_total),
        "DiscountTotal": 0,
        "GrandTotal": float(subtotal + vat_total),
    }
    return canon, totals


def _is_return_type(code):
    """IADE, TEVKIFATIADE and YTBIADE all need the original-invoice reference."""
    return str(code or "").strip().upper() in ("IADE", "TEVKIFATIADE", "YTBIADE")


def _original_ref(ref):
    """The refunded invoice's number + issue date. The date goes out as RFC 3339
    because the server parses it into a Go ``time.Time``; a bare "2026-09-27"
    fails to unmarshal and surfaces as a meaningless 400.
    """
    ref = _d(ref) if ref is not None else {}
    number = str(ref.get("number", "")).strip()
    date = str(ref.get("issue_date", "")).strip()
    if not number or not date:
        raise ValueError(
            'a refund needs return_info={"number": ..., "issue_date": '
            '"YYYY-MM-DD"} — GİB rejects a refund without the original invoice '
            "reference"
        )
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        date += "T00:00:00Z"
    return {"Number": number, "IssueDate": date}


def _scenario(document_type, scenario):
    """Validate the e-Fatura scenario. Empty is fine — the server defaults to
    TICARIFATURA. Anything else is rejected here rather than silently
    overwritten server-side.
    """
    s = str(scenario or "").strip().upper()
    if not s:
        return ""
    if str(document_type).upper() != "EFATURA":
        raise ValueError(
            f"scenario only applies to EFATURA; {document_type} has a fixed scenario"
        )
    if s not in ("TEMELFATURA", "TICARIFATURA"):
        raise ValueError(f"scenario must be TEMELFATURA or TICARIFATURA, got: {s}")
    return s


def build_payload(document_type, recipient, lines, *, transaction_header_id=None,
                  issuer=None, recipient_alias="", invoice_type_code="SATIS",
                  note=None, exemption_code="", exemption_reason="",
                  scenario="", return_info=None, currency="TRY",
                  exchange_rate=0, exchange_rate_date=""):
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

    A refund (``invoice_type_code`` ``IADE``/``TEVKIFATIADE``/``YTBIADE``) needs
    the ORIGINAL invoice it refunds: pass ``return_info`` as
    ``{"number": "FF32026000000123", "issue_date": "2026-09-27"}``. GİB rejects
    a refund without that reference, so this is required, not optional.

    ``currency`` + ``exchange_rate`` only matter on a refund: on a sale the
    server takes both from the sale itself. A refund repeats the rate the
    original sale carried — it does not set a new one.

    ``scenario`` picks the e-Fatura scenario and only applies to ``EFATURA``:
    ``TEMELFATURA`` (the recipient cannot answer; the document is final) or
    ``TICARIFATURA`` (the recipient may send KABUL/RED within 8 days, the
    default). The difference is legal, not cosmetic. e-Arşiv has no choice.

    A line with ``vat_rate`` 0 needs a VAT-exemption reason — GİB rejects a
    zero-VAT line without one — so pass ``exemption_code`` +
    ``exemption_reason``. The code is document-level and lands only on the
    zero-VAT lines.
    """
    # Muafiyet ÜÇ iade tipini de kapsar (bkz. _is_return_type): TEVKIFATIADE ve
    # YTBIADE de iadedir ve satışa bağlanırsa aynı satış iki kez sayılır.
    if not transaction_header_id and not _is_return_type(invoice_type_code):
        raise ValueError(
            "transaction_header_id is required — create the sale first with "
            "create_order() and pass its transaction_id"
        )
    canon_lines, totals = _lines_and_totals(lines, exemption_code, exemption_reason)
    scen = _scenario(document_type, scenario)
    cur = str(currency or "TRY").strip().upper() or "TRY"
    canonical = {
        "DocumentType": document_type,
        "InvoiceTypeCode": invoice_type_code,
        "Currency": cur,
        "RecipientAlias": recipient_alias or "",
        "Recipient": _party(recipient),
        "Lines": canon_lines,
        "Totals": totals,
    }
    if scen:
        canonical["Scenario"] = scen
    if cur != "TRY":
        rate = float(exchange_rate or 0)
        if rate <= 0:
            raise ValueError(
                "exchange_rate is required when currency is not TRY — a "
                "foreign-currency document cannot be issued without the TL rate"
            )
        canonical["ExchangeRate"] = rate
        if exchange_rate_date:
            canonical["ExchangeRateDate"] = str(exchange_rate_date)
    # İADE ATFI — anahtar snake_case: canonical'ın geri kalanı PascalCase
    # bağlanır (alanların json tag'i yok) ama *_info blokları TAG'LIDIR.
    # "ReturnInfo" sessizce düşer ve belge atıfsız iade olarak reddedilir.
    if _is_return_type(invoice_type_code):
        canonical["return_info"] = {"Originals": [_original_ref(return_info)]}
    elif return_info is not None:
        raise ValueError(
            "return_info only applies to a refund — set invoice_type_code to IADE"
        )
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
