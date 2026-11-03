"""
Settings > "Import Old Data"

Overwrites the `old_data` table with the contents of an uploaded .xlsx file,
and lets the user change the barcode counter (`last_barcode`).

Import flow (each step is reported back to the UI):

    1. the workbook must contain exactly ONE sheet
    2. every expected column name must be present (exact names)
    3. no extra columns are allowed
    4. the existing old_data table is backed up into the backups/ folder
    5. the file is validated row by row (types + unique values) and, only if
       everything is valid, written to old_data in ONE transaction
    6. if anything fails once the database phase has started, the backup is
       restored automatically

Safety notes
------------
* Steps 1-3 and the row validation in step 5 happen BEFORE the database is
  touched, so a bad file never changes any data.
* The write itself is a single transaction (delete + insert + flag update).
  If any row is rejected by Postgres, the whole transaction rolls back and the
  table is exactly what it was.  The backup restore (step 6) is an extra
  safety net on top of that.
* app_state.old_data_exact_imported is set to TRUE in the same transaction so
  the startup auto-importer (core/schema.py: import_old_data_if_needed) never
  re-imports Old_Data/old_purchase_data.xlsx over the data imported here.
"""
import csv
import difflib
import math
import os
import re
import threading
from datetime import datetime
from decimal import Decimal

import psycopg2
import psycopg2.errors
import psycopg2.extensions
import psycopg2.extras

from core.db import DATABASE_URL, PG_CONFIG, get_conn

# ── Expected xlsx layout ────────────────────────────────────────────────────
# (xlsx header, old_data column, kind, required)
# Column ORDER in the xlsx does not matter; the NAMES must match exactly.
COLUMNS = [
    ("Uniqee_ID",        "uniqee_id", "bigint",   True),
    ("ItemCode",         "item_code", "text",     True),
    ("Barcode",          "barcode",   "bigint",   False),
    ("Size",             "size",      "text",     False),
    ("Purchase MRP",     "buy_mrp",   "numeric",  False),
    ("Sale MRP",         "sell_mrp",  "numeric",  False),
    ("Remaining Pieces", "remaining", "numeric",  False),
    ("Sold Pieces",      "sold",      "numeric",  False),
    ("Is_return",        "is_return", "smallint", False),
]
EXPECTED_HEADERS = [c[0] for c in COLUMNS]
DB_COLUMNS = [c[1] for c in COLUMNS]

_BIGINT_MIN, _BIGINT_MAX = -(2 ** 63), 2 ** 63 - 1
_SMALLINT_MIN, _SMALLINT_MAX = -(2 ** 15), 2 ** 15 - 1
_NUMERIC_LIMIT = Decimal("9999999999999999.99")      # NUMERIC(18,2)
LAST_BARCODE_MAX = 999_999_999_999                    # 12 digits
DEFAULT_LAST_BARCODE = 17999                          # same default as the rest of the app

STEP_DEFS = [
    ("sheet",   "Check the file has only one sheet"),
    ("columns", "Check column names match old_data"),
    ("extra",   "Check for extra columns"),
    ("backup",  "Back up the existing old_data table"),
    ("import",  "Import the file (overwrite old_data)"),
    ("restore", "Restore the backup if the import failed"),
]

_import_lock = threading.Lock()   # only one overwrite at a time


# ── Errors ──────────────────────────────────────────────────────────────────

class StepFailed(Exception):
    """A named step failed. `db_phase` is True once the database write began."""

    def __init__(self, step, message, db_phase=False):
        super().__init__(message)
        self.step = step
        self.message = message
        self.db_phase = db_phase


class CellError(Exception):
    pass


class LastBarcodeError(Exception):
    """Hard validation failure (HTTP 400)."""


class LastBarcodeNeedsConfirm(Exception):
    """Soft warning: allowed, but only if the user explicitly confirms (HTTP 409)."""


# ── Small helpers ───────────────────────────────────────────────────────────

