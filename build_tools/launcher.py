"""
build_tools/launcher.py
-----------------------
PyInstaller entry point for BMS.  This module:
  1. Logs to %LOCALAPPDATA%\BMS\bms.log and shows Windows MessageBoxW on fatal errors.
  2. Enforces a single server instance via a named Windows mutex.
  3. Loads .env from the frozen _internal folder BEFORE importing the app.
  4. Patches mimetypes so a broken Windows registry cannot break CSS/JS serving.
  5. Adds /favicon.ico and /bms-icon.png routes and a title-rewriting after_request hook.
  6. Starts Waitress in a daemon thread (same parameters as app.py __main__).
  7. Opens the app in a dedicated Chrome (or Edge) --app window.
  8. Exits cleanly when the browser window closes.

IMPORTANT: Do NOT modify any source file.  This file only ADDS to the imported
           app object; it never touches app.py, core/*, routes/*, templates/*,
           static/* or requirements.txt.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import logging
import mimetypes
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request

# ---------------------------------------------------------------------------
# 0.  Resolve frozen paths
# ---------------------------------------------------------------------------
_FROZEN = getattr(sys, "frozen", False)
if _FROZEN:
    _BUNDLE = sys._MEIPASS
    _APP_DIR = os.path.dirname(sys.executable)
    if _BUNDLE not in sys.path:
        sys.path.insert(0, _BUNDLE)
else:
    _BUNDLE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    _APP_DIR = _BUNDLE

# ---------------------------------------------------------------------------
# 1.  Logging to %LOCALAPPDATA%\BMS\bms.log
# ---------------------------------------------------------------------------

_LOG_DIR = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "BMS")
os.makedirs(_LOG_DIR, exist_ok=True)
_LOG_FILE = os.path.join(_LOG_DIR, "bms.log")

logging.basicConfig(
    level=logging.DEBUG,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(_LOG_FILE, encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
log = logging.getLogger("BMS")

log.info("=" * 70)
log.info("BMS launcher starting")
log.info("Frozen: %s | Bundle: %s | App dir: %s", _FROZEN, _BUNDLE, _APP_DIR)

_CRITICAL_ASSETS = [
    os.path.join(_BUNDLE, "static", "Styles", "style.css"),
    os.path.join(_BUNDLE, "templates", "base.html"),
    os.path.join(_BUNDLE, "core", "schema.sql"),
    os.path.join(_BUNDLE, ".env"),
    os.path.join(_BUNDLE, "BMS.ico"),
    os.path.join(_BUNDLE, "BMS_logo.png"),
]
for _asset in _CRITICAL_ASSETS:
    log.info("Asset check %-60s  %s", _asset, "OK" if os.path.exists(_asset) else "MISSING")

# ---------------------------------------------------------------------------
# 2.  Windows helper: MessageBoxW
# ---------------------------------------------------------------------------
_MB_ICONERROR = 0x10
_MB_ICONWARNING = 0x30
_MB_OK = 0x0

def _msgbox(title, text, icon=0x10):
    try:
        ctypes.windll.user32.MessageBoxW(0, str(text), str(title), icon | _MB_OK)
    except Exception:
        pass

# ---------------------------------------------------------------------------
# 3.  Single-instance mutex
# ---------------------------------------------------------------------------
_MUTEX_NAME = "Global\\BMS_SingleInstance_Mutex_v1"
_ALREADY_RUNNING = False
_hMutex = None

try:
    _hMutex = ctypes.windll.kernel32.CreateMutexW(None, True, _MUTEX_NAME)
    _last_err = ctypes.windll.kernel32.GetLastError()
    _ALREADY_RUNNING = (_last_err == 183)
    log.info("Mutex acquired: already_running=%s", _ALREADY_RUNNING)
except Exception as exc:
    log.warning("Could not create mutex: %s", exc)

# ---------------------------------------------------------------------------
# 4.  Load .env BEFORE importing the app
# ---------------------------------------------------------------------------
_ENV_PATH = os.path.join(_BUNDLE, ".env")
log.info("Loading .env from: %s (exists=%s)", _ENV_PATH, os.path.exists(_ENV_PATH))

try:
    from dotenv import load_dotenv
    load_dotenv(_ENV_PATH, override=False)
    log.info(".env loaded via python-dotenv")
except Exception as _env_exc:
    log.warning("python-dotenv load failed: %s", _env_exc)
    if os.path.exists(_ENV_PATH):
        with open(_ENV_PATH, "r", encoding="utf-8") as _ef:
            for _line in _ef:
                _line = _line.strip()
                if _line and not _line.startswith("#") and "=" in _line:
                    _k, _, _v = _line.partition("=")
                    if _k.strip() not in os.environ:
                        os.environ[_k.strip()] = _v.strip()
        log.info(".env loaded via manual parse fallback")

# ---------------------------------------------------------------------------
# 5.  Patch mimetypes
# ---------------------------------------------------------------------------
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("application/json", ".json")
mimetypes.add_type("image/x-icon", ".ico")
mimetypes.add_type("image/png", ".png")
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("font/woff2", ".woff2")
mimetypes.add_type("font/woff", ".woff")
mimetypes.add_type("font/ttf", ".ttf")
log.info("mimetypes patched: text/css=%s", mimetypes.guess_type("x.css")[0])

# ---------------------------------------------------------------------------
# 6.  Import the Flask app and register branding before calling init_app()
# ---------------------------------------------------------------------------
try:
    from app import app, init_app
    log.info("app imported successfully")
except Exception as _app_import_exc:
    log.exception("FATAL: failed to import app")
    _msgbox("BMS - Startup Error", f"Failed to import application:\n\n{_app_import_exc}")
    sys.exit(1)

# ---------------------------------------------------------------------------
# 7.  Branding: favicon/icon routes + title-rewriting after_request hook
# ---------------------------------------------------------------------------
_ICO_PATH = os.path.join(_BUNDLE, "BMS.ico")
_PNG_PATH  = os.path.join(_BUNDLE, "BMS_logo.png")

from flask import request as _flask_request, send_file as _flask_send_file

@app.route("/favicon.ico")
def _favicon():
    return _flask_send_file(_ICO_PATH, mimetype="image/x-icon")

@app.route("/bms-icon.png")
def _bms_icon():
    return _flask_send_file(_PNG_PATH, mimetype="image/png")

_TITLE_RE = re.compile(rb"<title>[^<]*</title>", re.IGNORECASE)
_HEAD_RE  = re.compile(rb"</head>", re.IGNORECASE)
_ICON_TAGS = (
    b'<link rel="icon" type="image/png" href="/bms-icon.png">'
    b'<link rel="shortcut icon" href="/favicon.ico">'
)

@app.after_request
def _branding_hook(response):
    try:
        if (
            _flask_request.path == "/"
            and response.status_code == 200
            and "text/html" in response.content_type
            and not getattr(response, "direct_passthrough", False)
        ):
            data = response.get_data()
            data = _TITLE_RE.sub(b"<title>BMS</title>", data, count=1)
            data = _HEAD_RE.sub(_ICON_TAGS + b"</head>", data, count=1)
            response.set_data(data)
            response.headers["Content-Length"] = str(len(data))
    except Exception as _branding_exc:
        log.warning("Branding hook failed (non-fatal): %s", _branding_exc)
    return response

# ---------------------------------------------------------------------------
# 8.  Determine host/port
# ---------------------------------------------------------------------------
APP_HOST = os.environ.get("APP_HOST", "127.0.0.1")
APP_PORT = int(os.environ.get("APP_PORT", "5000"))
_BASE_URL = f"http://{APP_HOST}:{APP_PORT}/"
log.info("Server target: %s", _BASE_URL)

# ---------------------------------------------------------------------------
# 9.  Find Chrome / Edge
# ---------------------------------------------------------------------------
def _find_browser():
    import winreg
    chrome_candidates = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.join(os.environ.get("LOCALAPPDATA", ""), r"Google\Chrome\Application\chrome.exe"),
    ]
    edge_candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        os.path.join(os.environ.get("LOCALAPPDATA", ""), r"Microsoft\Edge\Application\msedge.exe"),
    ]
    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe"
        ) as k:
            chrome_candidates.insert(0, winreg.QueryValue(k, None))
    except Exception:
        pass
    for path in chrome_candidates:
        if path and os.path.isfile(path):
            log.info("Found Chrome at: %s", path)
            return path
    for path in edge_candidates:
        if path and os.path.isfile(path):
            log.info("Found Edge at: %s", path)
            return path
    log.warning("Neither Chrome nor Edge found")
    return None

_BROWSER_EXE = _find_browser()

# ---------------------------------------------------------------------------
# 10.  Start Waitress in daemon thread (first instance only)
# ---------------------------------------------------------------------------
def _start_server():
    log.info("Calling init_app() ...")
    try:
        init_app()
        log.info("init_app() completed")
    except Exception as _init_exc:
        log.exception("FATAL: init_app() raised")
        _msgbox(
            "BMS - Database Error",
            f"Application failed to initialise.\n\n"
            f"Ensure PostgreSQL is running and .env is correct.\n\n"
            f"Error:\n{_init_exc}"
        )
        os._exit(1)
    try:
        from waitress import serve
        log.info("Starting Waitress on %s:%s", APP_HOST, APP_PORT)
        serve(
            app,
            host=APP_HOST,
            port=APP_PORT,
            threads=8,
            max_request_body_size=20 * 1024 * 1024 * 1024,
            channel_timeout=3600,
        )
    except Exception as _serve_exc:
        log.exception("FATAL: Waitress serve() raised")
        _msgbox("BMS - Server Error", f"WSGI server crashed:\n\n{_serve_exc}")
        os._exit(1)

if not _ALREADY_RUNNING:
    _server_thread = threading.Thread(target=_start_server, daemon=True, name="waitress")
    _server_thread.start()

    log.info("Waiting up to 120 s for server ...")
    _deadline = time.time() + 120
    _server_ready = False
    while time.time() < _deadline:
        try:
            with urllib.request.urlopen(_BASE_URL, timeout=2) as _r:
                if _r.status < 600:
                    _server_ready = True
                    break
        except Exception:
            pass
        time.sleep(0.5)

    if not _server_ready:
        log.error("Server did not respond within 120 s")
        _msgbox(
            "BMS - Startup Timeout",
            f"The server did not start within 120 seconds.\n\n"
            f"Check:\n"
            f"  PostgreSQL on {os.environ.get('PGHOST','localhost')}:{os.environ.get('PGPORT','5432')}\n"
            f"  .env at {_ENV_PATH}\n\n"
            f"Log: {_LOG_FILE}"
        )
        os._exit(1)
    log.info("Server ready at %s", _BASE_URL)

# ---------------------------------------------------------------------------
# 11.  Open browser window
# ---------------------------------------------------------------------------
if _BROWSER_EXE is None:
    _msgbox(
        "BMS - Browser Not Found",
        "BMS requires Google Chrome or Microsoft Edge.\n"
        "Please install Chrome or Edge and try again."
    )
    os._exit(1)

_PROFILE_DIR = os.path.join(_LOG_DIR, "browser-profile")
os.makedirs(_PROFILE_DIR, exist_ok=True)

_browser_cmd = [
    _BROWSER_EXE,
    f"--app={_BASE_URL}",
    "--start-maximized",
    "--no-first-run",
    "--no-default-browser-check",
    f"--user-data-dir={_PROFILE_DIR}",
]
log.info("Launching browser: %s", _browser_cmd)

try:
    _browser_proc = subprocess.Popen(_browser_cmd)
    log.info("Browser PID: %s", _browser_proc.pid)
except Exception as _browser_exc:
    log.exception("Failed to launch browser")
    _msgbox("BMS - Browser Error", f"Could not open the app window:\n\n{_browser_exc}")
    os._exit(1)

# ---------------------------------------------------------------------------
# 12.  Wait for window close, then exit
# ---------------------------------------------------------------------------
log.info("Waiting for browser window to close ...")
_browser_proc.wait()
log.info("Browser closed (rc=%s). Shutting down.", _browser_proc.returncode)
logging.shutdown()
os._exit(0)
