import io
import json
import os
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.infrastructure import data_restore
from app.infrastructure.data_restore import apply_pending_restore, pending_dir
from app.main import app
from app.services import backup, condition_estimation

GOOD_MANIFEST = {"format": 1, "app_version": "1.0.0", "created_at": "2026-12-18T00:00:00+00:00"}


@pytest.fixture
def client():
    return TestClient(app, raise_server_exceptions=False)


def _zip(entries: dict[str, bytes]) -> io.BytesIO:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("manifest.json", json.dumps(GOOD_MANIFEST))
        for name, content in entries.items():
            archive.writestr(name, content)
    buf.seek(0)
    return buf


def _data_dir(root: Path) -> Path:
    data = root / "data"
    data.mkdir()
    (data / "inventory.db").write_bytes(b"old")
    return data


@pytest.mark.parametrize("name", ["a/../../evil.txt", "/etc/evil.txt", "uploads/../../evil.txt", "uploads\\evil.txt"])
def test_restore_rejects_paths_that_leave_the_data_folder(tmp_path, name):
    data = _data_dir(tmp_path)
    with pytest.raises(backup.RestoreError):
        backup.stage_restore(_zip({name: b"x"}), data)
    assert not pending_dir(data).exists()


@pytest.mark.parametrize("windows", [False, True])
@pytest.mark.parametrize("name", ["C:/evil.txt", "C:evil.txt", "uploads/c:/evil.txt", "uploads/a:stream"])
def test_restore_keeps_drive_letters_and_colons_inside_staging(tmp_path, monkeypatch, name, windows):
    monkeypatch.setattr(backup, "_WINDOWS", windows)
    data = _data_dir(tmp_path)
    pending = backup.stage_restore(_zip({name: b"x"}), data)
    staged = [p for p in pending.rglob("*") if p.is_file() and p.name != "manifest.json"]
    assert len(staged) == 1
    assert staged[0].resolve().is_relative_to(pending.resolve())
    if windows:
        assert ":" not in staged[0].relative_to(pending).as_posix()


def test_restore_skips_pickles_bad_models_and_rebuildable_caches(tmp_path):
    data = _data_dir(tmp_path)
    archive = _zip(
        {
            "inventory.db": b"restored",
            "uploads/scan.png": b"png",
            "cardkingdom_pricelist.pkl": b"evil pickle",
            "other_cache.pickle": b"evil pickle",
            "back_wear_model.npz": b"evil model",
            "body_finish_model.npz": b"evil model",
            "back_diff_template.npz": b"template",
            "cards.db": b"cards",
            "cards.db-wal": b"wal",
            "backup.db.zst": b"zst",
            "card_images/x.png": b"png",
            "raw_cache/x.json": b"{}",
        }
    )
    pending = backup.stage_restore(archive, data)
    files = sorted(p.relative_to(pending).as_posix() for p in pending.rglob("*") if p.is_file())
    assert files == ["inventory.db", "manifest.json", "uploads/scan.png"]


def test_backup_leaves_out_pickles_and_untrained_models(tmp_path):
    data = _data_dir(tmp_path)
    (data / "cardkingdom_pricelist.pkl").write_bytes(b"p")
    (data / "back_diff_template.npz").write_bytes(b"m")
    (data / "uploads").mkdir()
    (data / "uploads" / "back_wear_model.npz").write_bytes(b"m")
    buf = io.BytesIO()
    backup.write_backup(buf, data)
    assert set(zipfile.ZipFile(buf).namelist()) == {"manifest.json", "inventory.db"}


def test_shipped_back_wear_model_loads_without_pickle(monkeypatch):
    monkeypatch.setattr(condition_estimation, "_back_wear_model", condition_estimation._UNLOADED)
    model = condition_estimation._load_back_wear_model()
    assert model is not None and set(model) == {"w", "mu", "sd", "threshold"}


