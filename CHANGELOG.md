# Changelog

Notable changes per release. Versions follow [semver](https://semver.org);
while below 1.0 a breaking change bumps the minor.

## [0.2.0] — 2026-08-16

The client only covered invoicing; the API expects the sale to exist first.

### Added

- `create_order()` — `POST /v1/integrations/orders`, the mandatory first step.
  Prices there are KDV-**inclusive** with a percentage `vat_rate`, the opposite
  of the invoice payload.
- `order_status()` — bulk invoice status for up to 50 `external_id`s. This is
  where `invoice_number` shows up; the issue response never carries it.
- `transaction_header_id` on the payload builders, linking the invoice to its
  sale (turnover report, current account, stock).
- OAuth 2.0: `OAuth` (authorize URL, `exchange_code`, `refresh`, `revoke`) and
  `generate_pkce()`. `FinansfaturaClient(access_token=...)` sends
  `Authorization: Bearer` instead of `X-Api-Key`.
- `ValidationError` (400/422) and `RateLimitError` (429).
- `.retryable` on every error, encoding the API's retry table.
- `SANDBOX_BASE_URL`, `MAX_STATUS_IDS`.
- `page_size` on `list_invoices()`.

### Changed

- **Breaking:** `DEFAULT_BASE_URL` is the API host only
  (`https://api.finansfatura.com`); paths are built by the client. If you passed
  a custom `base_url` ending in `/v1/invoicing`, drop that suffix.
- `recipient_alias` is optional in `build_efatura_payload()` and always sent (as
  `""` when unknown) — that empty value is what makes the server resolve the GİB
  mailbox and upgrade `EARSIV` to `EFATURA` by itself.
- `FinansfaturaClient` requires exactly one of `api_key` / `access_token`.

## [0.1.1] — 2026-07-07

### Added

- `Party` / `Line` dataclasses as an optional typed alternative to dicts.

## [0.1.0] — 2026-07-07

First release: `issue_invoice`, `get_invoice`, `list_invoices`, `download`,
`cancel`, the `canonical` payload builders with Decimal totals, and typed errors.
