import hashlib
import io
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
import requests
import zstandard
from fastapi.testclient import TestClient

from app import config
from app.infrastructure.data_restore import apply_pending_restore, pending_dir
from app.main import app
from app.routers import app_info
from app.services import backup, card_db_install, dev_mode

BACKEND_DIR = Path(__file__).resolve().parent.parent
REAL_HAS_CARDS = card_db_install.has_cards


@pytest.fixture
def client():
    return TestClient(app, raise_server_exceptions=False)


def _probe_paths(env: dict) -> dict:
    script = (
        "import json\n"
        "from app import config\n"
        "from app.db.database import DB_PATH\n"
        "from app.db.inventory_db.connection import INVENTORY_DB_PATH\n"
        "print(json.dumps({'data': str(config.DATA_DIR), 'cards': str(DB_PATH), 'inventory': str(INVENTORY_DB_PATH),"
        " 'model': str(config.shipped_data_path('back_wear_model.npz')),"
        " 'labels': str(config.shipped_data_path('finish_labels_box5_27.json')),"
        " 'sku': str(config.sku_catalog_path('tcgplayer_skus.csv')),"
        " 'frontend': str(config.FRONTEND_DIR), 'desktop': config.DESKTOP}))\n"
    )
    clean = {k: v for k, v in os.environ.items() if not k.startswith("CARDLISTER_")}
    result = subprocess.run(
        [sys.executable, "-c", script], cwd=BACKEND_DIR, env={**clean, **env}, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


def test_unset_env_keeps_repo_locations():
    paths = _probe_paths({})
    assert paths["data"] == str(BACKEND_DIR / "data")
    assert paths["cards"] == str(BACKEND_DIR / "data" / "cards.db")
    assert paths["model"] == str(BACKEND_DIR / "data" / "back_wear_model.npz")
    assert paths["sku"] == str(BACKEND_DIR / "app" / "db" / "tcgplayer_skus.csv")
    assert paths["frontend"] == str(BACKEND_DIR.parent / "frontend" / "dist")
    assert paths["desktop"] is False


def test_env_dirs_route_data_and_resources(tmp_path):
    data = tmp_path / "data"
    resources = tmp_path / "resources"
    data.mkdir()
    resources.mkdir()
    (data / "finish_labels_box5_27.json").write_text("[]")
    paths = _probe_paths(
        {
            "CARDLISTER_DATA_DIR": str(data),
            "CARDLISTER_RESOURCE_DIR": str(resources),
            "CARDLISTER_FRONTEND_DIR": str(tmp_path / "spa"),
            "CARDLISTER_DESKTOP": "1",
        }
    )
    assert paths["data"] == str(data)
    assert paths["cards"] == str(data / "cards.db")
    assert paths["inventory"] == str(data / "inventory.db")
    assert paths["model"] == str(resources / "back_wear_model.npz")
    assert paths["labels"] == str(data / "finish_labels_box5_27.json")
    assert paths["sku"] == str(resources / "tcgplayer_skus.csv")
    assert paths["frontend"] == str(tmp_path / "spa")
    assert paths["desktop"] is True


def test_health_and_info_shape(client):
    assert client.get("/api/health").json() == {"ok": True}
    info = client.get("/api/app/info").json()
    assert set(info) == {"version", "desktop", "dev_mode", "data_dir", "restore_error", "card_db", "tesseract", "ebay"}
    assert set(info["card_db"]) == {"installed", "card_count", "version", "size_bytes"}
    assert set(info["tesseract"]) == {"available", "version", "path"}
    assert set(info["ebay"]) == {"configured", "connected", "broker_available", "mode"}


def test_identify_refuses_without_card_db(client, monkeypatch):
    monkeypatch.setattr(card_db_install, "has_cards", lambda: False)
    resp = client.post("/api/identify/", files={"file": ("a.png", b"x", "image/png")})
    assert resp.status_code == 409
    assert "not installed" in resp.json()["detail"]


def _make_inventory_db(path: Path, rows: int) -> None:
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE inventory (id INTEGER PRIMARY KEY, card_name TEXT)")
    conn.executemany("INSERT INTO inventory (card_name) VALUES (?)", [("Pikachu",)] * rows)
    conn.commit()
    conn.close()


@pytest.fixture
def fresh_dev_mode(monkeypatch, tmp_path):
    monkeypatch.setattr(dev_mode, "STATE_PATH", tmp_path / "dev_mode.json")
    monkeypatch.setattr(dev_mode, "INVENTORY_DB_PATH", tmp_path / "inventory.db")
    monkeypatch.setattr(dev_mode, "PRODUCTION_CACHE_PATH", tmp_path / "ebay_inventory_cache_production.json")
    monkeypatch.setattr(dev_mode, "_persisted", None)
    return tmp_path


def test_new_install_starts_with_dev_mode_off(fresh_dev_mode):
    _make_inventory_db(fresh_dev_mode / "inventory.db", 0)
    assert dev_mode.migrate() is False
    assert json.loads((fresh_dev_mode / "dev_mode.json").read_text()) == {"enabled": False}


def test_install_with_inventory_rows_migrates_to_dev_mode_on(fresh_dev_mode):
    _make_inventory_db(fresh_dev_mode / "inventory.db", 3)
    assert dev_mode.migrate() is True
    assert dev_mode.is_enabled() is True


def test_install_with_production_cache_migrates_to_dev_mode_on(fresh_dev_mode):
    (fresh_dev_mode / "ebay_inventory_cache_production.json").write_text("{}")
    assert dev_mode.migrate() is True


def test_migration_runs_once_and_respects_the_saved_choice(fresh_dev_mode):
    _make_inventory_db(fresh_dev_mode / "inventory.db", 3)
    (fresh_dev_mode / "dev_mode.json").write_text(json.dumps({"enabled": False}))
    assert dev_mode.migrate() is False


def test_env_forces_dev_mode(fresh_dev_mode, monkeypatch):
    (fresh_dev_mode / "dev_mode.json").write_text(json.dumps({"enabled": False}))
    monkeypatch.setenv("CARDLISTER_DEV_MODE", "1")
    assert dev_mode.is_enabled() is True


GATED = [
    "/api/inventory/claims/shipcover",
    "/api/inventory/credits/status",
    "/api/inventory/store-closing",
    "/api/tcgplayer/shipping-run/active",
]


@pytest.mark.parametrize("path", GATED)
def test_gated_endpoints_404_until_dev_mode_is_on(client, fresh_dev_mode, monkeypatch, path):
    monkeypatch.setattr(dev_mode, "_persisted", False)
    assert client.get(path).status_code == 404
    assert client.put("/api/app/dev-mode", json={"enabled": True}).json() == {"enabled": True}
    assert client.get(path).status_code != 404
    assert client.get("/api/app/dev-mode").json() == {"enabled": True}


def test_restock_router_is_gated(client, fresh_dev_mode, monkeypatch):
    restock_paths = [r.path for r in app.routes if getattr(r, "path", "").startswith("/api/restock")]
    if not restock_paths:
        pytest.skip("restock router not present")
    get_path = next(
        r.path for r in app.routes if r.path.startswith("/api/restock") and "GET" in r.methods and "{" not in r.path
    )
    monkeypatch.setattr(dev_mode, "_persisted", False)
    assert client.get(get_path).status_code == 404


def test_app_boots_without_restock_modules(tmp_path):
    backend = tmp_path / "backend"
    shutil.copytree(BACKEND_DIR / "app", backend / "app", ignore=shutil.ignore_patterns("__pycache__", "*.csv"))
    (backend / "app" / "routers" / "restock.py").unlink(missing_ok=True)
    shutil.rmtree(backend / "app" / "services" / "restock", ignore_errors=True)
    script = (
        "from app.main import app\nprint(any(getattr(r, 'path', '').startswith('/api/restock') for r in app.routes))\n"
    )
    clean = {k: v for k, v in os.environ.items() if not k.startswith("CARDLISTER_")}
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=backend,
        env={**clean, "CARDLISTER_DATA_DIR": str(tmp_path / "data")},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().splitlines()[-1] == "False"


def _wal_db(path: Path, value: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA wal_autocheckpoint=0")
    conn.execute("CREATE TABLE t (v TEXT)")
    conn.execute("INSERT INTO t VALUES (?)", (value,))
    conn.commit()
    return conn


def _populated_data_dir(root: Path) -> Path:
    data = root / "data"
    (data / "uploads").mkdir(parents=True)
    (data / "card_images").mkdir()
    (data / "uploads" / "scan.png").write_bytes(b"png")
    (data / "card_images" / "cached.png").write_bytes(b"png")
    (data / "cards.db").write_bytes(b"cards")
    (data / "cards.db-wal").write_bytes(b"wal")
    (data / "backup.db.zst").write_bytes(b"zst")
    (data / "ebay_mode.json").write_text('{"use_sandbox": false}')
    return data


def test_backup_is_consistent_and_skips_card_db_and_caches(tmp_path):
    data = _populated_data_dir(tmp_path)
    conn = _wal_db(data / "inventory.db", "still-in-wal")
    try:
        buf = io.BytesIO()
        backup.write_backup(buf, data)
    finally:
        conn.close()
    with zipfile.ZipFile(buf) as archive:
        names = set(archive.namelist())
        manifest = json.loads(archive.read("manifest.json"))
        snapshot = tmp_path / "snapshot.db"
        snapshot.write_bytes(archive.read("inventory.db"))
    assert names == {"manifest.json", "inventory.db", "uploads/scan.png", "ebay_mode.json"}
    assert manifest["format"] == 1 and manifest["app_version"] == config.APP_VERSION and manifest["created_at"]
    assert sqlite3.connect(snapshot).execute("SELECT v FROM t").fetchone() == ("still-in-wal",)


def test_backup_endpoint_streams_a_named_file(client, tmp_path, monkeypatch):
    data = _populated_data_dir(tmp_path)
    monkeypatch.setattr(backup, "DATA_DIR", data)
    resp = client.get("/api/app/backup")
    assert resp.status_code == 200
    assert ".cardlister" in resp.headers["content-disposition"]
    assert "manifest.json" in zipfile.ZipFile(io.BytesIO(resp.content)).namelist()


def _zip(entries: dict[str, bytes], manifest: dict | None = None, symlink: str | None = None) -> io.BytesIO:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        if manifest is not None:
            archive.writestr("manifest.json", json.dumps(manifest))
        for name, content in entries.items():
            archive.writestr(name, content)
        if symlink:
            info = zipfile.ZipInfo(symlink)
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(info, "/etc/passwd")
    buf.seek(0)
    return buf


GOOD_MANIFEST = {"format": 1, "app_version": "1.0.0", "created_at": "2026-12-18T00:00:00+00:00"}


@pytest.mark.parametrize(
    "archive",
    [
        lambda: _zip({"../evil.txt": b"x"}, GOOD_MANIFEST),
        lambda: _zip({"/abs.txt": b"x"}, GOOD_MANIFEST),
        lambda: _zip({"uploads/..\\..\\evil.txt": b"x"}, GOOD_MANIFEST),
        lambda: _zip({}, GOOD_MANIFEST, symlink="uploads/link"),
        lambda: _zip({"inventory.db": b"x"}),
        lambda: _zip({"inventory.db": b"x"}, {"format": 2}),
        lambda: io.BytesIO(b"not a zip"),
    ],
)
def test_restore_rejects_unsafe_or_foreign_archives(tmp_path, archive):
    data = _populated_data_dir(tmp_path)
    with pytest.raises(backup.RestoreError):
        backup.stage_restore(archive(), data)
    assert not pending_dir(data).exists()
    assert not (tmp_path / "evil.txt").exists()


def test_restore_endpoint_returns_400_for_traversal(client, tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "DATA_DIR", _populated_data_dir(tmp_path))
    resp = client.post(
        "/api/app/restore",
        files={"file": ("b.cardlister", _zip({"../evil": b"x"}, GOOD_MANIFEST).read(), "application/zip")},
    )
    assert resp.status_code == 400
    assert resp.json()["detail"]


def test_restore_swaps_in_backup_and_keeps_old_data_aside(client, tmp_path, monkeypatch):
    data = _populated_data_dir(tmp_path)
    (data / "inventory.db").write_bytes(b"old inventory")
    monkeypatch.setattr(backup, "DATA_DIR", data)
    archive = _zip({"inventory.db": b"restored inventory", "uploads/restored.png": b"png"}, GOOD_MANIFEST)
    resp = client.post("/api/app/restore", files={"file": ("b.cardlister", archive.read(), "application/zip")})
    assert resp.json() == {"ok": True, "restart_required": True}
    assert (data / "inventory.db").read_bytes() == b"old inventory"

    aside = apply_pending_restore(data)

    assert aside is not None and aside.name.startswith("data-before-restore-")
    assert (aside / "inventory.db").read_bytes() == b"old inventory"
    assert (aside / "uploads" / "scan.png").exists()
    assert (data / "inventory.db").read_bytes() == b"restored inventory"
    assert (data / "uploads" / "restored.png").exists()
    assert not (data / "uploads" / "scan.png").exists()
    assert (data / "cards.db").read_bytes() == b"cards"
    assert (data / "card_images" / "cached.png").exists()
    assert not (data / "manifest.json").exists()
    assert not pending_dir(data).exists()


def _tiny_card_db(path: Path, monkeypatch) -> bytes:
    from app.db import database

    monkeypatch.setattr(database, "DB_PATH", path)
    database.init_db()
    with database.get_db() as conn:
        conn.execute(
            "INSERT INTO cards (id, name, number, set_id, set_name) VALUES ('sv1-1', 'Sprigatito', '1', 'sv1', 'SV')"
        )
    checkpoint = sqlite3.connect(path)
    checkpoint.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    checkpoint.close()
    return zstandard.ZstdCompressor().compress(path.read_bytes())


@pytest.fixture
def card_db_env(tmp_path, monkeypatch):
    from app.db import database
    from app.services.identification import CardIdentifier

    payload = _tiny_card_db(tmp_path / "source.db", monkeypatch)
    data = tmp_path / "data"
    data.mkdir()
    target = data / "cards.db"
    monkeypatch.setattr(database, "DB_PATH", target)
    database.init_db()
    monkeypatch.setattr(card_db_install, "DATA_DIR", data)
    monkeypatch.setattr(card_db_install, "has_cards", REAL_HAS_CARDS)
    rebuilds = []
    monkeypatch.setattr(CardIdentifier, "rebuild", classmethod(lambda cls: rebuilds.append(True)))
    served = {"payload": payload, "sha": hashlib.sha256(payload).hexdigest(), "fetched": []}

    def fetch_text(url):
        served["fetched"].append(url)
        return f"{served['sha']}  cards.db.zst\n"

    monkeypatch.setattr(card_db_install, "fetch_text", fetch_text)
    monkeypatch.setattr(card_db_install, "DEFAULT_SHA256", served["sha"])
    monkeypatch.setattr(card_db_install, "DEFAULT_SIZE", len(payload))
    monkeypatch.setattr(
        card_db_install,
        "open_stream",
        lambda url: (iter([served["payload"][:10], served["payload"][10:]]), len(served["payload"])),
    )
    monkeypatch.setattr(card_db_install, "_status", dict(card_db_install._status, state="idle"))
    return {"data": data, "target": target, "rebuilds": rebuilds, "served": served}


def test_card_db_install_happy_path(client, card_db_env):
    started = client.post("/api/app/card-db/install").json()
    assert started["state"] in {"downloading", "verifying", "installing", "done"}
    card_db_install.wait(10)
    status = client.get("/api/app/card-db/status").json()
    assert status == {
        "state": "done",
        "bytes_done": len(card_db_env["served"]["payload"]),
        "bytes_total": len(card_db_env["served"]["payload"]),
        "error": None,
    }
    info = card_db_install.installed_info()
    assert info["installed"] is True and info["card_count"] == 1 and info["version"] == "card-db-v1"
    assert card_db_env["rebuilds"] == [True]
    assert card_db_install.has_cards() is True
    assert card_db_env["served"]["fetched"] == []
    assert not any("installing" in p.name or "download" in p.name for p in card_db_env["data"].iterdir())


def _install_error(client) -> str | None:
    client.post("/api/app/card-db/install")
    card_db_install.wait(10)
    return client.get("/api/app/card-db/status").json()["error"]


def test_default_card_db_trusts_only_the_pinned_digest(client, card_db_env):
    tampered = card_db_env["served"]["payload"][:-1] + b"\0"
    card_db_env["served"]["payload"] = tampered
    card_db_env["served"]["sha"] = hashlib.sha256(tampered).hexdigest()
    assert "checksum" in _install_error(client)
    assert card_db_env["served"]["fetched"] == []
    assert card_db_install.has_cards() is False


def test_default_card_db_stops_downloading_past_the_pinned_size(client, card_db_env, monkeypatch):
    monkeypatch.setattr(card_db_install, "DEFAULT_SIZE", 10)
    assert "larger than expected" in _install_error(client)
    assert not any("download" in p.name for p in card_db_env["data"].iterdir())


def test_custom_card_db_url_uses_its_own_checksum_file(client, card_db_env, monkeypatch):
    monkeypatch.setenv("CARDLISTER_CARD_DB_URL", "https://mirror.example/cards.db.zst")
    monkeypatch.setattr(card_db_install, "DEFAULT_SHA256", "0" * 64)
    assert _install_error(client) is None
    assert card_db_env["served"]["fetched"] == ["https://mirror.example/cards.db.zst.sha256"]
    card_db_env["served"]["sha"] = "0" * 64
    assert "checksum" in _install_error(client)


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        (
            requests.ConnectionError("HTTPSConnectionPool(host='github.com', port=443): Max retries exceeded"),
            "internet",
        ),
        (requests.Timeout("Read timed out"), "internet"),
        (requests.HTTPError(response=type("R", (), {"status_code": 503})()), "error 503"),
    ],
)
def test_card_db_download_failures_read_as_plain_english(client, card_db_env, monkeypatch, failure, expected):
    def open_stream(url):
        raise failure

    monkeypatch.setattr(card_db_install, "open_stream", open_stream)
    error = _install_error(client)
    assert expected in error
    assert "HTTPSConnectionPool" not in error and "github.com" not in error