def test_failed_restore_swap_is_reported_and_retried(tmp_path, monkeypatch, client):
    data = _data_dir(tmp_path)
    backup.stage_restore(_zip({"inventory.db": b"restored"}), data)
    real_replace = os.replace

    def locked(src, dst):
        if Path(src) == data:
            raise PermissionError("folder is in use")
        return real_replace(src, dst)

    monkeypatch.setattr(data_restore, "restore_error", None)
    monkeypatch.setattr(data_restore.os, "replace", locked)
    assert apply_pending_restore(data) is None
    assert "folder is in use" in data_restore.restore_error
    assert (data / "inventory.db").read_bytes() == b"old"
    assert (pending_dir(data) / "manifest.json").is_file()
    assert client.get("/api/app/info").json()["restore_error"] == data_restore.restore_error

    monkeypatch.setattr(data_restore.os, "replace", real_replace)
    assert apply_pending_restore(data) is not None
    assert (data / "inventory.db").read_bytes() == b"restored"
    assert not (data / "manifest.json").exists()


def _restore_post(client, origin: str | None):
    headers = {"Origin": origin} if origin is not None else {}
    return client.post(
        "/api/app/restore", files={"file": ("b.cardlister", b"not a zip", "application/zip")}, headers=headers
    )


@pytest.mark.parametrize(
    "origin", ["https://evil.example", "null", "http://localhost.evil.example", "https://127.0.0.1.nip.io"]
)
def test_cross_site_writes_are_refused(client, monkeypatch, origin):
    from app.services import dev_mode

    calls = []
    monkeypatch.setattr(dev_mode, "set_enabled", lambda enabled: calls.append(enabled) or enabled)
    assert _restore_post(client, origin).status_code == 403
    assert client.put("/api/app/dev-mode", json={"enabled": True}, headers={"Origin": origin}).status_code == 403
    assert client.post("/api/app/card-db/install", headers={"Origin": origin}).status_code == 403
    assert calls == []


@pytest.mark.parametrize(
    "origin",
    [
        None,
        "http://testserver",
        "http://127.0.0.1:47615",
        "http://localhost:5173",
        "chrome-extension://abcdefghijklmnopabcdefghijklmnop",
    ],
)
def test_same_origin_extension_and_originless_writes_pass(client, origin):
    resp = _restore_post(client, origin)
    assert resp.status_code == 400
    assert "not a Card Lister backup" in resp.json()["detail"]


def test_tailnet_origin_is_trusted_only_when_configured(client, monkeypatch):
    from app.config import settings

    assert _restore_post(client, "https://my-laptop.example-tailnet.ts.net").status_code == 403
    monkeypatch.setattr(settings, "tailnet_host", "my-laptop.example-tailnet.ts.net")
    assert _restore_post(client, "https://my-laptop.example-tailnet.ts.net").status_code == 400
    assert _restore_post(client, "https://my-laptop.example-tailnet.ts.net:8443").status_code == 400


def test_cross_site_guard_is_off_outside_local_dev(client, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "local_dev", False)
    assert _restore_post(client, "https://evil.example").status_code != 403


@pytest.fixture
def scan_spies(monkeypatch):
    import asyncio

    from app.routers import watcher
    from app.services import card_db_install, scan_watcher, session_ingest
    from app.services.identification import CardIdentifier

    calls: list[str] = []
    cfg = watcher.WatcherSlotConfig(enabled=True, directory="/scans")

    async def resume():
        calls.append("resume")

    monkeypatch.setattr(card_db_install, "_installed_callbacks", [])
    monkeypatch.setattr(card_db_install, "install", lambda url: None)
    monkeypatch.setattr(watcher, "get_watcher_configs", lambda: [cfg])
    monkeypatch.setattr(scan_watcher, "start_watcher", lambda slot, **kw: calls.append(f"watch:{kw['watch_dir']}"))
    monkeypatch.setattr(session_ingest, "resume_interrupted_jobs", resume)
    monkeypatch.setattr(session_ingest, "register_loop", lambda loop, reset=False: None)
    monkeypatch.setattr(CardIdentifier, "get_instance", classmethod(lambda cls: calls.append("warm")))
    return calls, asyncio


