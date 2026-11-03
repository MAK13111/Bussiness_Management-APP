# build_tools/BMS.spec
# PyInstaller spec for BMS (onedir, windowed).
# Run with:  pyinstaller build_tools\BMS.spec  (from project root)
# Or simply double-click build_tools\build.bat

import sys, os
from PyInstaller.utils.hooks import collect_all, collect_submodules, collect_data_files

block_cipher = None

# ------------------------------------------------------------------
# Project root is the directory that contains this spec file's parent.
# The spec file lives in build_tools\, so two levels up = project root.
# ------------------------------------------------------------------
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(SPEC)))

# ------------------------------------------------------------------
# Collect all data + binaries for the heavy packages that PyInstaller
# misses when modules are imported lazily inside functions.
# ------------------------------------------------------------------
escpos_d,  escpos_b,  escpos_h  = collect_all("escpos")
rl_d,      rl_b,      rl_h      = collect_all("reportlab")
libusb_d,  libusb_b,  libusb_h  = collect_all("libusb_package")

# PIL is a dependency of python-escpos; include data so it can open capabilities.json
pil_d, pil_b, pil_h = collect_all("PIL")

# ------------------------------------------------------------------
# Build the datas list
# ------------------------------------------------------------------
datas = [
    # Application assets
    (os.path.join(ROOT, "static"),       "static"),
    (os.path.join(ROOT, "templates"),    "templates"),
    (os.path.join(ROOT, "core", "schema.sql"), "core"),
    (os.path.join(ROOT, "core", "fonts"), os.path.join("core", "fonts")),   # receipt fallback fonts
    # .env: core/env.py resolves to dirname(dirname(abspath(__file__)))
    # In a onedir frozen build __file__ for core/env.py is in _internal/core/
    # so dirname(dirname(...)) = _internal/  -- exactly where we put .env.
    (os.path.join(ROOT, ".env"),         "."),
    # Icons at bundle root for launcher.py to find
    (os.path.join(ROOT, "build_tools", "BMS.ico"),      "."),
    (os.path.join(ROOT, "build_tools", "BMS_logo.png"), "."),
]
datas += escpos_d + rl_d + libusb_d + pil_d

# ------------------------------------------------------------------
# Hidden imports
# ------------------------------------------------------------------
hiddenimports = [
    # App modules
    "app",
    "core", "core.env", "core.db", "core.schema", "core.auth",
    "core.thermal_printer", "core.barcode_pdf", "core.backup",
    "core.accounting", "core.calculations", "core.dashboard_cache",
    "core.reports_cache", "core.shared_helpers", "core.old_data_import",
    # Routes
    "routes", "routes.auth", "routes.purchases", "routes.sales",
    "routes.items", "routes.parties", "routes.department",
    "routes.reports", "routes.tally", "routes.dashboard",
    "routes.setting", "routes.legacy",
    # Third-party
    "waitress",
    "dotenv", "dotenv.main",
    "psycopg2", "psycopg2._psycopg", "psycopg2.extras", "psycopg2.extensions",
    "psycopg2.errors", "psycopg2.pool",
    "openpyxl",
    # Serial / USB
    "serial", "serial.tools", "serial.tools.list_ports",
    "serial.tools.list_ports_windows",
    "usb", "usb.core", "usb.util", "usb.backend",
    "usb.backend.libusb1", "usb.backend.libusb0",
    # escpos / reportlab / libusb (collected via collect_all above, but
    # hidden-import the roots too to force inclusion of __init__ modules)
    "escpos", "escpos.printer", "escpos.capabilities",
    "reportlab", "reportlab.graphics", "reportlab.graphics.barcode",
    "reportlab.graphics.barcode.code128",
    "reportlab.lib", "reportlab.lib.pagesizes", "reportlab.lib.units",
    "reportlab.pdfgen", "reportlab.pdfgen.canvas",
    "libusb_package",
    # Misc
    "flask", "werkzeug", "jinja2",
    "PIL", "PIL.Image",
    "ctypes", "ctypes.wintypes",
    "winreg",
    "mimetypes", "urllib.request",
]
hiddenimports += collect_submodules("escpos")
hiddenimports += collect_submodules("reportlab")
hiddenimports += collect_submodules("usb")
hiddenimports += collect_submodules("libusb_package")
hiddenimports += collect_submodules("serial")
hiddenimports += collect_submodules("core")
hiddenimports += collect_submodules("routes")
hiddenimports += collect_submodules("PIL")

# ------------------------------------------------------------------
# Binaries (libusb DLL etc. come from collect_all above)
# ------------------------------------------------------------------
binaries = escpos_b + rl_b + libusb_b + pil_b

# ------------------------------------------------------------------
# Analysis
# ------------------------------------------------------------------
a = Analysis(
    [os.path.join(ROOT, "build_tools", "launcher.py")],
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "numpy", "scipy", "pandas"],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="BMS",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,          # Set to False for final windowed build; True for debugging
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=os.path.join(ROOT, "build_tools", "BMS.ico"),
    version=os.path.join(ROOT, "build_tools", "BMS_version.txt") if os.path.exists(os.path.join(ROOT, "build_tools", "BMS_version.txt")) else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="BMS",
)
