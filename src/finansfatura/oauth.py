"""OAuth 2.0 authorization code flow (RFC 6749) with PKCE.

Use this instead of API keys when your product serves many taxpayers: they click
"connect" in your app, approve the consent screen, and you get a token — no
copy-pasted key.

    from finansfatura import FinansfaturaClient, OAuth, generate_pkce

    oauth = OAuth(client_id="...", client_secret="...",
                  redirect_uri="https://app.example.com/ff/callback")

    verifier, challenge = generate_pkce()          # store verifier in the session
    redirect_to = oauth.authorize_url(code_challenge=challenge, state="csrf-token")

    # ... taxpayer approves, we get ?code=... on the redirect_uri ...
    token = oauth.exchange_code(code, code_verifier=verifier)
    ff = FinansfaturaClient(access_token=token["access_token"])

Every refresh invalidates the previous refresh token — always persist the newest
one you were handed.
"""

import base64
import hashlib
import secrets

from .client import DEFAULT_BASE_URL, SANDBOX_BASE_URL
from .errors import error_from_response

#: where the taxpayer approves the connection (panel, not API)
AUTHORIZE_BASE_URL = "https://app.finansfatura.com"
SANDBOX_AUTHORIZE_BASE_URL = "https://sandbox-app.finansfatura.com"

DEFAULT_SCOPE = "invoice:read invoice:write"


def generate_pkce():
    """Return a ``(code_verifier, code_challenge)`` pair for ``S256``.

    Keep the verifier server-side until the callback comes back; send only the
    challenge to the authorize URL.
    """
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode()
    digest = hashlib.sha256(verifier.encode()).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    return verifier, challenge


class OAuth:
    """The three OAuth calls, with your client credentials bound once.

    Get ``client_id`` / ``client_secret`` and register your ``redirect_uri``
    through partner@finansfatura.com.
    """

    def __init__(self, client_id, client_secret=None, redirect_uri=None,
                 base_url=DEFAULT_BASE_URL, authorize_base_url=AUTHORIZE_BASE_URL,
                 timeout=15, session=None):
        if not client_id:
            raise ValueError("client_id is required")
        self.client_id = client_id
        self.client_secret = client_secret
        self.redirect_uri = redirect_uri
        self.base = base_url.rstrip("/")
        # sandbox api ⇒ sandbox panel, so callers only override one url
        if base_url.rstrip("/") == SANDBOX_BASE_URL and authorize_base_url == AUTHORIZE_BASE_URL:
            authorize_base_url = SANDBOX_AUTHORIZE_BASE_URL
        self.authorize_base = authorize_base_url.rstrip("/")
        self.timeout = timeout
        if session is None:
            import requests
            session = requests.Session()
        self.session = session

    def authorize_url(self, code_challenge=None, state=None, scope=DEFAULT_SCOPE,
                      redirect_uri=None):
        """Build the consent-screen URL to send the taxpayer to.

        ``redirect_uri`` must match one of your registered addresses **exactly**;
        partial matches are rejected. Requested scopes must be a subset of the
        ones granted to your client.
        """
        from urllib.parse import urlencode

        params = {
            "client_id": self.client_id,
            "redirect_uri": redirect_uri or self.redirect_uri,
            "response_type": "code",
            "scope": scope,
        }
        if not params["redirect_uri"]:
            raise ValueError("redirect_uri is required")
        if code_challenge:
            params["code_challenge"] = code_challenge
            params["code_challenge_method"] = "S256"
        if state:
            params["state"] = state
        return f"{self.authorize_base}/oauth/authorize?{urlencode(params)}"

    def exchange_code(self, code, code_verifier=None, redirect_uri=None):
        """POST /v1/oauth/token/ — trade the callback ``code`` for tokens."""
        return self._token({
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri or self.redirect_uri,
            "code_verifier": code_verifier,
        })

    def refresh(self, refresh_token):
        """POST /v1/oauth/token/ — swap a refresh token for a fresh pair.

        The old refresh token dies here; store the one you get back.
        """
        return self._token({
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        })

    def revoke(self, token):
        """POST /v1/oauth/revoke/ — end the connection from your side."""
        resp = self.session.post(
            # trailing slash is mandatory — the slashless form is not redirected
            f"{self.base}/v1/oauth/revoke/",
            data=self._creds({"token": token}),
            timeout=self.timeout,
        )
        self._handle(resp)
        return True

    # -- internals ---------------------------------------------------------
    def _creds(self, form):
        form = {k: v for k, v in form.items() if v}
        form["client_id"] = self.client_id
        if self.client_secret:
            form["client_secret"] = self.client_secret
        return form

    def _token(self, form):
        resp = self.session.post(
            f"{self.base}/v1/oauth/token/",
            data=self._creds(form),
            timeout=self.timeout,
        )
        return self._handle(resp).json()

    def _handle(self, resp):
        if resp.status_code >= 400:
            try:
                body = resp.json()
            except ValueError:
                body = resp.text
            raise error_from_response(resp.status_code, body)
        return resp