def _connect():
    """A dedicated raw psycopg2 connection (not from the app pool)."""
    if DATABASE_URL:
        return psycopg2.connect(DATABASE_URL)
    return psycopg2.connect(**PG_CONFIG)


def _short(value, n=40):
    s = str(value)
    return s if len(s) <= n else s[: n - 1] + "…"


def _col_letter(idx0):
    from openpyxl.utils import get_column_letter
    return get_column_letter(idx0 + 1)


def _is_blank(v):
    return v is None or (isinstance(v, str) and v.strip() == "")


_NUM_RE = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)$")


def _to_decimal(v):
    if isinstance(v, bool):
        raise CellError("expected a number but found TRUE/FALSE")
    if isinstance(v, int):
        return Decimal(v)
    if isinstance(v, float):
        if not math.isfinite(v):
            raise CellError("expected a finite number")
        return Decimal(repr(v))
    if isinstance(v, Decimal):
        return v
    if isinstance(v, str):
        s = v.strip()
        if not _NUM_RE.match(s):
            raise CellError("expected a number but found text '%s'" % _short(s))
        return Decimal(s)
    raise CellError("expected a number but found a %s value ('%s')" % (type(v).__name__, _short(v)))


def _to_int(v, lo, hi):
    d = _to_decimal(v)
    if d != d.to_integral_value():
        raise CellError("expected a whole number but found '%s'" % _short(v))
    i = int(d)
    if i < lo or i > hi:
        raise CellError("number '%s' is out of range" % _short(v))
    return i


def _to_numeric(v):
    d = _to_decimal(v)
    if abs(d) > _NUMERIC_LIMIT:
        raise CellError("number '%s' is too large" % _short(v))
    return d


def _to_text(v):
    if isinstance(v, bool):
        raise CellError("expected text but found TRUE/FALSE")
    if isinstance(v, str):
        return v.strip()
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if not math.isfinite(v):
            raise CellError("expected text but found an invalid number")
        return str(int(v)) if v == int(v) else repr(v)
    raise CellError("expected text but found a %s value ('%s')" % (type(v).__name__, _short(v)))


def _convert(kind, value):
    if kind == "bigint":
        return _to_int(value, _BIGINT_MIN, _BIGINT_MAX)
    if kind == "smallint":
        return _to_int(value, _SMALLINT_MIN, _SMALLINT_MAX)
    if kind == "numeric":
        return _to_numeric(value)
    return _to_text(value)


def _new_result():
    return {
        "ok": False,
        "message": "",
        "steps": [{"id": sid, "label": label, "status": "pending", "detail": ""}
                  for sid, label in STEP_DEFS],
        "backup_file": None,
        "backup_xlsx_file": None,
        "rows_before": None,
        "rows_imported": 0,
        "restored": False,
        "warnings": [],
    }


def _set_step(result, step_id, status, detail=""):
    for s in result["steps"]:
        if s["id"] == step_id:
            s["status"] = status
            s["detail"] = detail
            return


# ── Steps 1-3: workbook structure ───────────────────────────────────────────

