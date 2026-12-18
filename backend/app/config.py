import json
import os
from pathlib import Path

from pydantic_settings import BaseSettings

from app.infrastructure.atomic_file import atomic_write_text
from app.infrastructure.data_restore import apply_pending_restore

APP_VERSION = os.environ.get("CARDLISTER_VERSION") or "1.0.0"

_BACKEND_DIR = Path(__file__).resolve().parent.parent
_REPO_DATA_DIR = _BACKEND_DIR / "data"
_REPO_DB_DIR = _BACKEND_DIR / "app" / "db"


def _env_dir(name: str) -> Path | None:
    value = os.environ.get(name, "").strip()
    return Path(value).expanduser().resolve() if value else None


DATA_DIR = _env_dir("CARDLISTER_DATA_DIR") or _REPO_DATA_DIR
RESOURCE_DIR = _env_dir("CARDLISTER_RESOURCE_DIR")
FRONTEND_DIR = _env_dir("CARDLISTER_FRONTEND_DIR") or _BACKEND_DIR.parent / "frontend" / "dist"
DESKTOP = os.environ.get("CARDLISTER_DESKTOP", "").strip() == "1"
SESSION_TOKEN = os.environ.get("CARDLISTER_SESSION_TOKEN", "").strip()

apply_pending_restore(DATA_DIR)


DATA_DIR_MARKER = "card-lister.json"


def write_data_dir_marker() -> None:
    marker = DATA_DIR / DATA_DIR_MARKER
    if marker.exists():
        return
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    atomic_write_text(marker, json.dumps({"app": "Card Lister", "created_by_version": APP_VERSION}))


def shipped_data_path(name: str) -> Path:
    override = DATA_DIR / name
    if override.exists():
        return override
    return (RESOURCE_DIR or _REPO_DATA_DIR) / name


def sku_catalog_path(filename: str) -> Path:
    override = DATA_DIR / filename
    if override.exists():
        return override
    return (RESOURCE_DIR or _REPO_DB_DIR) / filename


def writable_sku_catalog_path(filename: str) -> Path:
    if RESOURCE_DIR is None:
        return sku_catalog_path(filename)
    return DATA_DIR / filename


_MODE_FILE = DATA_DIR / "ebay_mode.json"


def _load_persisted_mode() -> bool:
    """Load the persisted sandbox/production preference, defaulting to True (sandbox)."""
    try:
        data = json.loads(_MODE_FILE.read_text())
        return data.get("use_sandbox", True)
    except (FileNotFoundError, json.JSONDecodeError, KeyError):
        return True


def save_ebay_mode(use_sandbox: bool) -> None:
    """Persist the sandbox/production mode choice to disk."""
    atomic_write_text(_MODE_FILE, json.dumps({"use_sandbox": use_sandbox}))


EBAY_KEYS_PATH = DATA_DIR / "ebay_keys.json"
_stored_ebay_keys: dict[str, str] | None = None


def stored_ebay_keys() -> dict[str, str]:
    global _stored_ebay_keys
    if _stored_ebay_keys is None:
        try:
            data = json.loads(EBAY_KEYS_PATH.read_text())
            _stored_ebay_keys = {k: str(data.get(k) or "") for k in ("client_id", "client_secret", "ru_name")}
        except (FileNotFoundError, json.JSONDecodeError, AttributeError):
            _stored_ebay_keys = {}
    return _stored_ebay_keys


def save_ebay_keys(client_id: str, client_secret: str | None, ru_name: str) -> None:
    global _stored_ebay_keys
    secret = stored_ebay_keys().get("client_secret", "") if client_secret is None else client_secret
    data = {"client_id": client_id, "client_secret": secret, "ru_name": ru_name}
    atomic_write_text(EBAY_KEYS_PATH, json.dumps(data), mode=0o600)
    _stored_ebay_keys = data