def _settle(asyncio_mod, calls, expected):
    async def wait():
        for _ in range(200):
            if len(calls) >= expected:
                return
            await asyncio_mod.sleep(0.01)

    return wait()


def test_no_cards_defers_watchers_and_resume_until_card_db_installs(scan_spies):
    from app.services import card_db_install
    from app.services.scan_startup import warm_identifier_and_start

    calls, asyncio_mod = scan_spies

    async def scenario():
        await warm_identifier_and_start(False)
        await asyncio_mod.sleep(0.05)
        before = list(calls)
        await asyncio_mod.to_thread(card_db_install._run, "https://example.invalid/cards.db.zst")
        await _settle(asyncio_mod, calls, 2)
        return before

    before = asyncio_mod.run(scenario())
    assert before == []
    assert calls == ["watch:/scans", "resume"]
    assert card_db_install._installed_callbacks == []


def test_failed_card_db_install_keeps_scan_services_parked(scan_spies, monkeypatch):
    from app.services import card_db_install
    from app.services.scan_startup import warm_identifier_and_start

    calls, asyncio_mod = scan_spies

    def broken(url):
        raise RuntimeError("download failed")

    monkeypatch.setattr(card_db_install, "install", broken)

    async def scenario():
        await warm_identifier_and_start(False)
        await asyncio_mod.to_thread(card_db_install._run, "https://example.invalid/cards.db.zst")
        await asyncio_mod.sleep(0.05)

    asyncio_mod.run(scenario())
    assert calls == []
    assert len(card_db_install._installed_callbacks) == 1


def test_with_cards_warms_then_starts_watchers_and_resume(scan_spies):
    from app.services.scan_startup import warm_identifier_and_start

    calls, asyncio_mod = scan_spies
    asyncio_mod.run(warm_identifier_and_start(True))
    assert calls == ["warm", "watch:/scans", "resume"]


def test_data_dir_marker_is_written_once(tmp_path, monkeypatch):
    from app import config

    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "Card Lister")
    config.write_data_dir_marker()
    marker = tmp_path / "Card Lister" / "card-lister.json"
    assert json.loads(marker.read_text())["app"] == "Card Lister"
    marker.write_text('{"app": "Card Lister", "kept": true}')
    config.write_data_dir_marker()
    assert json.loads(marker.read_text())["kept"] is True


@pytest.fixture
def listing_setup(monkeypatch):
    from app.config import settings
    from app.services import listing_location

    for field in (
        "ebay_item_location",
        "ebay_item_postal_code",
        "ebay_fulfillment_policy_id",
        "ebay_payment_policy_id",
        "ebay_return_policy_id",
    ):
        monkeypatch.setattr(settings, field, "")
    state = {"saved": {}, "cached": {}}
    monkeypatch.setattr(listing_location, "_saved_settings", lambda: state["saved"])
    monkeypatch.setattr(listing_location, "_cached_listings", lambda: state["cached"])
    return state, settings


def _variation_xml(**kwargs) -> str:
    from app.services.ebay_trading_listings import build_add_fixed_price_item_xml

    return build_add_fixed_price_item_xml(
        title="Lot",
        category_id="183454",
        condition_id=4000,
        description_html="<p>x</p>",
        variations=[{"label": "100", "price": 9.95, "quantity": 1, "sku": "S1"}],
        variation_name="Lot Size",
        picture_urls=[],
        **kwargs,
    )


def test_publish_without_any_item_location_fails_clearly(listing_setup):
    from app.services.listing_location import ListingSetupError

    with pytest.raises(ListingSetupError, match="Settings → Listings"):
        _variation_xml()


