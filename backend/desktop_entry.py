import multiprocessing
import os
import sys
import threading
import time
from pathlib import Path


def _frozen_root() -> Path | None:
    meipass = getattr(sys, "_MEIPASS", None)
    if getattr(sys, "frozen", False) and meipass:
        return Path(meipass)
    return None


def _configure_environment() -> None:
    os.environ.setdefault("CARDLISTER_DESKTOP", "1")
    os.environ.setdefault("CARDLISTER_PORT", "47615")
    root = _frozen_root()
    if root is None:
        return
    os.environ.setdefault("CARDLISTER_RESOURCE_DIR", str(root / "resources"))
    bundled_frontend = Path(sys.executable).resolve().parent.parent / "frontend"
    if (bundled_frontend / "index.html").is_file():
        os.environ.setdefault("CARDLISTER_FRONTEND_DIR", str(bundled_frontend))


def _utf8_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace", line_buffering=True)


FORCED_EXIT_SECONDS = 20

_server = None


def _parent_gone() -> None:
    if _server is None:
        os._exit(0)
    from app.services.session_ingest import request_shutdown

    request_shutdown()
    _server.should_exit = True


def _exit_when_parent_closes_stdin() -> None:
    def watch() -> None:
        try:
            while sys.stdin.buffer.read(4096):
                pass
        except Exception:
            pass
        try:
            _parent_gone()
            time.sleep(FORCED_EXIT_SECONDS)
        finally:
            os._exit(0)

    threading.Thread(target=watch, name="parent-watch", daemon=True).start()


def main() -> None:
    _utf8_streams()
    _configure_environment()
    if os.environ.get("CARDLISTER_EXIT_WITH_PARENT") == "1":
        _exit_when_parent_closes_stdin()

    import uvicorn

    from app.main import app

    global _server
    _server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=int(os.environ["CARDLISTER_PORT"]),
            reload=False,
            workers=1,
            timeout_graceful_shutdown=5,
            log_level="info",
        )
    )
    _server.run()
    if not _server.started:
        sys.exit(3)


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