class Settings(BaseSettings):
    app_name: str = "Card Lister"
    debug: bool = False
    cors_origins: list[str] = ["http://localhost:5173", "http://localhost:3000"]

    # Tailscale phone access. The backend only ever binds loopback; `tailscale
    # serve` proxies the tailnet host into it, so a request arriving with the
    # tailnet Host must carry the identity headers Serve injects. Funnel
    # (public internet) traffic carries no identity, so it fails closed.
    # Leave tailnet_host blank to allow loopback only.
    tailnet_host: str = ""  # e.g. my-laptop.example-tailnet.ts.net
    tailnet_allowed_logins: list[str] = []  # empty = any tailnet identity

    # Production eBay credentials
    ebay_client_id: str = ""
    ebay_client_secret: str = ""

    # Sandbox eBay credentials
    ebay_sandbox_client_id: str = ""
    ebay_sandbox_client_secret: str = ""

    # RuName per environment
    ebay_ru_name: str = ""
    ebay_sandbox_ru_name: str = ""

    ebay_use_sandbox: bool = True

    # Read PSA's cert scans for the grader off psacard.com cert pages, in a hidden Chrome
    psa_web_lookups: bool | None = None

    vapid_subject: str = "https://github.com/theovelikov/card-lister"

    ebay_item_location: str = ""
    ebay_item_postal_code: str = ""
    ebay_fulfillment_policy_id: str = ""
    ebay_payment_policy_id: str = ""
    ebay_return_policy_id: str = ""

    price_cache_hours: int = 24

    # SaaS / multi-tenant settings
    local_dev: bool = True  # LOCAL_DEV env var, default True for backwards compat
    supabase_url: str = ""
    supabase_anon_key: str = ""
    supabase_jwt_secret: str = ""
    database_url: str = ""
    stripe_secret_key: str = ""
    stripe_webhook_secret: str = ""
    stripe_price_id: str = ""

    # File watcher (scanner integration)
    watcher_enabled: bool = False
    watcher_directory: str = ""
    watcher_debounce_seconds: float = 5.0
    watcher_mode: str = "front-back"
    watcher_language: str = "en"
    watcher_move_processed: bool = True
    watcher_image_extensions: str = ".jpg,.jpeg,.png,.tiff,.tif,.bmp,.heic,.heif"

    # Auto-rotate uploaded/watched scans upright at decode (EXIF + aspect + OSD)
    auto_orient_enabled: bool = True

    # Sets excluded from hash index (user-configurable, empty = use defaults)
    excluded_set_ids: list[str] = []

    # Card identification thresholds (tunable without code changes)
    identification_high_confidence_threshold: int = 4
    identification_medium_confidence_threshold: int = 10
    identification_ocr_fallback_threshold: float = 90.0
    identification_needs_review_threshold: float = 95.0
    identification_ocr_confidence_boost: float = 15.0
    identification_border_inset_threshold: float = 0.005
    identification_cross_strategy_weight: float = 0.15

    @property
    def active_client_id(self) -> str:
        if self.ebay_use_sandbox:
            return self.ebay_sandbox_client_id
        return self.ebay_client_id or stored_ebay_keys().get("client_id", "")

    @property
    def active_client_secret(self) -> str:
        if self.ebay_use_sandbox:
            return self.ebay_sandbox_client_secret
        return self.ebay_client_secret or stored_ebay_keys().get("client_secret", "")

    @property
    def active_ru_name(self) -> str:
        if self.ebay_use_sandbox:
            return self.ebay_sandbox_ru_name
        return self.ebay_ru_name or stored_ebay_keys().get("ru_name", "")

    model_config = {
        "env_file": ".env",
        "env_file_encoding": "utf-8",
        "validate_assignment": True,
        "extra": "ignore",
    }


settings = Settings()


def allowed_cors_origins() -> list[str]:
    return [] if DESKTOP else settings.cors_origins


def load_persisted_settings() -> None:
    """Apply persisted preferences (e.g. eBay sandbox mode). Call from app lifespan."""
    settings.ebay_use_sandbox = _load_persisted_mode()
