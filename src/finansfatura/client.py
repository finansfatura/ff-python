"""HTTP client for the Finansfatura API.

The integration is two steps: create the sale, then invoice it.

    from finansfatura import FinansfaturaClient, build_earsiv_payload

    ff = FinansfaturaClient(api_key="ff_live_...")

    sale = ff.create_order({
        "provider": "ECOMSOFT",
        "external_id": "ORD-1042",
        "total_price": 120.0,                        # KDV *dahil*
        "buyer": {"title": "Ahmet Yılmaz", "tckn": "11111111111"},
        "lines": [{"title": "Kulaklık", "sku": "SKU-1042",
                   "quantity": 1, "unit_price": 120.0, "vat_rate": 20}],
    })

    payload = build_earsiv_payload(
        recipient={"vkn_tckn": "11111111111", "title": "Ahmet Yılmaz"},
        lines=[{"title": "Kulaklık", "qty": 1, "unit_price": 100.0,  # KDV *hariç*
                "vat_rate": 0.20}],
        transaction_header_id=sale["transaction_id"],
    )
    result = ff.issue_invoice(payload, idempotency_key="ORD-1042")

The order of the two is fixed and neither half is optional in the sense of being
skippable mid-flow: the sale needs a ``buyer`` (it becomes the document's billing
recipient, copied onto the sale), and the document needs the sale's
``transaction_id``. Issuing the document at all is still your call: leave it out
and the company invoices its sales from the panel.
"""

from .errors import error_from_response

DEFAULT_BASE_URL = "https://api.finansfatura.com"
SANDBOX_BASE_URL = "https://sandbox-api.finansfatura.com"

#: the status endpoint takes at most this many ids per call
MAX_STATUS_IDS = 50


