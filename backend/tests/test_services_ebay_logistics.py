from app.services import ebay_logistics


def test_logistics_urls_use_beta_api_version(monkeypatch):
    monkeypatch.setattr(ebay_logistics, "_base_url", lambda: "https://api.ebay.test")

    assert ebay_logistics._shipping_quote_url() == ("https://api.ebay.test/sell/logistics/v1_beta/shipping_quote")
    assert ebay_logistics._create_shipment_url() == (
        "https://api.ebay.test/sell/logistics/v1_beta/shipment/create_from_shipping_quote"
    )
    assert ebay_logistics._shipment_url("shipment-id") == (
        "https://api.ebay.test/sell/logistics/v1_beta/shipment/shipment-id"
    )
    assert ebay_logistics._download_label_url("shipment-id") == (
        "https://api.ebay.test/sell/logistics/v1_beta/shipment/shipment-id/download_label_file"
    )
