import unittest

from finansfatura import Line, Party, build_earsiv_payload, build_efatura_payload


class TestPayload(unittest.TestCase):
    def test_dataclass_and_dict_inputs_are_equivalent(self):
        via_dict = build_earsiv_payload(
            recipient={"vkn_tckn": "11111111111", "title": "Ahmet"},
            lines=[{"title": "A", "qty": 2, "unit_price": 100.0, "vat_rate": 0.20}],
            transaction_header_id="t-1",
        )
        via_model = build_earsiv_payload(
            recipient=Party(vkn_tckn="11111111111", title="Ahmet"),
            lines=[Line(title="A", qty=2, unit_price=100.0, vat_rate=0.20)],
            transaction_header_id="t-1",
        )
        assert via_dict == via_model

    def test_earsiv_casing_and_totals(self):
        p = build_earsiv_payload(
            recipient={"vkn_tckn": "11111111111", "title": "Ahmet"},
            lines=[
                {"title": "A", "qty": 2, "unit_price": 100.0, "vat_rate": 0.20},
                {"title": "B", "qty": 1, "unit_price": 50.0, "vat_rate": 0.20},
            ],
            transaction_header_id="t-1",
        )
        # outer layer snake_case, canonical PascalCase
        assert p["document_type"] == "EARSIV"
        c = p["canonical"]
        assert c["DocumentType"] == "EARSIV"
        assert c["Recipient"]["VKNorTCKN"] == "11111111111"
        # 2*100 + 1*50 = 250 net, 20% KDV = 50, grand 300
        assert c["Totals"]["SubtotalExclVAT"] == 250.0
        assert c["Totals"]["VatTotal"] == 50.0
        assert c["Totals"]["GrandTotal"] == 300.0
        assert c["Lines"][0]["LineTotal"] == 200.0
        # Issuer must NOT be present unless explicitly injected
        assert "Issuer" not in c

    def test_issuer_injection_and_efatura_alias(self):
        p = build_efatura_payload(
            recipient={"vkn_tckn": "1234567801", "title": "Kurum"},
            lines=[{"title": "X", "qty": 1, "unit_price": 10.0, "vat_rate": 0.20}],
            recipient_alias="urn:mail:defaultpk@example.com",
            issuer={"vkn_tckn": "1234567801", "title": "Satici"},
            transaction_header_id="t-1",
        )
        c = p["canonical"]
        assert c["DocumentType"] == "EFATURA"
        assert c["RecipientAlias"] == "urn:mail:defaultpk@example.com"
        assert c["Issuer"]["VKNorTCKN"] == "1234567801"

    def test_transaction_header_id_and_default_alias(self):
        lines = [{"title": "A", "qty": 1, "unit_price": 100.0, "vat_rate": 0.20}]
        p = build_earsiv_payload(
            recipient={"vkn_tckn": "11111111111", "title": "Ahmet"},
            lines=lines,
            transaction_header_id="9f1c2d3e-4a5b",
        )
        assert p["transaction_header_id"] == "9f1c2d3e-4a5b"
        # empty alias is sent explicitly — that's what makes the server resolve it
        assert p["canonical"]["RecipientAlias"] == ""

    def test_sale_is_mandatory_except_for_refunds(self):
        lines = [{"title": "A", "qty": 1, "unit_price": 100.0, "vat_rate": 0.20}]
        # every document hangs off a sale — no sale id, no payload
        with self.assertRaises(ValueError):
            build_earsiv_payload(recipient={"vkn_tckn": "1"}, lines=lines)
        # …except a refund: attaching it would count the sale twice
        iade = build_earsiv_payload(recipient={"vkn_tckn": "1"}, lines=lines,
                                    invoice_type_code="IADE",
                                    return_info={"number": "FF32026000000123",
                                                 "issue_date": "2026-09-27"})
        assert "transaction_header_id" not in iade
        assert iade["canonical"]["InvoiceTypeCode"] == "IADE"

    # İstisna BELGE DÜZEYİNDE verilir, yalnız %0 satırlara iner. KDV'li satıra
    # iliştirilse istisna beyanı o satırı da kapsamış görünürdü.
    def test_exemption_lands_only_on_zero_vat_lines(self):
        p = build_earsiv_payload(
            recipient={"vkn_tckn": "1"},
            lines=[
                {"title": "İstisnalı", "qty": 1, "unit_price": 100.0, "vat_rate": 0},
                {"title": "KDV'li", "qty": 1, "unit_price": 100.0, "vat_rate": 0.20},
            ],
            transaction_header_id="t-1",
            exemption_code="301",
            exemption_reason="11/1-a Mal ihracatı",
        )
        lines = p["canonical"]["Lines"]
        assert lines[0]["TaxExemptionReasonCode"] == "301"
        assert lines[0]["TaxExemptionReason"] == "11/1-a Mal ihracatı"
        assert "TaxExemptionReasonCode" not in lines[1]

    # Sunucu zaten ERROR_INVOICE_ZERO_VAT_NEEDS_EXEMPTION döner; burada hata
    # alanın adıyla, istek gitmeden gelir.
    def test_zero_vat_without_exemption_raises(self):
        zero = [{"title": "A", "qty": 1, "unit_price": 100.0, "vat_rate": 0}]
        with self.assertRaises(ValueError):
            build_earsiv_payload(
                recipient={"vkn_tckn": "1"}, lines=zero, transaction_header_id="t-1"
            )
        # kod var metin yok → GİB cbc:TaxExemptionReason'ı boş kabul etmiyor
        with self.assertRaises(ValueError):
            build_earsiv_payload(
                recipient={"vkn_tckn": "1"},
                lines=zero,
                transaction_header_id="t-1",
                exemption_code="301",
            )

    # TEMEL ile TİCARİ farkı hukuki: TEMEL'de alıcı yanıt veremez, belge kesindir.
    def test_scenario_only_on_efatura(self):
        line = [{"title": "A", "qty": 1, "unit_price": 100.0, "vat_rate": 0.20}]
        p = build_efatura_payload(
            recipient={"vkn_tckn": "1234567801"}, lines=line,
            transaction_header_id="t-1", scenario="temelfatura",
        )
        assert p["canonical"]["Scenario"] == "TEMELFATURA"

        # verilmezse hiç gönderilmez — sunucu TICARIFATURA'ya normalleştirir
        d = build_efatura_payload(
            recipient={"vkn_tckn": "1234567801"}, lines=line,
            transaction_header_id="t-1",
        )
        assert "Scenario" not in d["canonical"]

        # e-Arşiv'de seçim yok; sunucuda sessizce ezilmek yerine burada patlar
        with self.assertRaises(ValueError):
            build_earsiv_payload(
                recipient={"vkn_tckn": "1"}, lines=line,
                transaction_header_id="t-1", scenario="TEMELFATURA",
            )
        with self.assertRaises(ValueError):
            build_efatura_payload(
                recipient={"vkn_tckn": "1234567801"}, lines=line,
                transaction_header_id="t-1", scenario="IHRACAT",
            )

    # Atıf anahtarı snake_case (``return_info``) olmalı: o alan sunucuda TAG'LI,
    # PascalCase yazım sessizce düşüyor ve belge atıfsız iade olarak çıkıyor.
    def test_return_info_snake_case_and_rfc3339(self):
        line = [{"title": "A", "qty": 1, "unit_price": 100.0, "vat_rate": 0.20}]
        p = build_earsiv_payload(
            recipient={"vkn_tckn": "1"}, lines=line, invoice_type_code="IADE",
            return_info={"number": "FF32026000000123", "issue_date": "2026-09-27"},
        )
        assert "ReturnInfo" not in p["canonical"]
        ref = p["canonical"]["return_info"]["Originals"][0]
        assert ref["Number"] == "FF32026000000123"
        assert ref["IssueDate"] == "2026-09-27T00:00:00Z"

    def test_refund_without_original_rejected(self):
        line = [{"title": "A", "qty": 1, "unit_price": 100.0, "vat_rate": 0.20}]
        for code in ("IADE", "TEVKIFATIADE", "YTBIADE"):
            with self.assertRaises(ValueError):
                build_earsiv_payload(
                    recipient={"vkn_tckn": "1"}, lines=line, invoice_type_code=code
                )
        # satış belgesine atıf iliştirilmez
        with self.assertRaises(ValueError):
            build_earsiv_payload(
                recipient={"vkn_tckn": "1"}, lines=line, transaction_header_id="t-1",
                return_info={"number": "X", "issue_date": "2026-09-27"},
            )

    # Para birimi/kur yalnız iadede anlamlı: satışta sunucu ikisini de satıştan alır.
    def test_foreign_currency_needs_rate(self):
        line = [{"title": "A", "qty": 1, "unit_price": 100.0, "vat_rate": 0.20}]
        ref = {"number": "FF32026000000123", "issue_date": "2026-09-27"}
        usd = build_earsiv_payload(
            recipient={"vkn_tckn": "1"}, lines=line, invoice_type_code="IADE",
            return_info=ref, currency="usd", exchange_rate=41.37,
            exchange_rate_date="2026-09-27",
        )
        assert usd["canonical"]["Currency"] == "USD"
        assert usd["canonical"]["ExchangeRate"] == 41.37
        assert usd["canonical"]["ExchangeRateDate"] == "2026-09-27"

        # TRY belgede kur alanı hiç gönderilmez
        t = build_earsiv_payload(
            recipient={"vkn_tckn": "1"}, lines=line, transaction_header_id="t-1"
        )
        assert "ExchangeRate" not in t["canonical"]

        with self.assertRaises(ValueError):
            build_earsiv_payload(
                recipient={"vkn_tckn": "1"}, lines=line, invoice_type_code="IADE",
                return_info=ref, currency="USD",
            )

    # ORAN GÖNDERİLMEZ: her GİB kodunun yasal oranı sabit, sunucu koddan türetiyor.
    def test_withholding_and_tax_base_are_per_line_without_rate(self):
        p = build_earsiv_payload(
            recipient={"vkn_tckn": "1"},
            lines=[
                {"title": "Temizlik hizmeti", "qty": 1, "unit_price": 1000.0,
                 "vat_rate": 0.20, "withholding_code": " 612 ",
                 "withholding_name": "Temizlik hizmeti"},
                {"title": "İkinci el araç", "qty": 1, "unit_price": 550000.0,
                 "vat_rate": 0.20, "tax_base_amount": 50000.0,
                 "tax_base_code": "812", "tax_base_reason": "Kâr marjı"},
            ],
            transaction_header_id="t-1",
        )
        wl, tb = p["canonical"]["Lines"]
        assert wl["WithholdingCode"] == "612"
        assert "WithholdingPercent" not in wl
        assert tb["TaxBaseAmount"] == 50000.0
        assert tb["TaxBaseCode"] == "812"
        assert "TaxBaseAmount" not in wl
        assert "WithholdingCode" not in tb


if __name__ == "__main__":
    unittest.main()