def test_card_db_install_rejects_checksum_mismatch(client, card_db_env, monkeypatch):
    monkeypatch.setattr(card_db_install, "DEFAULT_SHA256", "0" * 64)
    client.post("/api/app/card-db/install")
    card_db_install.wait(10)
    status = client.get("/api/app/card-db/status").json()
    assert status["state"] == "error"
    assert "checksum" in status["error"]
    assert card_db_install.installed_info()["installed"] is False
    assert card_db_env["rebuilds"] == []
    assert card_db_install.has_cards() is False
    assert not any("installing" in p.name or "download" in p.name for p in card_db_env["data"].iterdir())


@pytest.fixture
def ebay_keys_env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "EBAY_KEYS_PATH", tmp_path / "ebay_keys.json")
    monkeypatch.setattr(config, "_stored_ebay_keys", None)
    for field in ("ebay_client_id", "ebay_client_secret", "ebay_ru_name", "ebay_sandbox_client_id"):
        monkeypatch.setattr(config.settings, field, "")
    monkeypatch.setattr(config.settings, "ebay_use_sandbox", True)
    saved_modes = []
    monkeypatch.setattr(app_info, "save_ebay_mode", saved_modes.append)
    return {"path": tmp_path / "ebay_keys.json", "modes": saved_modes}