class FinansfaturaClient:
    """Thin wrapper over the API.

    Authenticate with either an API key (``X-Api-Key``, one company, pasted by
    the taxpayer) or an OAuth access token (``Authorization: Bearer``, many
    companies, see :mod:`finansfatura.oauth`). Exactly one of the two.

    Pass a custom ``session`` (any object exposing ``get``/``post`` like a
    ``requests.Session``) to reuse connections or to inject a fake in tests.
    """

    def __init__(self, api_key=None, base_url=DEFAULT_BASE_URL, timeout=15,
                 session=None, access_token=None):
        if bool(api_key) == bool(access_token):
            raise ValueError("pass exactly one of api_key or access_token")
        self.api_key = api_key
        self.access_token = access_token
        self.base = base_url.rstrip("/")
        self.timeout = timeout
        if session is None:
            import requests  # only needed for real HTTP; payload helpers stay dep-free
            session = requests.Session()
        self.session = session

    # -- internals ---------------------------------------------------------
    def _headers(self, extra=None):
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["X-Api-Key"] = self.api_key
        else:
            h["Authorization"] = f"Bearer {self.access_token}"
        if extra:
            h.update(extra)
        return h

    def _handle(self, resp):
        if resp.status_code >= 400:
            try:
                body = resp.json()
            except ValueError:
                body = resp.text
            raise error_from_response(resp.status_code, body)
        return resp

    # -- sales -------------------------------------------------------------
    def create_order(self, order):
        """POST /v1/integrations/orders — turn an order into a sale.

        The first and mandatory step: the sale feeds the company's turnover,
        current account and stock, and survives a failed invoice attempt.

        ``order`` needs ``external_id`` (your stable order id — resending it
        never duplicates the sale), at least one line, and a ``buyer``. The buyer
        is copied onto the sale as the document's billing recipient — no current
        account ("cari") is created. Hence ``title`` (or ``contact_name``) is
        required: it is the name the document is issued to.

        The rest is optional but each field lands somewhere on the document:
        ``tckn`` / ``tax_number`` (one identity field there — ``tax_number``
        wins if you send both), ``tax_office``, ``address``, ``phone``, and
        ``email``. Send the identity when your channel has it: without it a
        registered e-Fatura recipient cannot be looked up at GİB. Send the
        e-mail too — on an e-Arşiv document GİB's mandatory delivery-type field
        is derived from it (``ELEKTRONIK`` with an address, ``KAGIT``
        without).

        Prices here are **KDV-inclusive** and ``vat_rate`` is a percentage
        (``20``) — the opposite of the invoice payload, which is KDV-exclusive
        with a ratio (``0.20``). Mixing the two up is the most common integration
        bug.

        Returns the API body; ``transaction_id`` is the sale id to pass on to
        :meth:`issue_invoice`, and ``already_imported`` tells you it was a repeat.
        """
        _validate_order(order)
        resp = self.session.post(
            f"{self.base}/v1/integrations/orders",
            json=order,
            headers=self._headers(),
            timeout=self.timeout,
        )
        return self._handle(resp).json()


    def refund(self, refund):
        """POST /v1/integrations/refunds — send a refund.

        A refund is its OWN document (an ``IADE`` invoice) with its own
        idempotency key, and it is deliberately not attached to the sale —
        attaching it would count the sale twice.

        ``refund`` needs ``external_id`` (your stable refund id — resending it
        never duplicates), ``order_external_id`` (the sale it refunds), at least
        one line and a ``buyer``. Lines carry POSITIVE amounts: the document
        type, not the sign, says it is a refund. Prices are KDV-INCLUSIVE and
        ``vat_rate`` is a percentage, exactly as in :meth:`create_order`.

        A refund of a foreign-currency sale still needs the rate; send the same
        ``exchange_rate`` the sale carried, or the document cannot be issued.
        """
        for required in ("external_id", "order_external_id"):
            if not refund.get(required):
                raise ValueError(f"{required} is required")
        if not refund.get("lines"):
            raise ValueError("at least one line is required")
        resp = self.session.post(
            f"{self.base}/v1/integrations/refunds",
            json=refund,
            headers=self._headers(),
            timeout=self.timeout,
        )
        return self._handle(resp).json()

    def order_status(self, provider, external_ids):
        """GET /v1/integrations/:provider/orders/status — bulk invoice status.

        ``external_ids`` is a list (or comma string) of your order ids, at most
        50 per call. Ids we never received are simply absent from the response,
        so match on ``external_id`` instead of trusting the order.
        """
        if isinstance(external_ids, str):
            external_ids = [i for i in external_ids.split(",") if i]
        else:
            external_ids = list(external_ids)
        if not external_ids:
            raise ValueError("external_ids is required")
        if len(external_ids) > MAX_STATUS_IDS:
            raise ValueError(f"at most {MAX_STATUS_IDS} external_ids per call")
        resp = self.session.get(
            f"{self.base}/v1/integrations/{provider}/orders/status",
            params={"external_ids": ",".join(external_ids)},
            headers=self._headers(),
            timeout=self.timeout,
        )
        return self._handle(resp).json()

    # -- invoices ----------------------------------------------------------
    def issue_invoice(self, payload, idempotency_key):
        """POST /v1/invoicing/invoices/ — issue a document. ``idempotency_key``
        (any unique string, e.g. the order id) is required; retrying with the
        same key never double-issues and never charges credits twice.

        The invoice number is not in the response — read it from
        :meth:`order_status` once the provider assigns it.
        """
        if not idempotency_key:
            raise ValueError("idempotency_key is required")
        resp = self.session.post(
            f"{self.base}/v1/invoicing/invoices/",
            json=payload,
            headers=self._headers({"Idempotency-Key": str(idempotency_key)}),
            timeout=self.timeout,
        )
        return self._handle(resp).json()

    def get_invoice(self, invoice_id):
        """GET /v1/invoicing/invoices/:id — one invoice."""
        resp = self.session.get(
            f"{self.base}/v1/invoicing/invoices/{invoice_id}",
            headers=self._headers(),
            timeout=self.timeout,
        )
        return self._handle(resp).json()

    def list_invoices(self, page=1, page_size=20):
        """GET /v1/invoicing/invoices/ — paginated list."""
        resp = self.session.get(
            f"{self.base}/v1/invoicing/invoices/",
            params={"page": page, "page_size": page_size},
            headers=self._headers(),
            timeout=self.timeout,
        )
        return self._handle(resp).json()

    def download(self, invoice_id, fmt="pdf"):
        """GET /v1/invoicing/invoices/:id/download — raw document bytes."""
        resp = self.session.get(
            f"{self.base}/v1/invoicing/invoices/{invoice_id}/download",
            params={"format": fmt},
            headers=self._headers(),
            timeout=self.timeout,
        )
        return self._handle(resp).content

    def cancel(self, invoice_id):
        """POST /v1/invoicing/invoices/:id/cancel — e-Arşiv cancels outright;
        e-Fatura starts a process that depends on the recipient."""
        resp = self.session.post(
            f"{self.base}/v1/invoicing/invoices/{invoice_id}/cancel",
            headers=self._headers(),
            timeout=self.timeout,
        )
        self._handle(resp)
        return True


def _validate_order(order):
    """Reject client-side what the server would reject anyway — one round trip
    saved, and the error names the field instead of arriving as a 400 body."""
    if not order.get("external_id"):
        raise ValueError("order['external_id'] is required")
    if not order.get("lines"):
        raise ValueError("order['lines'] must have at least one line")
    buyer = order.get("buyer") or {}
    if not buyer:
        raise ValueError(
            "order['buyer'] is required — it is the document's billing recipient"
        )
    if not (buyer.get("title") or "").strip() and not (buyer.get("contact_name") or "").strip():
        raise ValueError(
            "order['buyer'] needs 'title' (or 'contact_name') — it names the recipient"
        )