def _check_structure(wb, result):
    """Returns (worksheet, {header: column_index}). Raises StepFailed."""
    # 1) exactly one sheet
    names = list(wb.sheetnames)
    if len(names) != 1:
        raise StepFailed(
            "sheet",
            "The file has %d sheets (%s). It must contain exactly one sheet."
            % (len(names), ", ".join("'%s'" % n for n in names) or "none"),
        )
    if not wb.worksheets:
        raise StepFailed("sheet", "The only sheet in the file is not a data sheet (it is a chart sheet).")
    ws = wb.worksheets[0]
    _set_step(result, "sheet", "ok", "Sheet: '%s'" % ws.title)

    # Some writers record a wrong used-range; recompute it so rows aren't missed.
    try:
        ws.reset_dimensions()
    except Exception:
        pass

    first = next(ws.iter_rows(min_row=1, max_row=1, values_only=True), None)
    raw = list(first) if first else []
    while raw and _is_blank(raw[-1]):
        raw.pop()
    if not raw:
        raise StepFailed("columns", "The first row is empty. Row 1 must contain the column names.")

    # 2) column names
    headers = []
    for i, h in enumerate(raw):
        if _is_blank(h):
            raise StepFailed(
                "columns",
                "Column %s in the header row has no name. Every column needs one of these names: %s."
                % (_col_letter(i), ", ".join(EXPECTED_HEADERS)),
            )
        headers.append(str(h).strip())

    seen, dups = set(), []
    for h in headers:
        if h in seen and h not in dups:
            dups.append(h)
        seen.add(h)
    if dups:
        raise StepFailed("columns", "These column names appear more than once: %s." % ", ".join(dups))

    missing = [h for h in EXPECTED_HEADERS if h not in headers]
    unexpected = [h for h in headers if h not in EXPECTED_HEADERS]
    if missing:
        msg = "Missing column(s): %s." % ", ".join(missing)
        hints = []
        for u in unexpected:
            close = difflib.get_close_matches(u, missing, n=1, cutoff=0.6)
            if close:
                hints.append("'%s' should be named '%s'" % (u, close[0]))
        if hints:
            msg += " Possible typo(s): " + "; ".join(hints) + "."
        elif unexpected:
            msg += " Unrecognised column(s) in the file: %s." % ", ".join(unexpected)
        msg += " Names must match exactly: %s." % ", ".join(EXPECTED_HEADERS)
        raise StepFailed("columns", msg)
    _set_step(result, "columns", "ok", "All %d column names match." % len(EXPECTED_HEADERS))

    # 3) extra columns
    if unexpected:
        raise StepFailed(
            "extra",
            "The file has extra column(s) that old_data does not have: %s. Remove them and try again."
            % ", ".join(unexpected),
        )
    _set_step(result, "extra", "ok", "No extra columns.")

    return ws, {h: headers.index(h) for h in EXPECTED_HEADERS}, len(headers)


# ── Step 4: backup ──────────────────────────────────────────────────────────

def _old_data_columns(cur):
    cur.execute(
        """
        SELECT column_name FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'old_data'
        ORDER BY ordinal_position
        """
    )
    return [r[0] for r in cur.fetchall()]


def _write_backup_xlsx(cur, dest):
    """Human-friendly copy of old_data in EXACTLY the import format, so it can be
    uploaded again through 'Overwrite Data' to roll back manually later."""
    import openpyxl
    from openpyxl.cell import WriteOnlyCell
    wb = openpyxl.Workbook(write_only=True)
    ws = wb.create_sheet("old_data")
    ws.append(EXPECTED_HEADERS)
    cur.execute("SELECT %s FROM old_data ORDER BY id" % ", ".join(DB_COLUMNS))
    for row in cur:
        out = []
        for v in row:
            if isinstance(v, str) and v.startswith("="):
                c = WriteOnlyCell(ws, value=v)      # keep text that starts with '=' as text, not a formula
                c.data_type = "s"
                v = c
            out.append(v)
        ws.append(out)
    wb.save(dest)


