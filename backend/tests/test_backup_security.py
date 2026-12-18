import io
import json
import sqlite3
import zipfile
from pathlib import Path

import pytest

from app.infrastructure.data_restore import apply_pending_restore, pending_dir
from app.services import backup

GOOD_MANIFEST = {"format": 1, "app_version": "1.0.0", "created_at": "2026-12-18T00:00:00+00:00"}


def _zip(entries: dict[str, bytes], manifest: bytes | None = None) -> io.BytesIO:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", manifest if manifest is not None else json.dumps(GOOD_MANIFEST))
        for name, content in entries.items():
            archive.writestr(name, content)
    buf.seek(0)
    return buf


def _data_dir(root: Path) -> Path:
    data = root / "data"
    data.mkdir()
    (data / "inventory.db").write_bytes(b"old")
    return data


def _inventory_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT, updated_at TEXT)")
    conn.execute("CREATE TABLE push_subscriptions (endpoint TEXT PRIMARY KEY, p256dh TEXT, auth TEXT)")
    conn.executemany(
        "INSERT INTO settings (key, value) VALUES (?, ?)",
        [
            ("web_push_vapid_private_key", "-----BEGIN PRIVATE KEY-----SECRETVAPID"),
            ("web_push_vapid_public_key", "PUBLICVAPID"),
            ("store_closing", json.dumps({"close_at": "2027-01-01T04:00:00+00:00"})),
            ("ebay_export_settings", "{}"),
        ],
    )
    conn.execute("INSERT INTO push_subscriptions VALUES ('https://push.example/1', 'p', 'PUSHAUTH')")
    conn.commit()
    conn.close()


def _settings(path: Path) -> dict[str, str]:
    conn = sqlite3.connect(path)
    try:
        return dict(conn.execute("SELECT key, value FROM settings").fetchall())
    finally:
        conn.close()


def _staged_files(pending: Path) -> list[str]:
    return sorted(p.relative_to(pending).as_posix() for p in pending.rglob("*") if p.is_file())


@pytest.mark.parametrize(
    "name",
    [
        "CardKingdom_Pricelist.PKL",
        "cardkingdom_pricelist.pkl.",
        "cardkingdom_pricelist.pkl ",
        "other.PiCkLe",
        "model.NPZ",
        "ＣＡＲＤＫＩＮＧＤＯＭ_ＰＲＩＣＥＬＩＳＴ.ＰＫＬ",
        "Card_Images/x.png",
        "RAW_CACHE/x.json",
        "EBAY_TOKENS_production.json",
        "ebay_tokens_sandbox.json",
        "Ebay_Keys.json",
        "Dev_Mode.json",
    ],
)
def test_restore_filter_ignores_case_and_normalization(tmp_path, name):
    data = _data_dir(tmp_path)
    pending = backup.stage_restore(_zip({name: b"payload", "uploads/scan.png": b"png"}), data)
    assert _staged_files(pending) == ["manifest.json", "uploads/scan.png"]


@pytest.mark.parametrize("name", ["uploads/.../x.png", "uploads/.. /x.png", "uploads/. /x.png"])
def test_restore_rejects_dot_only_path_parts(tmp_path, name):
    data = _data_dir(tmp_path)
    with pytest.raises(backup.RestoreError):
        backup.stage_restore(_zip({name: b"x"}), data)


def test_backup_leaves_out_ebay_credentials_and_push_secrets(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    _inventory_db(data / "inventory.db")
    (data / "ebay_tokens_production.json").write_text('{"refresh_token": "RT"}')
    (data / "ebay_tokens_sandbox.json").write_text('{"refresh_token": "RT"}')
    (data / "ebay_keys.json").write_text('{"client_secret": "S"}')
    (data / "dev_mode.json").write_text('{"enabled": true}')
    (data / "ebay_mode.json").write_text('{"use_sandbox": false}')
    buf = io.BytesIO()
    backup.write_backup(buf, data)

    archive = zipfile.ZipFile(buf)
    assert set(archive.namelist()) == {"manifest.json", "inventory.db", "ebay_mode.json"}
    raw = archive.read("inventory.db")
    assert b"SECRETVAPID" not in raw and b"PUSHAUTH" not in raw
    restored = tmp_path / "restored.db"
    restored.write_bytes(raw)
    assert set(_settings(restored)) == {"store_closing", "ebay_export_settings"}
    assert _settings(data / "inventory.db")["web_push_vapid_private_key"].endswith("SECRETVAPID")


def test_restore_clears_a_pending_store_closing_and_keeps_local_dev_mode(tmp_path):
    source = tmp_path / "source.db"
    _inventory_db(source)
    data = _data_dir(tmp_path)
    (data / "dev_mode.json").write_text('{"enabled": false}')
    archive = _zip({"inventory.db": source.read_bytes(), "dev_mode.json": b'{"enabled": true}'})
    backup.stage_restore(archive, data)
    apply_pending_restore(data)

    assert "store_closing" not in _settings(data / "inventory.db")
    assert "ebay_export_settings" in _settings(data / "inventory.db")
    assert json.loads((data / "dev_mode.json").read_text()) == {"enabled": False}


def test_restore_refuses_a_damaged_inventory_db(tmp_path):
    data = _data_dir(tmp_path)
    with pytest.raises(backup.RestoreError, match="damaged"):
        backup.stage_restore(_zip({"inventory.db": b"SQLite format 3\x00" + b"\xff" * 4000}), data)
    assert not pending_dir(data).exists()


def test_restore_rejects_an_oversized_manifest(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "MAX_MANIFEST_BYTES", 100)
    manifest = json.dumps({**GOOD_MANIFEST, "pad": "x" * 200}).encode()
    with pytest.raises(backup.RestoreError, match="too large"):
        backup.stage_restore(_zip({}, manifest=manifest), _data_dir(tmp_path))


def test_restore_rejects_too_many_entries(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "MAX_ENTRIES", 3)
    entries = {f"uploads/{i}.png": b"x" for i in range(3)}
    with pytest.raises(backup.RestoreError, match="more than 3 files"):
        backup.stage_restore(_zip(entries), _data_dir(tmp_path))


def test_restore_rejects_a_backup_that_expands_past_the_budget(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "MAX_TOTAL_BYTES", 1_000_000)
    data = _data_dir(tmp_path)
    bomb = _zip({"uploads/a.bin": b"\0" * 600_000, "uploads/b.bin": b"\0" * 600_000})
    assert len(bomb.getvalue()) < 10_000
    with pytest.raises(backup.RestoreError, match="expands to more than"):
        backup.stage_restore(bomb, data)
    assert not pending_dir(data).exists()
    assert not list(data.parent.glob(".data-restore-*"))


def test_restore_budget_is_enforced_while_copying(tmp_path):
    out = io.BytesIO()
    with pytest.raises(backup.RestoreError, match="expands to more than"):
        backup._copy_limited(io.BytesIO(b"\0" * 3 * 1024 * 1024), out, 0, 2 * 1024 * 1024 + 10)
    assert len(out.getvalue()) == 2 * 1024 * 1024


def test_restore_budget_keeps_disk_headroom(tmp_path, monkeypatch):
    monkeypatch.setattr(
        backup.shutil, "disk_usage", lambda path: type("U", (), {"free": backup.DISK_HEADROOM_BYTES + 5})()
    )
    assert backup._restore_budget(_data_dir(tmp_path)) == 5
