"""Developer Access > Backup: Staff and Patients data out as a file, and back in from one.

Behind the developer password (require_developer_password), like every Danger Zone call.

**Download** — Staff, Patients, or both, as:
  * zip   one .csv (Excel-ready, nested fields as dotted columns) and one .json (exact
          shape) per table, plus README.txt with the row counts
  * xlsx  one workbook, a sheet per table
  * json  one file, {"tables": {table: rows}}

**Upload** — any of those back (a .zip of csv/json/xlsx files, a .json, a .csv named after
its table, or an .xlsx with a sheet per table). A merge, never a wipe: each row is matched
on its key (`id`, or the natural key below) and its fields are $set over what is there, a
row not there yet is added, and nothing missing from the file is deleted. Run first as a
dry run, which only counts.

**No credentials either way.** Sign-in collections (Client Portal accounts, devices,
pending signups, share tokens, 2FA / OTP / reset challenges, login history) are never read
or written. Staff logins (`users`) go out as a short allow-list, never the email they sign
in with; on upload only an existing login's name/branch fields are updated, never its role,
and no login is ever created. Any field whose name reads as a secret (password, token,
secret, otp, hash, sealed, fingerprint, two_factor) is dropped from every row, both ways.
"""

import csv
import io
import json
import logging
import re
import tempfile
import zipfile
from datetime import date, datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import StreamingResponse
from pymongo import UpdateOne
from pymongo.errors import BulkWriteError

from database import v3_col
from routers.v3_config import require_developer_password
from schemas.v3 import V3UserOut

router = APIRouter(prefix="/api/v3", tags=["data-backup"])
log = logging.getLogger(__name__)

# (table name in the file, collection, export filter). Grouped as the boards that write them.
STAFF_COLLECTIONS: List[Tuple[str, str, dict]] = [
    ("employees", "employees", {}),
    ("doctors_profiles", "doctors", {}),
    ("departments", "hr_departments", {}),
    ("attendance", "attendance", {}),
    ("clock_days", "clock_days", {}),
    ("shifts", "shifts", {}),
    ("physio_absences", "physio_absences", {}),
    ("payslips", "payslips", {}),
    ("payroll_runs", "payroll_runs", {}),
]

# The lead and its trail (lead_purge.LEAD_REFERENCING_COLLECTIONS), minus the client
# portal's sign-in collections, plus the Past Data / old-client records.
_HAS_LEAD = {"lead_id": {"$nin": [None, ""]}}
PATIENT_COLLECTIONS: List[Tuple[str, str, dict]] = [
    ("patients", "leads", {}),
    ("lead_activity", "lead_activity", {}),
    ("lead_followups", "lead_followups", {}),
    ("lead_remarks", "lead_remarks", {}),
    ("lead_documents_list", "lead_documents", {}),
    ("appointments", "appointments", {}),
    # `sessions` also holds staff login tokens; those carry no lead_id and stay out.
    ("treatment_sessions", "sessions", _HAS_LEAD),
    ("reviews", "reviews", {}),
    ("weekly_assessments", "weekly_assessments", {}),
    ("package_recommendations", "package_recommendations", {}),
    ("diet_sessions", "diet_sessions", {}),
    ("rehab_sessions", "rehab_sessions", {}),
    ("zumba_registrations", "zumba_registrations", {}),
    ("fitness_registrations", "fitness_registrations", {}),
    ("payment_reminders", "payment_reminders", {}),
    ("payment_bills", "payment_bills", {}),
    ("patient_feedback", "patient_feedback", {}),
    ("client_reviews", "client_reviews", {}),
    ("old_clients", "old_clients", {}),
    ("old_client_payments", "old_client_payments", {}),
    ("past_clients", "past_clients", {}),
    ("past_treatments", "past_treatments", {}),
    ("past_payments", "past_payments", {}),
]

REFERENCE_COLLECTIONS: List[Tuple[str, str, dict]] = [("branches", "branches", {})]

STAFF_ACCOUNTS_TABLE = "staff_accounts_no_login"
# Staff logins on download: only these fields, never the sign-in email or the password.
USER_EXPORT_FIELDS = ["id", "full_name", "role", "branch_id", "branch_ids", "employee_id",
                      "is_active", "active", "status", "created_at", "updated_at"]