def test_ebay_keys_are_stored_privately_and_secret_never_returned(client, ebay_keys_env):
    assert client.get("/api/app/ebay-keys").json() == {
        "client_id": "",
        "has_secret": False,
        "ru_name": "",
        "source": "none",
    }
    resp = client.put(
        "/api/app/ebay-keys", json={"client_id": "App-PRD-1", "client_secret": "PRD-s3cret", "ru_name": "Ru-1"}
    )
    assert resp.json() == {"client_id": "App-PRD-1", "has_secret": True, "ru_name": "Ru-1", "source": "settings"}
    assert "PRD-s3cret" not in resp.text
    assert "PRD-s3cret" not in client.get("/api/app/ebay-keys").text
    if os.name != "nt":
        assert stat.S_IMODE(ebay_keys_env["path"].stat().st_mode) == 0o600
    assert ebay_keys_env["modes"] == [False]
    assert config.settings.active_client_secret == "PRD-s3cret"
    assert config.settings.active_ru_name == "Ru-1"

    client.put("/api/app/ebay-keys", json={"client_id": "App-PRD-2", "client_secret": None, "ru_name": "Ru-2"})
    assert config.settings.active_client_id == "App-PRD-2"
    assert config.settings.active_client_secret == "PRD-s3cret"


def test_env_ebay_keys_win_over_stored(client, ebay_keys_env, monkeypatch):
    client.put("/api/app/ebay-keys", json={"client_id": "stored", "client_secret": "s", "ru_name": "r"})
    monkeypatch.setattr(config.settings, "ebay_client_id", "from-env")
    body = client.get("/api/app/ebay-keys").json()
    assert body["client_id"] == "from-env" and body["source"] == "env"
    assert config.settings.active_client_id == "from-env"


def test_oauth_callback_redirects_to_own_origin_on_desktop(client, monkeypatch):
    from app.routers import auth

    async def fake_exchange(code):
        return None

    monkeypatch.setattr(auth, "DESKTOP", True)
    monkeypatch.setattr(auth, "exchange_code_for_tokens", fake_exchange)
    state = auth.ebay_broker.new_state()
    resp = client.get("/api/auth/ebay/callback", params={"code": "abc", "state": state}, follow_redirects=False)
    assert resp.status_code == 302
    assert resp.headers["location"] == "http://testserver/settings/ebay?ebay_connected=true"
