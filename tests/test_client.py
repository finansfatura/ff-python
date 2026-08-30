import unittest

from finansfatura import (
    FinansfaturaClient,
    InsufficientCredits,
    OAuth,
    RateLimitError,
    generate_pkce,
)


class FakeResp:
    def __init__(self, status, payload=None, content=b""):
        self.status_code = status
        self._payload = payload
        self.content = content

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload

    @property
    def text(self):
        return "error"


class FakeSession:
    def __init__(self, resp):
        self.resp = resp
        self.calls = []

    def post(self, url, **kw):
        self.calls.append(("POST", url, kw))
        return self.resp

    def get(self, url, **kw):
        self.calls.append(("GET", url, kw))
        return self.resp


def _order(**over):
    """A minimally valid order: id, one line, and a buyer that names the recipient."""
    return {"external_id": "ORD-1",
            "buyer": {"title": "Ahmet Yılmaz", "tckn": "11111111111"},
            "lines": [{"title": "A", "quantity": 1, "unit_price": 120.0, "vat_rate": 20}],
            **over}


class TestClient(unittest.TestCase):
    def test_issue_sets_idempotency_header_and_returns_json(self):
        resp = FakeResp(200, {"invoice_id": "abc", "status": "QUEUED"})
        sess = FakeSession(resp)
        ff = FinansfaturaClient(api_key="ff_live_x", session=sess)

        out = ff.issue_invoice({"document_type": "EARSIV"}, idempotency_key="order-1")

        assert out["status"] == "QUEUED"
        method, url, kw = sess.calls[0]
        assert method == "POST" and url.endswith("/invoices/")
        assert kw["headers"]["X-Api-Key"] == "ff_live_x"
        assert kw["headers"]["Idempotency-Key"] == "order-1"

    def test_error_status_maps_to_typed_exception(self):
        resp = FakeResp(402, {"message": "insufficient credits"})
        ff = FinansfaturaClient(api_key="ff_live_x", session=FakeSession(resp))
        with self.assertRaises(InsufficientCredits) as ctx:
            ff.issue_invoice({}, idempotency_key="order-2")
        assert ctx.exception.status == 402

    def test_missing_idempotency_key_rejected_client_side(self):
        ff = FinansfaturaClient(api_key="ff_live_x", session=FakeSession(FakeResp(200, {})))
        with self.assertRaises(ValueError):
            ff.issue_invoice({}, idempotency_key="")

    def test_api_key_required(self):
        with self.assertRaises(ValueError):
            FinansfaturaClient(api_key="")

    def test_exactly_one_credential(self):
        with self.assertRaises(ValueError):
            FinansfaturaClient(api_key="k", access_token="t")

    def test_access_token_sends_bearer_not_api_key(self):
        sess = FakeSession(FakeResp(200, {"statuses": []}))
        ff = FinansfaturaClient(access_token="at_123", session=sess)
        ff.order_status("ecomsoft", ["A"])
        _, _, kw = sess.calls[0]
        assert kw["headers"]["Authorization"] == "Bearer at_123"
        assert "X-Api-Key" not in kw["headers"]

    def test_create_order_hits_integrations_path(self):
        sess = FakeSession(FakeResp(201, {"imported": True, "transaction_id": "t-1"}))
        ff = FinansfaturaClient(api_key="ff_live_x", session=sess)

        out = ff.create_order(_order())

        assert out["transaction_id"] == "t-1"
        method, url, _ = sess.calls[0]
        assert method == "POST" and url.endswith("/v1/integrations/orders")

    def test_create_order_requires_a_buyer_to_name_the_recipient(self):
        sess = FakeSession(FakeResp(201, {}))
        ff = FinansfaturaClient(api_key="ff_live_x", session=sess)

        for bad in ({"external_id": "", "lines": [{}], "buyer": {"title": "A"}},
                    _order(lines=[]),
                    _order(buyer=None),
                    _order(buyer={"email": "a@b.c"})):
            with self.assertRaises(ValueError):
                ff.create_order(bad)
        # rejected before the request — no round trip burned on a known-bad body
        assert sess.calls == []
        # contact_name stands in for title: it is what names the recipient
        ff.create_order(_order(buyer={"contact_name": "Ahmet Yılmaz"}))
        assert len(sess.calls) == 1

    def test_order_status_joins_ids_and_caps_at_50(self):
        sess = FakeSession(FakeResp(200, {"statuses": []}))
        ff = FinansfaturaClient(api_key="ff_live_x", session=sess)

        ff.order_status("ecomsoft", ["ORD-1", "ORD-2"])

        method, url, kw = sess.calls[0]
        assert method == "GET"
        assert url.endswith("/v1/integrations/ecomsoft/orders/status")
        assert kw["params"]["external_ids"] == "ORD-1,ORD-2"

        with self.assertRaises(ValueError):
            ff.order_status("ecomsoft", [str(i) for i in range(51)])
        with self.assertRaises(ValueError):
            ff.order_status("ecomsoft", [])

    def test_rate_limit_is_retryable_but_validation_is_not(self):
        ff = FinansfaturaClient(api_key="ff_live_x",
                                session=FakeSession(FakeResp(429, {"message": "slow down"})))
        with self.assertRaises(RateLimitError) as ctx:
            ff.create_order(_order())
        assert ctx.exception.retryable is True

        ff = FinansfaturaClient(api_key="ff_live_x",
                                session=FakeSession(FakeResp(400, {"message": "validation error"})))
        with self.assertRaises(Exception) as ctx:
            ff.create_order(_order())
        assert ctx.exception.retryable is False