# ...and on upload, only these, onto a login that already exists.
USER_IMPORT_FIELDS = {"full_name", "branch_id", "branch_ids", "employee_id"}

# How a row is matched on upload when the collection is not keyed on `id`.
NATURAL_KEYS: Dict[str, List[str]] = {
    "attendance": ["date", "employee_id"],
    "clock_days": ["user_id", "date"],
    "payslips": ["month", "employee_id"],
    "payroll_runs": ["month"],
    "payment_bills": ["transaction_id"],
}

# Every name a table may arrive under -> (collection, mode). The export's own table names,
# and the raw collection names too, so a hand-made "leads.csv" lands where it should.
_TABLES: Dict[str, Tuple[str, str]] = {}
for _name, _coll, _q in STAFF_COLLECTIONS + PATIENT_COLLECTIONS + REFERENCE_COLLECTIONS:
    _TABLES[_name] = (_coll, "lead_only" if _q is _HAS_LEAD else "upsert")
    _TABLES.setdefault(_coll, _TABLES[_name])
_TABLES[STAFF_ACCOUNTS_TABLE] = ("users", "users")
_TABLES["staff_accounts"] = ("users", "users")
_TABLES["users"] = ("users", "users")

_SECRET_WORDS = {"password", "passwd", "pwd", "token", "tokens", "secret", "secrets",
                 "otp", "hash", "sealed", "fingerprint", "totp", "salt"}
_SPLIT = re.compile(r"[_\-\s.]+|(?<=[a-z])(?=[A-Z])")
_SAFE_KEY = re.compile(r"^[A-Za-z0-9_\- ]+$")

MAX_UPLOAD_BYTES = 500 * 1024 * 1024
MAX_UNZIPPED_BYTES = 2 * 1024 * 1024 * 1024
XLSX_CELL_MAX = 32000


def _is_secret_key(key: str) -> bool:
    k = str(key)
    if k.lower().startswith(("two_factor", "twofactor", "2fa")):
        return True
    return any(w.lower() in _SECRET_WORDS for w in _SPLIT.split(k) if w)


def _scrub(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _scrub(v) for k, v in value.items() if k != "_id" and not _is_secret_key(k)}
    if isinstance(value, list):
        return [_scrub(v) for v in value]
    return value


def _flatten(row: dict, prefix: str = "") -> Dict[str, Any]:
    """Nested dicts as dotted columns; lists (and empty dicts) as JSON text."""
    out: Dict[str, Any] = {}
    for k, v in row.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict) and v:
            out.update(_flatten(v, f"{key}."))
        elif isinstance(v, (list, dict)):
            out[key] = json.dumps(v, ensure_ascii=False, default=str) if v else ""
        elif v is None:
            out[key] = ""
        elif isinstance(v, (datetime, date)):
            out[key] = v.isoformat()
        else:
            out[key] = v
    return out


def _columns(flat: List[dict]) -> List[str]:
    cols: List[str] = []
    seen = set()
    for r in flat:
        for c in r:
            if c not in seen:
                seen.add(c)
                cols.append(c)
    # id and name first, so the sheet reads from the left the way the boards do.
    lead = [c for c in ("id", "patient_no", "employee_code", "full_name", "name", "phone", "_branch_name") if c in seen]
    return lead + [c for c in cols if c not in lead]


def _csv_bytes(rows: List[dict]) -> bytes:
    flat = [_flatten(r) for r in rows]
    cols = _columns(flat)
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    w.writeheader()
    for r in flat:
        w.writerow({c: r.get(c, "") for c in cols})
    # BOM so Excel opens Tamil/Hindi names and the ₹ sign correctly.
    return ("﻿" + buf.getvalue()).encode("utf-8")


# ---------------------------------------------------------------- download

async def _branch_names() -> Dict[str, str]:
    rows = await v3_col("branches").find({}, {"_id": 0, "id": 1, "branch_name": 1}).to_list(5000)
    return {r["id"]: r.get("branch_name") or "" for r in rows if r.get("id")}