def test_item_location_resolution_order(listing_setup):
    from app.services.listing_location import item_location

    state, settings = listing_setup
    state["cached"] = {
        "1": {"item_id": "1", "location": "Town A, ST", "postal_code": "11111"},
        "2": {"item_id": "2", "location": "Town B, ST", "postal_code": "22222"},
        "3": {"item_id": "3", "location": "Town B, ST", "postal_code": "22222"},
        "4": {"item_id": "4"},
    }
    assert item_location() == ("Town B, ST", "22222")
    state["saved"] = {"item_location": "Saved, ST", "item_postal_code": "33333"}
    assert item_location() == ("Saved, ST", "33333")
    settings.ebay_item_location = "Env, ST"
    settings.ebay_item_postal_code = "44444"
    assert item_location() == ("Env, ST", "44444")
    assert item_location("Arg, ST", "55555") == ("Arg, ST", "55555")


def test_xml_carries_resolved_location_and_skips_empty_elements(listing_setup):
    state, _ = listing_setup
    state["saved"] = {"item_postal_code": "33333"}
    xml = _variation_xml()
    assert "<PostalCode>33333</PostalCode>" in xml
    assert "<Location>" not in xml


def test_seller_profiles_resolution_order_and_error(listing_setup):
    from app.services.listing_location import ListingSetupError, seller_profiles

    state, settings = listing_setup
    with pytest.raises(ListingSetupError, match="Business Policies"):
        seller_profiles()
    full = {"fulfillment_id": "F1", "payment_id": "P1", "return_id": "R1"}
    state["cached"] = {
        "1": {"item_id": "1", "seller_profiles": full},
        "2": {"item_id": "2", "seller_profiles": full},
        "3": {"item_id": "3", "seller_profiles": {"fulfillment_id": "F2", "payment_id": "P2", "return_id": "R2"}},
        "4": {"item_id": "4", "seller_profiles": {"fulfillment_id": "F9"}},
    }
    assert seller_profiles() == full
    state["saved"] = {"fulfillment_policy_id": "SF", "payment_policy_id": "SP", "return_policy_id": "SR"}
    assert seller_profiles() == {"fulfillment_id": "SF", "payment_id": "SP", "return_id": "SR"}
    settings.ebay_fulfillment_policy_id = "EF"
    settings.ebay_payment_policy_id = "EP"
    settings.ebay_return_policy_id = "ER"
    assert seller_profiles() == {"fulfillment_id": "EF", "payment_id": "EP", "return_id": "ER"}


def test_seller_list_cache_keeps_location_and_policies():
    from xml.etree import ElementTree

    from app.services.ebay_inventory_cache.fetch import _build_get_seller_list_xml, _parse_seller_list_item
    from app.services.ebay_trading_xml import EBAY_XML_NS

    request = _build_get_seller_list_xml(1, "a", "b")
    for selector in ("Location", "PostalCode", "SellerProfiles"):
        assert f"<OutputSelector>{selector}</OutputSelector>" in request
    item = ElementTree.fromstring(
        f'<Item xmlns="{EBAY_XML_NS}"><ItemID>9</ItemID><Title>T</Title><Quantity>1</Quantity>'
        "<Location>Town, ST</Location><PostalCode>12345</PostalCode>"
        "<SellerProfiles><SellerShippingProfile><ShippingProfileID>F</ShippingProfileID></SellerShippingProfile>"
        "<SellerReturnProfile><ReturnProfileID>R</ReturnProfileID></SellerReturnProfile>"
        "<SellerPaymentProfile><PaymentProfileID>P</PaymentProfileID></SellerPaymentProfile></SellerProfiles></Item>"
    )
    [entry] = _parse_seller_list_item(item)
    assert entry["location"] == "Town, ST" and entry["postal_code"] == "12345"
    assert entry["seller_profiles"] == {"fulfillment_id": "F", "payment_id": "P", "return_id": "R"}
