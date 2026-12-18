from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

backend = Path(SPECPATH)

datas = [
    (str(backend / "app" / "assets"), "app/assets"),
    (str(backend / "app" / "services" / "identification" / "assets"), "app/services/identification/assets"),
]
shipped_resources = [
    "app/db/tcgplayer_skus.csv",
    "app/db/tcgplayer_skus_ja.csv",
    "data/back_wear_model.npz",
    "data/watermark_shape_model.npz",
    "data/back_wear_labels.json",
]
for relative in shipped_resources:
    path = backend / relative
    if not path.is_file():
        raise SystemExit(f"missing shipped resource: {relative}")
    datas.append((str(path), "resources"))
datas += collect_data_files("tzdata")

hiddenimports = (
    collect_submodules("app", filter=lambda name: ".tests" not in name)
    + collect_submodules("uvicorn")
    + ["zstandard", "tzdata", "pillow_heif", "imagehash", "cv2", "multipart", "python_multipart"]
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