def _with_branch_name(rows: List[dict], names: Dict[str, str]) -> List[dict]:
    # `_branch_name` is for reading only: an upload drops every top-level "_" field.
    for r in rows:
        bid = r.get("branch_id")
        if bid:
            r["_branch_name"] = names.get(bid, "")
    return rows


async def _fetch(coll: str, query: dict, projection: Optional[dict] = None) -> List[dict]:
    proj = projection or {"_id": 0}
    return [_scrub(d) async for d in v3_col(coll).find(query, proj)]


async def _collect(scope: str) -> List[Tuple[str, str, List[dict]]]:
    """[(folder, table, rows)] for the scope, empty tables left out."""
    names = await _branch_names()
    out: List[Tuple[str, str, List[dict]]] = []

    async def group(folder: str, spec: Iterable[Tuple[str, str, dict]], add_branch: bool = True):
        for fname, coll, query in spec:
            rows = await _fetch(coll, query)
            if rows:
                out.append((folder, fname, _with_branch_name(rows, names) if add_branch else rows))

    await group("reference", REFERENCE_COLLECTIONS, add_branch=False)
    if scope in ("staff", "all"):
        await group("staff", STAFF_COLLECTIONS)
        accounts = await _fetch("users", {}, {"_id": 0, **{f: 1 for f in USER_EXPORT_FIELDS}})
        if accounts:
            out.append(("staff", STAFF_ACCOUNTS_TABLE, _with_branch_name(accounts, names)))
    if scope in ("patients", "all"):
        await group("patients", PATIENT_COLLECTIONS)
    return out


def _readme(scope: str, tables: List[Tuple[str, str, List[dict]]], by: str) -> str:
    lines = [
        "FitsiomaxOS - Data Backup",
        f"Exported at : {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
        f"Exported by : {by}",
        f"Scope       : {scope}",
        "",
        "Each table is included as .csv (opens in Excel) and .json (exact data).",
        "Login credentials are NOT included: no passwords, password hashes, OTPs, 2FA,",
        "tokens, staff login emails, or Client Portal accounts / sessions.",
        "Uploaded files (photos, scans, PDFs) are not included - only their records.",
        "Upload this ZIP in Developer Access > Backup to restore (merge, nothing deleted).",
        "",
        "Rows per table:",
    ]
    lines += [f"  {f'{folder}/{name}':<42} {len(rows):>8}" for folder, name, rows in tables] or ["  (no data)"]
    return "\r\n".join(lines) + "\r\n"