class TestOAuth(unittest.TestCase):
    def test_pkce_pair_is_urlsafe_and_verifiable(self):
        import base64
        import hashlib

        verifier, challenge = generate_pkce()
        assert "=" not in verifier and "+" not in challenge and "/" not in challenge
        expected = base64.urlsafe_b64encode(
            hashlib.sha256(verifier.encode()).digest()
        ).rstrip(b"=").decode()
        assert challenge == expected

    def test_authorize_url_carries_pkce_and_state(self):
        oauth = OAuth(client_id="cid", client_secret="sec",
                      redirect_uri="https://app.example.com/cb",
                      session=FakeSession(FakeResp(200, {})))
        url = oauth.authorize_url(code_challenge="chal", state="xyz")
        assert url.startswith("https://app.finansfatura.com/oauth/authorize?")
        assert "code_challenge=chal" in url and "code_challenge_method=S256" in url
        assert "response_type=code" in url and "state=xyz" in url

    def test_sandbox_api_url_implies_sandbox_panel(self):
        from finansfatura import SANDBOX_BASE_URL

        oauth = OAuth(client_id="cid", base_url=SANDBOX_BASE_URL,
                      redirect_uri="https://app.example.com/cb",
                      session=FakeSession(FakeResp(200, {})))
        assert oauth.authorize_url().startswith("https://sandbox-app.finansfatura.com/")

    def test_token_endpoints_keep_trailing_slash(self):
        sess = FakeSession(FakeResp(200, {"access_token": "at", "refresh_token": "rt"}))
        oauth = OAuth(client_id="cid", client_secret="sec",
                      redirect_uri="https://app.example.com/cb", session=sess)

        tok = oauth.exchange_code("the-code", code_verifier="ver")
        assert tok["access_token"] == "at"
        _, url, kw = sess.calls[0]
        assert url.endswith("/v1/oauth/token/")
        assert kw["data"]["grant_type"] == "authorization_code"
        assert kw["data"]["code_verifier"] == "ver"
        assert kw["data"]["client_secret"] == "sec"

        oauth.revoke("rt")
        _, url, kw = sess.calls[1]
        assert url.endswith("/v1/oauth/revoke/")
        assert kw["data"]["token"] == "rt"


if __name__ == "__main__":
    unittest.main()
