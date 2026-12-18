from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

backend = Path(SPECPATH)

datas = [
    (str(backend / "app" / "assets"), "app/assets"),
    (str(backend / "app" / "services" / "identification" / "assets"), "app/services/identification/assets"),
]
for pattern in ("app/db/*.csv", "data/*.npz", "data/*.json"):
    for path in sorted(backend.glob(pattern)):
        datas.append((str(path), "resources"))

hiddenimports = (
    collect_submodules("app", filter=lambda name: ".tests" not in name)
    + collect_submodules("uvicorn")
    + ["zstandard", "pillow_heif", "imagehash", "cv2", "multipart", "python_multipart"]
)

excludes = ["tkinter", "pytest", "_pytest", "IPython", "matplotlib", "tests", "setuptools", "pip"]

a = Analysis(
    [str(backend / "desktop_entry.py")],
    pathex=[str(backend)],
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="cardlister-backend",
    console=True,
    upx=False,
    codesign_identity=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    name="cardlister-backend",
    upx=False,
)
