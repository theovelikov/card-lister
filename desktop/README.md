# Card Lister desktop app

Electron shell that runs the Card Lister backend on `127.0.0.1` and shows the app in a window.

What it does on launch:

1. Takes the single-instance lock (a second launch focuses the open window).
2. On first launch, asks where to keep data (default `<Documents>/Card Lister`) and remembers the answer in
   `<userData>/config.json`.
3. Picks port 47615, or any free port when that one is taken.
4. Starts the backend with `CARDLISTER_DESKTOP=1`, `CARDLISTER_DATA_DIR`, `CARDLISTER_PORT`,
   `CARDLISTER_FRONTEND_DIR`, and `TESSERACT_CMD` / `TESSDATA_PREFIX` when the bundled Tesseract runs on this machine
   (otherwise the backend uses `tesseract` from `PATH`).
5. Shows a small loading window until `GET /api/health` answers, then opens the app.
6. Stops the backend on quit. The backend also exits by itself if the shell dies, because it watches its stdin pipe.

Backend output goes to `<userData>/logs/backend.log` (rotated at 5 MB to `backend.log.1`). The File menu has Open Data
Folder, Change Data Folder (restarts; nothing is moved), View Logs, Check for Updates and Quit. Update checks also run
once a day against the latest GitHub release and open the release page when a newer version exists.

`<userData>` is `~/Library/Application Support/Card Lister` on macOS, `%APPDATA%\Card Lister` on Windows and
`~/.config/Card Lister` on Linux.

## Run in development

Against a backend you already run (for example `python dev_server.py` plus `yarn dev`):

```bash
cd desktop
npm ci
CARDLISTER_BACKEND_URL=http://localhost:5173 npm start
```

Without `CARDLISTER_BACKEND_URL`, `npm start` spawns `backend/desktop_entry.py` with `backend/.venv` (override the
interpreter with `CARDLISTER_PYTHON`) and serves `frontend/dist`, so build the frontend first
(`cd frontend && VITE_LOCAL_DEV=true npm run build`).

## Build an installer

Everything below runs in CI on every `v*` tag (`.github/workflows/release.yml`). To build locally for the machine you are
on:

```bash
cd frontend && npm ci && VITE_LOCAL_DEV=true npm run build && cd ..
cd backend && python -m pip install -r requirements-desktop.txt && python -m PyInstaller --noconfirm cardlister-backend.spec && cd ..
bash desktop/scripts/bundle-tesseract.sh desktop/build/tesseract
bash desktop/scripts/smoke-backend.sh backend/dist/cardlister-backend "$PWD/desktop/build/tesseract"
cd desktop && npm ci && npx electron-builder --publish never
```

`bundle-tesseract.sh` needs Tesseract installed first: `apt install tesseract-ocr` (Linux),
`brew install tesseract dylibbundler` (macOS) or `choco install tesseract` (Windows, run from Git Bash). Skip it and the
app falls back to whatever `tesseract` is on `PATH`.

Outputs in `desktop/dist/`: `CardLister-mac-arm64.dmg`, `CardLister-mac-x64.dmg`, `CardLister-win-x64.exe`,
`CardLister-linux-x86_64.AppImage`.

## Opening an unsigned build

The builds are not signed with a paid certificate.

- **macOS:** open the DMG and drag Card Lister to Applications. The first time, macOS says it can't verify the app.
  Open System Settings → Privacy & Security, scroll to the Card Lister message and click **Open Anyway**, then confirm.
- **Windows:** SmartScreen may say "Windows protected your PC". Click **More info** → **Run anyway**.
- **Linux:** `chmod +x CardLister-linux-x86_64.AppImage` and run it. Some distros need `libfuse2` to mount AppImages.

## Icon

`build/icon.svg` is the source. `build/icon.png` (1024 px) and `src/icon.png` (256 px) are rendered from it;
electron-builder turns the PNG into `.icns` and `.ico` at build time.