def backup_old_data(backup_dir):
    """Back up old_data into `backup_dir`:
      * old_data_backup_<ts>.csv  - lossless (ALL columns incl. id/imported_at);
                                    used by the automatic restore
      * old_data_backup_<ts>.xlsx - same rows in the import format; can be
                                    re-imported through this tab
    Returns (csv_path, row_count, xlsx_path). Raises on any failure."""
    os.makedirs(backup_dir, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = os.path.join(backup_dir, "old_data_backup_%s.csv" % ts)
    part = path + ".part"
    xlsx_path = os.path.join(backup_dir, "old_data_backup_%s.xlsx" % ts)
    xlsx_part = xlsx_path + ".part"

    conn = _connect()
    try:
        conn.set_session(isolation_level="REPEATABLE READ", readonly=True)
        cur = conn.cursor()
        cols = _old_data_columns(cur)
        if not cols:
            raise RuntimeError("The old_data table does not exist.")
        col_sql = ", ".join(psycopg2.extensions.quote_ident(c, cur) for c in cols)
        cur.execute("SELECT COUNT(*) FROM old_data")
        expected_rows = cur.fetchone()[0]
        sql = "COPY (SELECT %s FROM old_data ORDER BY id) TO STDOUT WITH (FORMAT csv, HEADER true)" % col_sql
        with open(part, "w", encoding="utf-8", newline="") as fh:
            cur.copy_expert(sql, fh)
        rows = cur.rowcount
        if rows != expected_rows:
            raise RuntimeError("Backup row count mismatch (%s written, %s expected)." % (rows, expected_rows))
        _write_backup_xlsx(cur, xlsx_part)      # same snapshot as the CSV
    except BaseException:
        for f in (part, xlsx_part):
            try:
                if os.path.exists(f):
                    os.remove(f)
            except OSError:
                pass
        raise
    finally:
        conn.close()

    os.replace(part, path)          # only COMPLETE files get their final names
    os.replace(xlsx_part, xlsx_path)
    return path, rows, xlsx_path


def restore_old_data(backup_path):
    """Replace old_data with the rows stored in a backup made by backup_old_data().
    One transaction: all-or-nothing. Returns the number of rows restored."""
    with open(backup_path, "r", encoding="utf-8", newline="") as fh:
        header = next(csv.reader(fh), None)
    if not header:
        raise RuntimeError("Backup file is empty or unreadable: %s" % backup_path)

    conn = _connect()
    try:
        conn.autocommit = False
        cur = conn.cursor()
        cur.execute("SET LOCAL lock_timeout = '60s'")
        cur.execute("SET LOCAL statement_timeout = 0")
        db_cols = set(_old_data_columns(cur))
        unknown = [c for c in header if c not in db_cols]
        if unknown:
            raise RuntimeError("Backup has columns the table no longer has: %s" % ", ".join(unknown))

        cur.execute("DELETE FROM old_data")
        col_sql = ", ".join(psycopg2.extensions.quote_ident(c, cur) for c in header)
        sql = "COPY old_data (%s) FROM STDIN WITH (FORMAT csv, HEADER true)" % col_sql
        with open(backup_path, "r", encoding="utf-8", newline="") as src:
            cur.copy_expert(sql, src)
        restored = max(cur.rowcount, 0)

        # Keep the id sequence ahead of every restored id (never moves it backwards).
        cur.execute("SELECT pg_get_serial_sequence('old_data', 'id')")
        seq = cur.fetchone()[0]
        if seq:
            cur.execute("SELECT COALESCE(MAX(id), 0) FROM old_data")
            max_id = cur.fetchone()[0]
            cur.execute("SELECT last_value FROM %s" % seq)   # `seq` comes from Postgres, already quoted
            last_value = cur.fetchone()[0]
            cur.execute("SELECT setval(%s, %s, true)", (seq, max(max_id, last_value, 1)))
        conn.commit()
        return restored
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


# ── Step 5: validate rows, then write ───────────────────────────────────────

def _parse_rows(ws, col_index, n_headers):
    """Validate every data row. Returns a list of tuples in DB_COLUMNS order.

    * A wrong type / missing required value stops immediately (first error).
    * Duplicate Uniqee_ID values are collected over the whole file and
      reported together (so one run shows all of them, not just the first).
    * Duplicate Barcode values are allowed.
    * Fully blank rows are skipped.
    """
    rows = []
    seen = {"uniqee_id": {}}       # value -> first row number
    dups = {"uniqee_id": []}       # (value, first_row, this_row)
    header_of = {c[1]: c[0] for c in COLUMNS}

    for row_no, cells in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
        cells = list(cells)
        if all(_is_blank(c) for c in cells):
            continue

        # Data sitting in a column that has no header = an extra column.
        for j in range(n_headers, len(cells)):
            if not _is_blank(cells[j]):
                raise StepFailed(
                    "extra",
                    "Row %d has data in column %s, which has no column name. "
                    "The file has an extra column; remove it and try again." % (row_no, _col_letter(j)),
                )

        out = []
        for header, db_col, kind, required in COLUMNS:
            idx = col_index[header]
            raw = cells[idx] if idx < len(cells) else None
            if _is_blank(raw):
                if required:
                    raise StepFailed(
                        "import",
                        "Row %d, column %s ('%s'): a value is required." % (row_no, _col_letter(idx), header),
                    )
                if db_col == "barcode":
                    out.append(None)
                elif kind == "text":
                    out.append("")
                else:
                    out.append(0)          # blank number -> 0 (same as the column default)
                continue
            try:
                value = _convert(kind, raw)
            except CellError as e:
                raise StepFailed(
                    "import",
                    "Row %d, column %s ('%s'): %s." % (row_no, _col_letter(idx), header, e),
                )
            if db_col == "item_code" and value == "":
                raise StepFailed(
                    "import",
                    "Row %d, column %s ('%s'): a value is required." % (row_no, _col_letter(idx), header),
                )
            out.append(value)

        for key in ("uniqee_id",):
            val = out[DB_COLUMNS.index(key)]
            if val is None:
                continue
            if val in seen[key]:
                dups[key].append((val, seen[key][val], row_no))
            else:
                seen[key][val] = row_no
        rows.append(tuple(out))

    problems = []
    for key in ("uniqee_id",):
        if dups[key]:
            distinct = len({d[0] for d in dups[key]})
            examples = "; ".join(
                "%s (rows %d and %d)" % (v, first, this) for v, first, this in dups[key][:5]
            )
            more = "; and more" if len(dups[key]) > 5 else ""
            problems.append(
                "%d duplicate %s value(s) found (%d extra row(s)), e.g. %s%s"
                % (distinct, header_of[key], len(dups[key]), examples, more)
            )
    if problems:
        raise StepFailed(
            "import",
            "Values in these columns must be unique. " + ". ".join(problems) + ". Fix the file and try again.",
        )
    if not rows:
        raise StepFailed("import", "The file has a header row but no data rows.")
    return rows


def _write_rows(rows):
    """Replace old_data with `rows` in ONE transaction. Raises on any error
    (the transaction is rolled back, leaving the table untouched)."""
    conn = _connect()
    try:
        conn.autocommit = False
        cur = conn.cursor()
        cur.execute("SET LOCAL lock_timeout = '60s'")
        cur.execute("SET LOCAL statement_timeout = 0")
        cur.execute("DELETE FROM old_data")
        sql = "INSERT INTO old_data (%s) VALUES %%s" % ", ".join(DB_COLUMNS)
        batch = 2000
        for i in range(0, len(rows), batch):
            chunk = rows[i:i + batch]
            psycopg2.extras.execute_values(cur, sql, chunk, page_size=len(chunk))
        # Stop the startup auto-importer from ever overwriting this data.
        cur.execute(
            "UPDATE app_state SET old_data_imported = TRUE, old_data_exact_imported = TRUE WHERE id = 1"
        )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def _friendly_db_error(e):
    if isinstance(e, psycopg2.errors.UniqueViolation):
        detail = getattr(getattr(e, "diag", None), "message_detail", None)
        return "The database rejected a duplicate value%s." % ((": " + detail) if detail else "")
    if isinstance(e, psycopg2.errors.LockNotAvailable):
        return "The old_data table is busy (another operation is using it). Try again in a minute."
    text = str(e).strip().splitlines()[0] if str(e).strip() else e.__class__.__name__
    return "Database error: %s" % text


# ── Orchestrator ────────────────────────────────────────────────────────────

def run_import(xlsx_path, backup_dir):
    """Run the whole flow. Never raises; returns the result dict for the UI."""
    result = _new_result()

    if not _import_lock.acquire(blocking=False):
        result["message"] = "Another Old Data import is already running. Please wait for it to finish."
        return result

    wb = None
    try:
        try:
            import openpyxl
        except ImportError:
            _set_step(result, "sheet", "failed", "openpyxl is not installed on the server.")
            result["message"] = "openpyxl is not installed. Run: pip install openpyxl"
            return result

        # Steps 1-3 (+ opening the file)
        try:
            try:
                wb = openpyxl.load_workbook(xlsx_path, read_only=True, data_only=True)
            except Exception:
                raise StepFailed("sheet", "This is not a valid .xlsx file (it could not be opened).")
            ws, col_index, n_headers = _check_structure(wb, result)
        except StepFailed as e:
            _fail(result, e)
            return result

        # Step 4: backup
        try:
            backup_path, rows_before, backup_xlsx = backup_old_data(backup_dir)
        except Exception as e:
            _set_step(result, "backup", "failed", "Could not back up old_data: %s" % e)
            _skip_pending(result)
            result["message"] = "Backup could not be created, so the import was not started. Your data is unchanged."
            return result
        result["backup_file"] = os.path.basename(backup_path)
        result["backup_xlsx_file"] = os.path.basename(backup_xlsx)
        result["rows_before"] = rows_before
        _set_step(result, "backup", "ok",
                  "%d row(s) saved to %s/%s (and a re-importable %s)"
                  % (rows_before, os.path.basename(os.path.normpath(backup_dir)),
                     result["backup_file"], result["backup_xlsx_file"]))

        # Step 5: validate everything first (no DB changes), then write.
        try:
            rows = _parse_rows(ws, col_index, n_headers)
        except StepFailed as e:
            _fail(result, e, untouched=True)
            return result
        finally:
            try:
                wb.close()
            except Exception:
                pass
            wb = None

        try:
            _write_rows(rows)
        except Exception as e:
            msg = _friendly_db_error(e).rstrip(".") + "."
            _set_step(result, "import", "failed", msg)
            # Step 6: restore from the backup.
            try:
                restored = restore_old_data(backup_path)
                result["restored"] = True
                _set_step(result, "restore", "restored",
                          "Previous old_data restored from %s (%d row(s))." % (result["backup_file"], restored))
                result["message"] = "Import failed: %s The previous old_data was restored from the backup." % msg
            except Exception as re_err:
                _set_step(result, "restore", "failed",
                          "Automatic restore failed: %s. The import ran in one transaction, so your previous data "
                          "should be intact. Backup kept at backups/%s." % (re_err, result["backup_file"]))
                result["message"] = ("Import failed: %s Automatic restore also failed; "
                                     "the backup file is kept at backups/%s." % (msg, result["backup_file"]))
            return result

        # Success
        result["ok"] = True
        result["rows_imported"] = len(rows)
        _set_step(result, "import", "ok", "%d row(s) imported." % len(rows))
        _set_step(result, "restore", "skipped", "Not needed - the import succeeded.")
        result["message"] = "Old data overwritten successfully: %d row(s) imported." % len(rows)
        try:
            result["warnings"] = barcode_warnings(get_info())
        except Exception:
            pass
        return result
    finally:
        if wb is not None:
            try:
                wb.close()
            except Exception:
                pass
        _import_lock.release()


def _skip_pending(result):
    for st in result["steps"]:
        if st["status"] == "pending":
            st["status"] = "skipped"


def _fail(result, err, untouched=False):
    _set_step(result, err.step, "failed", err.message)
    if untouched:
        _set_step(result, "restore", "skipped", "Not needed - the database was not changed.")
        result["message"] = "Import stopped: %s Your existing old_data was not changed." % err.message
    else:
        _skip_pending(result)   # nothing was touched; later steps never ran
        result["message"] = "Import stopped: %s Your existing old_data was not changed." % err.message


# ── Info + last_barcode ─────────────────────────────────────────────────────

def get_info():
    """Numbers shown on the 'Import Old Data' tab."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT last_barcode FROM purchase_item WHERE barcode_no = 0"
        ).fetchone()
        last = int(row["last_barcode"]) if row and row["last_barcode"] is not None else DEFAULT_LAST_BARCODE
        max_pi = conn.execute("SELECT COALESCE(MAX(barcode_no), 0) AS m FROM purchase_item").fetchone()["m"]
        od = conn.execute("SELECT COUNT(*) AS n, MAX(barcode) AS m FROM old_data").fetchone()
    return {
        "last_barcode": last,
        "next_barcode": last + 1,
        "max_purchase_barcode": int(max_pi or 0),
        "max_old_data_barcode": int(od["m"]) if od["m"] is not None else None,
        "old_data_rows": int(od["n"]),
    }


def barcode_warnings(info):
    warnings = []
    mx = info.get("max_old_data_barcode")
    if mx is not None and mx >= info["next_barcode"]:
        warnings.append(
            "The highest Barcode in old data is %d, but new purchase barcodes start at %d. "
            "Scanning those numbers would find the new stock first and skip the old-data item. "
            "Consider raising the Last Barcode to at least %d."
            % (mx, info["next_barcode"], mx)
        )
    return warnings


def set_last_barcode(raw_value, force=False):
    """Change the barcode counter (new purchases get last_barcode + 1, + 2, ...).

    Hard rule  : cannot be lower than the highest barcode already in
                 purchase_item (the next purchase would hit a duplicate key).
    Soft rule  : lower than the highest old_data barcode needs `force=True`.
    """
    if isinstance(raw_value, bool) or raw_value is None or str(raw_value).strip() == "":
        raise LastBarcodeError("Enter the last barcode number.")
    text = str(raw_value).strip()
    if not re.match(r"^\d+$", text):
        raise LastBarcodeError("The last barcode must be a whole number (digits only).")
    value = int(text)
    if value > LAST_BARCODE_MAX:
        raise LastBarcodeError("The last barcode cannot be larger than %s." % format(LAST_BARCODE_MAX, ","))

    conn = _connect()
    try:
        conn.autocommit = False
        cur = conn.cursor()
        # Same row lock the purchase screen takes, so a purchase being saved
        # right now can't race with this change.
        cur.execute("SELECT last_barcode FROM purchase_item WHERE barcode_no = 0 FOR UPDATE")
        sentinel = cur.fetchone()
        cur.execute("SELECT COALESCE(MAX(barcode_no), 0) FROM purchase_item")
        max_pi = int(cur.fetchone()[0] or 0)
        cur.execute("SELECT MAX(barcode) FROM old_data")
        max_old = cur.fetchone()[0]

        if value < max_pi:
            raise LastBarcodeError(
                "Barcode %d is already used by a purchased item, so the last barcode cannot be lower than %d. "
                "Otherwise the next purchase would try to reuse an existing barcode." % (max_pi, max_pi)
            )
        if not force and max_old is not None and value < int(max_old):
            raise LastBarcodeNeedsConfirm(
                "The highest Barcode in old data is %d, which is higher than %d. New purchase barcodes "
                "(%d onwards) would overlap old-data barcodes, and scanning such a number would find the "
                "new stock first. Do you still want to set it to %d?" % (int(max_old), value, value + 1, value)
            )

        if sentinel is None:
            cur.execute(
                "INSERT INTO purchase_item (barcode_no, last_barcode) VALUES (0, %s) "
                "ON CONFLICT (barcode_no) DO UPDATE SET last_barcode = EXCLUDED.last_barcode",
                (value,),
            )
        else:
            cur.execute("UPDATE purchase_item SET last_barcode = %s WHERE barcode_no = 0", (value,))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()
    return value