def _write_zip(spool, scope: str, tables, by: str) -> None:
    with zipfile.ZipFile(spool, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for folder, name, rows in tables:
            zf.writestr(f"{folder}/{name}.csv", _csv_bytes(rows))
            zf.writestr(f"{folder}/{name}.json", json.dumps(rows, ensure_ascii=False, indent=1, default=str))
        zf.writestr("README.txt", _readme(scope, tables, by))


def _xlsx_value(v: Any) -> Any:
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    if isinstance(v, bool) or isinstance(v, (int, float)):
        return v
    s = ILLEGAL_CHARACTERS_RE.sub("", str(v))
    return s if len(s) <= XLSX_CELL_MAX else s[:XLSX_CELL_MAX] + "…[cut]"


def _write_xlsx(spool, tables) -> None:
    from openpyxl import Workbook
    wb = Workbook(write_only=True)
    for _folder, name, rows in tables:
        ws = wb.create_sheet(title=name[:31])
        flat = [_flatten(r) for r in rows]
        cols = _columns(flat)
        ws.append(cols)
        for r in flat:
            ws.append([_xlsx_value(r.get(c, "")) for c in cols])
    if not tables:
        wb.create_sheet(title="empty").append(["No data"])
    wb.save(spool)


def _write_json(spool, scope: str, tables, by: str) -> None:
    doc = {
        "app": "FitsiomaxOS",
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "exported_by": by,
        "scope": scope,
        "note": "No login credentials included.",
        "tables": {name: rows for _folder, name, rows in tables},
    }
    spool.write(json.dumps(doc, ensure_ascii=False, default=str).encode("utf-8"))


@router.get("/data-export/summary")
async def data_export_summary(_: V3UserOut = Depends(require_developer_password)):
    staff = await v3_col("employees").count_documents({})
    accounts = await v3_col("users").count_documents({})
    patients = await v3_col("leads").count_documents({})
    past = await v3_col("past_clients").count_documents({}) + await v3_col("old_clients").count_documents({})
    return {"employees": staff, "staff_accounts": accounts, "patients": patients, "past_clients": past}


@router.get("/data-export/download")
async def data_export_download(
    scope: str = Query("all", pattern="^(staff|patients|all)$"),
    fmt: str = Query("zip", alias="format", pattern="^(zip|xlsx|json)$"),
    user: V3UserOut = Depends(require_developer_password),
):
    spool = tempfile.SpooledTemporaryFile(max_size=64 * 1024 * 1024)
    try:
        tables = await _collect(scope)
        if fmt == "zip":
            _write_zip(spool, scope, tables, user.full_name)
        elif fmt == "xlsx":
            _write_xlsx(spool, tables)
        else:
            _write_json(spool, scope, tables, user.full_name)
    except Exception:
        spool.close()
        log.exception("data export failed")
        raise HTTPException(status_code=500, detail="Could not build the export")
    size = spool.tell()
    spool.seek(0)
    log.info("data export %s/%s by %s (%s): %s bytes", scope, fmt, user.full_name, user.id, size)

    def _chunks():
        try:
            while True:
                chunk = spool.read(1024 * 1024)
                if not chunk:
                    break
                yield chunk
        finally:
            spool.close()

    label = {"staff": "Staff", "patients": "Patients", "all": "Staff_Patients"}[scope]
    media = {"zip": "application/zip", "json": "application/json",
             "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}[fmt]
    fname = f"Fitsiomax_{label}_Data_{datetime.now().strftime('%Y-%m-%d_%H%M')}.{fmt}"
    return StreamingResponse(
        _chunks(),
        media_type=media,
        headers={
            "Content-Disposition": f'attachment; filename="{fname}"',
            "Content-Length": str(size),
            "Cache-Control": "no-store",
            "Access-Control-Expose-Headers": "Content-Disposition",
        },
    )


# ---------------------------------------------------------------- upload

def _table_key(filename: str) -> str:
    """"staff/employees (1).csv" -> "employees"."""
    base = re.split(r"[\\/]", filename)[-1]
    base = re.sub(r"\.[A-Za-z0-9]+$", "", base)
    base = re.sub(r"\s*\(\d+\)$", "", base).strip().lower()
    return re.sub(r"[\s\-]+", "_", base)


def _read_csv(raw: bytes) -> List[dict]:
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    csv.field_size_limit(1 << 30)
    return [dict(r) for r in csv.DictReader(io.StringIO(text))]


def _cell(v: Any) -> Any:
    if isinstance(v, datetime):
        return v.isoformat()
    if isinstance(v, date):
        return v.isoformat()
    return v


def _read_xlsx(raw: bytes) -> Dict[str, List[dict]]:
    from openpyxl import load_workbook
    try:
        wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    except Exception:
        raise HTTPException(status_code=400, detail="Could not open the Excel file (only .xlsx is supported)")
    out: Dict[str, List[dict]] = {}
    for ws in wb.worksheets:
        it = ws.iter_rows(values_only=True)
        header = next(it, None)
        if not header:
            continue
        cols = [str(c).strip() if c is not None else "" for c in header]
        rows = []
        for vals in it:
            if vals is None or all(v is None or v == "" for v in vals):
                continue
            rows.append({c: _cell(v) for c, v in zip(cols, vals) if c})
        out[_table_key(ws.title)] = rows
    wb.close()
    return out


def _read_json(raw: bytes, filename: str) -> Dict[str, List[dict]]:
    try:
        doc = json.loads(raw.decode("utf-8-sig"))
    except Exception:
        raise HTTPException(status_code=400, detail=f"{filename}: not valid JSON")
    if isinstance(doc, list):
        return {_table_key(filename): doc}
    if isinstance(doc, dict):
        tables = doc.get("tables") if isinstance(doc.get("tables"), dict) else doc
        return {_table_key(k): v for k, v in tables.items() if isinstance(v, list)}
    return {}


# Text-sourced rows (CSV / Excel) carry these markers, so they are coerced on the way in.
_TEXT = "text"
_EXACT = "exact"


def _parse_upload(raw: bytes, filename: str) -> Dict[str, Tuple[str, List[dict]]]:
    """{table: (source kind, rows)}. In a ZIP the .json of a table wins over its .xlsx,
    which wins over its .csv — the export puts a .csv and a .json of each in."""
    name = filename.lower()
    rank = {"json": 3, "xlsx": 2, "csv": 1}
    picked: Dict[str, Tuple[int, str, List[dict]]] = {}

    def offer(table: str, ext: str, rows: List[dict]):
        if table and (table not in picked or rank[ext] > picked[table][0]):
            picked[table] = (rank[ext], _EXACT if ext == "json" else _TEXT, rows)

    def one(data: bytes, fname: str):
        ext = fname.lower().rsplit(".", 1)[-1] if "." in fname else ""
        if ext == "json":
            for t, rows in _read_json(data, fname).items():
                offer(t, "json", rows)
        elif ext == "csv":
            offer(_table_key(fname), "csv", _read_csv(data))
        elif ext in ("xlsx", "xlsm"):
            for t, rows in _read_xlsx(data).items():
                offer(t, "xlsx", rows)

    if name.endswith(".zip"):
        try:
            zf = zipfile.ZipFile(io.BytesIO(raw))
        except zipfile.BadZipFile:
            raise HTTPException(status_code=400, detail="Not a valid ZIP file")
        if sum(i.file_size for i in zf.infolist()) > MAX_UNZIPPED_BYTES:
            raise HTTPException(status_code=400, detail="ZIP is too large once unpacked")
        for info in zf.infolist():
            if info.is_dir() or "__MACOSX" in info.filename:
                continue
            one(zf.read(info), info.filename)
    elif name.endswith((".json", ".csv", ".xlsx", ".xlsm")):
        one(raw, filename)
    else:
        raise HTTPException(status_code=400, detail="Upload a .zip, .json, .csv or .xlsx file")
    return {t: (kind, rows) for t, (_r, kind, rows) in picked.items()}


def _flatten_for_set(row: dict, prefix: str = "") -> Dict[str, Any]:
    """Nested dicts as dotted $set paths, so a field the file does not carry (a scrubbed
    secret, say) is left as it is rather than replaced with the whole sub-document."""
    out: Dict[str, Any] = {}
    for k, v in row.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict) and v and all(isinstance(c, str) and _SAFE_KEY.match(c) for c in v):
            out.update(_flatten_for_set(v, f"{key}."))
        else:
            out[key] = v
    return out


def _type_map(sample: List[dict]) -> Dict[str, type]:
    """What each field is stored as today, from a sample of the collection."""
    seen: Dict[str, type] = {}
    for d in sample:
        for k, v in _flatten_for_set(d).items():
            if isinstance(v, bool):
                seen.setdefault(k, bool)
            elif isinstance(v, int):
                seen.setdefault(k, int)
            elif isinstance(v, float):
                seen.setdefault(k, float)
            elif isinstance(v, str):
                seen.setdefault(k, str)
    return seen


def _coerce(key: str, v: Any, types: Dict[str, type]) -> Any:
    """A CSV / Excel value back to what it was stored as."""
    t = types.get(key)
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        # Excel keeps a number a number; a hand-made sheet may turn a phone or code into
        # one, so it goes back to text where the field is text today.
        if t is str:
            return str(int(v)) if isinstance(v, float) and v.is_integer() else str(v)
        if t is int and isinstance(v, float) and v.is_integer():
            return int(v)
        return v
    if not isinstance(v, str):
        return v
    s = v.strip()
    if s in ("True", "true", "TRUE", "False", "false", "FALSE") and t in (None, bool):
        return s.lower() == "true"
    if s[:1] in ("[", "{") and t is not str:
        try:
            return json.loads(s)
        except ValueError:
            return v
    if t in (int, float):
        try:
            num = float(s.replace(",", ""))
            return int(num) if t is int and num.is_integer() else num
        except ValueError:
            return v
    return v


def _prepare(row: dict, kind: str, types: Dict[str, type]) -> Dict[str, Any]:
    if not isinstance(row, dict):
        return {}
    fields = _flatten_for_set(row) if kind == _EXACT else dict(row)
    out: Dict[str, Any] = {}
    for k, v in fields.items():
        k = str(k).strip()
        if not k or k.startswith(("_", "$")) or any(_is_secret_key(p) or not p for p in k.split(".")):
            continue
        if kind == _TEXT:
            if v is None or (isinstance(v, str) and v.strip() == ""):
                continue
            v = _coerce(k, v, types)
        out[k] = _scrub(v)
    return out


async def _restore_table(table: str, kind: str, rows: List[dict], dry_run: bool) -> dict:
    report = {"table": table, "rows": len(rows), "collection": "", "inserted": 0, "updated": 0,
              "skipped": 0, "errors": 0, "note": ""}
    spec = _TABLES.get(table)
    if not spec:
        report.update(skipped=len(rows), note="Unknown table — not imported")
        return report
    coll, mode = spec
    report["collection"] = coll
    keys = ["id"] if mode == "users" else NATURAL_KEYS.get(coll, ["id"])
    types = _type_map(await v3_col(coll).find({}, {"_id": 0}).limit(300).to_list(300)) if kind == _TEXT else {}

    prepared: List[Tuple[tuple, Dict[str, Any]]] = []
    for row in rows:
        fields = _prepare(row, kind, types)
        if mode == "users":
            fields = {k: v for k, v in fields.items() if k == "id" or k in USER_IMPORT_FIELDS}
        if mode == "lead_only" and not fields.get("lead_id"):
            report["skipped"] += 1
            continue
        key = tuple(fields.get(k) for k in keys)
        if any(v is None or v == "" or isinstance(v, (list, dict)) for v in key) or (mode == "users" and len(fields) < 2):
            report["skipped"] += 1
            continue
        prepared.append((key, fields))
    if not prepared:
        if report["skipped"]:
            report["note"] = f"Rows need {' + '.join(keys)}" + (" and lead_id" if mode == "lead_only" else "")
        return report

    existing: set = set()
    first = sorted({k[0] for k, _f in prepared}, key=str)
    for i in range(0, len(first), 1000):
        async for d in v3_col(coll).find({keys[0]: {"$in": first[i:i + 1000]}}, {"_id": 0, **{k: 1 for k in keys}}):
            existing.add(tuple(d.get(k) for k in keys))
    new = sum(1 for k, _f in prepared if k not in existing)
    if mode == "users":
        report["skipped"] += new
        report["updated"] = len(prepared) - new
        if new:
            report["note"] = "Logins are never created by upload; only existing ones are updated"
        prepared = [p for p in prepared if p[0] in existing]
    else:
        report["inserted"], report["updated"] = new, len(prepared) - new
    if dry_run or not prepared:
        return report

    ops = [UpdateOne(dict(zip(keys, key)), {"$set": fields}, upsert=(mode != "users")) for key, fields in prepared]
    for i in range(0, len(ops), 500):
        try:
            await v3_col(coll).bulk_write(ops[i:i + 500], ordered=False)
        except BulkWriteError as e:
            errs = e.details.get("writeErrors", [])
            report["errors"] += len(errs)
            if errs and not report["note"]:
                report["note"] = str(errs[0].get("errmsg", ""))[:200]
    return report


@router.post("/data-export/restore")
async def data_export_restore(
    file: UploadFile = File(...),
    dry_run: bool = Query(True),
    user: V3UserOut = Depends(require_developer_password),
):
    raw = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File is larger than 500 MB")
    if not raw:
        raise HTTPException(status_code=400, detail="The file is empty")
    tables = _parse_upload(raw, file.filename or "upload")
    if not tables:
        raise HTTPException(status_code=400, detail="No tables found in the file")
    reports = []
    for table, (kind, rows) in tables.items():
        reports.append(await _restore_table(table, kind, rows, dry_run))
    totals = {k: sum(r[k] for r in reports) for k in ("rows", "inserted", "updated", "skipped", "errors")}
    log.info("data restore %s (dry_run=%s) by %s (%s): %s", file.filename, dry_run, user.full_name, user.id, totals)
    return {"dry_run": dry_run, "filename": file.filename, "tables": reports, "totals": totals}
