# PyInstaller spec for the Tauri desktop sidecar.
#
# Build from the repository root:
#   python -m PyInstaller --clean --noconfirm WDS_Desktop.spec
#       --distpath desktop/python-runtime/dist
#       --workpath build/pyinstaller-desktop
#
# This deliberately does not collect the legacy Streamlit application,
# Plotly, Matplotlib, or the CLI. WNTR's data/native libraries are retained
# at their package-relative paths because WNTR loads EPANET with ctypes and
# importlib.resources.

from pathlib import Path
import sys

from PyInstaller.utils.hooks import (
    collect_all,
    collect_data_files,
    collect_dynamic_libs,
    collect_submodules,
)

ROOT = Path(SPECPATH).resolve()
SRC = ROOT / "src"
sys.path.insert(0, str(SRC))
WORKER_SCRIPT = SRC / "wds_optimizer" / "plugin_sandbox" / "worker_main.py"

if not WORKER_SCRIPT.is_file():
    raise FileNotFoundError(f"Missing plugin worker entry point: {WORKER_SCRIPT}")

datas = collect_data_files("wntr")
datas.append((str(WORKER_SCRIPT), "wds_optimizer/plugin_sandbox"))

binaries = collect_dynamic_libs("wntr")

# pandas loads its Excel engine lazily; include openpyxl explicitly so
# workbook input continues to work in the frozen runtime.
openpyxl_datas, openpyxl_binaries, openpyxl_hidden = collect_all("openpyxl")
datas += openpyxl_datas
binaries += openpyxl_binaries

# WNTR imports wntr.gis.geospatial from its package initializer, and that
# module imports matplotlib during the ordinary "import wntr" path.
# Although matplotlib is an optional WDS reporting extra, it is therefore
# a runtime dependency of the currently supported WNTR import graph.
matplotlib_datas, matplotlib_binaries, matplotlib_hidden = collect_all("matplotlib")
datas += matplotlib_datas
binaries += matplotlib_binaries

hiddenimports = [
    "wds_optimizer.desktop_adapter",
    *openpyxl_hidden,
    *matplotlib_hidden,
]
for package in (
    "wntr.epanet",
    "wntr.sim",
    "wntr.network",
    "wds_optimizer.algorithms",
    "wds_optimizer.plugin_sandbox",
):
    hiddenimports.extend(collect_submodules(package))

a = Analysis(
    [str(ROOT / "desktop_launcher.py")],
    pathex=[str(SRC)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "streamlit",
        "plotly",
        "tkinter",
        "IPython",
        "jupyter",
        "pytest",
    ],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="wds-python-runtime",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="wds-python-runtime",
)
