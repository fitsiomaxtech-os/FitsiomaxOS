"""Settings > Data Export: the whole Staff and Patients record as one ZIP, for Super Admin.

Each collection goes in twice: a CSV that opens in Excel (nested fields flattened to
dotted columns, lists written as JSON text) and a JSON file that keeps the exact shape.

**No credentials leave in it.** Collections that only exist to sign somebody in are never
read: the client portal's accounts, devices, pending signups and share tokens, every 2FA /
OTP / reset challenge, login history. Staff logins (`users`) go out as a short allow-list
— who they are, their role and branch — never the email they sign in with or anything
about their password. And every row that does go out is scrubbed of any field whose name
reads as a secret (password, token, secret, otp, hash, sealed, fingerprint, two_factor),
so a field added to some record later cannot ride out in an export unnoticed.
"""

import csv
import io
import json
import logging
import re
import tempfile
import zipfile
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse

from database import v3_col
from deps import v3_require_roles
from schemas.v3 import V3UserOut

router = APIRouter(prefix="/api/v3", tags=["data-export"])
log = logging.getLogger(__name__)

# (file name in the ZIP, collection, filter). Grouped as the boards that write them.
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

# Staff logins: only these fields, never the sign-in email or anything password-shaped.
USER_FIELDS = ["id", "full_name", "role", "branch_id", "branch_ids", "employee_id",
               "is_active", "active", "status", "created_at", "updated_at"]

_SECRET_WORDS = {"password", "passwd", "pwd", "token", "tokens", "secret", "secrets",
                 "otp", "hash", "sealed", "fingerprint", "totp", "salt"}
_SPLIT = re.compile(r"[_\-\s.]+|(?<=[a-z])(?=[A-Z])")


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
    out: Dict[str, Any] = {}
    for k, v in row.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict) and v:
            out.update(_flatten(v, f"{key}."))
        elif isinstance(v, (list, dict)):
            out[key] = json.dumps(v, ensure_ascii=False, default=str) if v else ""
        elif v is None:
            out[key] = ""
        else:
            out[key] = v
    return out


def _csv_bytes(rows: List[dict]) -> bytes:
    flat = [_flatten(r) for r in rows]
    cols: List[str] = []
    seen = set()
    for r in flat:
        for c in r:
            if c not in seen:
                seen.add(c)
                cols.append(c)
    # id and name first, so the sheet reads from the left the way the boards do.
    lead = [c for c in ("id", "patient_no", "employee_code", "full_name", "name", "phone", "branch_name") if c in seen]
    cols = lead + [c for c in cols if c not in lead]
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    w.writeheader()
    for r in flat:
        w.writerow({c: r.get(c, "") for c in cols})
    # BOM so Excel opens Tamil/Hindi names and the ₹ sign correctly.
    return ("﻿" + buf.getvalue()).encode("utf-8")


async def _branch_names() -> Dict[str, str]:
    rows = await v3_col("branches").find({}, {"_id": 0, "id": 1, "branch_name": 1}).to_list(5000)
    return {r["id"]: r.get("branch_name") or "" for r in rows if r.get("id")}


def _with_branch_name(rows: List[dict], names: Dict[str, str]) -> List[dict]:
    for r in rows:
        bid = r.get("branch_id")
        if bid and "branch_name" not in r:
            r["branch_name"] = names.get(bid, "")
    return rows


async def _fetch(coll: str, query: dict, projection: Optional[dict] = None) -> List[dict]:
    proj = projection or {"_id": 0}
    return [_scrub(d) async for d in v3_col(coll).find(query, proj)]


def _write(zf: zipfile.ZipFile, folder: str, name: str, rows: List[dict]) -> None:
    zf.writestr(f"{folder}/{name}.csv", _csv_bytes(rows))
    zf.writestr(f"{folder}/{name}.json", json.dumps(rows, ensure_ascii=False, indent=1, default=str))


async def _write_group(zf: zipfile.ZipFile, folder: str, spec: Iterable[Tuple[str, str, dict]],
                       names: Dict[str, str], counts: Dict[str, int]) -> None:
    for fname, coll, query in spec:
        rows = _with_branch_name(await _fetch(coll, query), names)
        if not rows:
            continue
        _write(zf, folder, fname, rows)
        counts[f"{folder}/{fname}"] = len(rows)


async def _write_staff(zf: zipfile.ZipFile, names: Dict[str, str], counts: Dict[str, int]) -> None:
    await _write_group(zf, "staff", STAFF_COLLECTIONS, names, counts)
    proj = {"_id": 0, **{f: 1 for f in USER_FIELDS}}
    accounts = _with_branch_name(await _fetch("users", {}, proj), names)
    if accounts:
        _write(zf, "staff", "staff_accounts_no_login", accounts)
        counts["staff/staff_accounts_no_login"] = len(accounts)


def _readme(scope: str, counts: Dict[str, int], by: str) -> str:
    lines = [
        "FitsiomaxOS - Data Export",
        f"Exported at : {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
        f"Exported by : {by}",
        f"Scope       : {scope}",
        "",
        "Each table is included as .csv (opens in Excel) and .json (exact data).",
        "Login credentials are NOT included: no passwords, password hashes, OTPs, 2FA,",
        "tokens, staff login emails, or Client Portal accounts / sessions.",
        "Uploaded files (photos, scans, PDFs) are not included - only their records.",
        "",
        "Rows per table:",
    ]
    lines += [f"  {k:<42} {v:>8}" for k, v in counts.items()] or ["  (no data)"]
    return "\r\n".join(lines) + "\r\n"


@router.get("/data-export/summary")
async def data_export_summary(_: V3UserOut = Depends(v3_require_roles("super_admin"))):
    staff = await v3_col("employees").count_documents({})
    accounts = await v3_col("users").count_documents({})
    patients = await v3_col("leads").count_documents({})
    past = await v3_col("past_clients").count_documents({}) + await v3_col("old_clients").count_documents({})
    return {"employees": staff, "staff_accounts": accounts, "patients": patients, "past_clients": past}


@router.get("/data-export/download")
async def data_export_download(
    scope: str = Query("all", pattern="^(staff|patients|all)$"),
    user: V3UserOut = Depends(v3_require_roles("super_admin")),
):
    names = await _branch_names()
    counts: Dict[str, int] = {}
    spool = tempfile.SpooledTemporaryFile(max_size=64 * 1024 * 1024)
    try:
        with zipfile.ZipFile(spool, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            branches = await _fetch("branches", {})
            if branches:
                _write(zf, "reference", "branches", branches)
            if scope in ("staff", "all"):
                await _write_staff(zf, names, counts)
            if scope in ("patients", "all"):
                await _write_group(zf, "patients", PATIENT_COLLECTIONS, names, counts)
            zf.writestr("README.txt", _readme(scope, counts, user.full_name))
    except Exception:
        spool.close()
        log.exception("data export failed")
        raise HTTPException(status_code=500, detail="Could not build the export")
    size = spool.tell()
    spool.seek(0)
    log.info("data export %s by %s (%s): %s bytes", scope, user.full_name, user.id, size)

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
    fname = f"Fitsiomax_{label}_Data_{datetime.now().strftime('%Y-%m-%d_%H%M')}.zip"
    return StreamingResponse(
        _chunks(),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{fname}"',
            "Content-Length": str(size),
            "Cache-Control": "no-store",
            "Access-Control-Expose-Headers": "Content-Disposition",
        },
    )
