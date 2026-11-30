"""New Lead form links: the Add New Lead popup, sent to the patient to fill themselves.

Branch Admin > Leads toolbar > Share link icon. Each press mints a fresh, unguessable token
(one link per patient) kept in `lead_form_links` against the board's branch -- or, on an
online arm's board, against no branch and the arm's department. The public page at
/lead-form/<token> asks the patient the Add New Lead popup's Lead Details, and sending it
files the lead exactly as the popup would (see v3_manual_lead in v3_leads.py): on the
branch's opening stage, with a patient number, logged as created.

One submission per link: once sent, the link answers "already submitted", so a link
forwarded around cannot file the same patient twice or file strangers onto the branch.
"""
import re
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from database import v3_col
from deps import is_branch_admin_role, v3_require_roles, vertical_names_an_arm
from physio_scope import user_branch_ids
from schemas.v3 import V3UserOut
from stage_utils import first_branch_stage_for, first_branch_stage_for_branch, lead_created_row
from utils import generate_patient_number, now_iso
import lead_control

router = APIRouter(prefix="/api/v3", tags=["lead-form-links"])

COL = "lead_form_links"
SOURCE = "Shared Link"
MAX_LEN = 500


class LeadFormLinkCreate(BaseModel):
    branch_id: Optional[str] = None
    # Set by an online arm's board, whose leads are found by department, not by branch.
    department: Optional[str] = None


class LeadFormSubmit(BaseModel):
    name: str = ""
    phone: str = ""
    alternative_phone: Optional[str] = ""
    email: Optional[str] = ""
    address: Optional[str] = ""
    city: Optional[str] = ""
    state: Optional[str] = ""
    condition: Optional[str] = ""
    months_of_pain: Optional[str] = ""
    age: Optional[str] = ""
    gender: Optional[str] = ""
    occupation: Optional[str] = ""


@router.post("/lead-form-links")
async def create_lead_form_link(
    payload: LeadFormLinkCreate,
    user: V3UserOut = Depends(v3_require_roles("super_admin", "business_dev", "pre_sales", "branch_admin")),
):
    branch_id = (payload.branch_id or "").strip() or None
    if branch_id:
        if is_branch_admin_role(user.role) and branch_id not in user_branch_ids(user):
            raise HTTPException(status_code=403, detail="This is not your branch")
        if not await v3_col("branches").find_one({"id": branch_id}, {"_id": 1}):
            raise HTTPException(status_code=404, detail="Branch not found")
    elif not payload.department:
        raise HTTPException(status_code=400, detail="Pick a branch first")
    token = uuid.uuid4().hex
    await v3_col(COL).insert_one({
        "token": token,
        "branch_id": branch_id,
        "department": (payload.department or "").strip(),
        "status": "open",
        "created_by": user.full_name,
        "created_by_role": user.role,
        "created_at": now_iso(),
    })
    return {"token": token}


async def _by_token(token: str) -> dict:
    if not re.fullmatch(r"[0-9a-f]{32}", token or ""):
        raise HTTPException(status_code=404, detail="This link is not valid")
    row = await v3_col(COL).find_one({"token": token}, {"_id": 0})
    if not row:
        raise HTTPException(status_code=404, detail="This link is not valid")
    return row


@router.get("/public/lead-form/{token}")
async def public_get_lead_form(token: str):
    row = await _by_token(token)
    branch = {}
    if row.get("branch_id"):
        branch = await v3_col("branches").find_one({"id": row["branch_id"]}, {"_id": 0, "branch_name": 1}) or {}
    return {
        "branch_name": branch.get("branch_name") or "",
        "status": "open" if row.get("status") == "open" else "submitted",
    }


def _txt(v) -> str:
    s = str(v or "").strip()
    if len(s) > MAX_LEN:
        raise HTTPException(status_code=400, detail="One of the answers is too long")
    return s


def _num(v) -> Optional[int]:
    s = str(v or "").strip()
    if not s:
        return None
    if not s.isdigit() or int(s) > 1200:
        raise HTTPException(status_code=400, detail="Age and months must be numbers")
    return int(s)


@router.post("/public/lead-form/{token}")
async def public_submit_lead_form(token: str, payload: LeadFormSubmit):
    row = await _by_token(token)
    if row.get("status") != "open":
        raise HTTPException(status_code=409, detail="This form has already been submitted.")
    name = _txt(payload.name)
    phone = re.sub(r"\D", "", payload.phone or "")
    if not name:
        raise HTTPException(status_code=400, detail="Enter your name")
    if not re.fullmatch(r"\d{10}", phone):
        raise HTTPException(status_code=400, detail="Phone must be exactly 10 digits")

    # Claim the link before filing, so two quick sends cannot both create a lead.
    now = now_iso()
    claimed = await v3_col(COL).update_one(
        {"token": token, "status": "open"},
        {"$set": {"status": "submitted", "submitted_at": now}},
    )
    if not claimed.modified_count:
        raise HTTPException(status_code=409, detail="This form has already been submitted.")

    branch_id = row.get("branch_id") or None
    department = row.get("department") or ""
    vertical = department or "offline_physiotherapy"
    if branch_id:
        branch_stage = await first_branch_stage_for_branch(branch_id, "New Appointment")
    elif vertical_names_an_arm(vertical):
        branch_stage = await first_branch_stage_for(lead_control.PRE_SALES, "New Appointment")
    else:
        branch_stage = None
    patient_number = await generate_patient_number(branch_id, at=now) if branch_id else None
    lead = {
        "id": str(uuid.uuid4()),
        "patient_number": patient_number,
        "name": name,
        "phone": phone,
        "email": _txt(payload.email),
        "vertical": vertical,
        "source_tab": SOURCE,
        "source_type": "manual",
        "stage": "New Leads",
        "branch_id": branch_id,
        "branch_stage": branch_stage,
        "notes": None,
        "extra_fields": {},
        "alternative_phone": _txt(payload.alternative_phone),
        "address": _txt(payload.address),
        "city": _txt(payload.city),
        "state": _txt(payload.state),
        "location": "",
        "department": department,
        "condition": _txt(payload.condition),
        "months_of_pain": _num(payload.months_of_pain),
        "age": _num(payload.age),
        "gender": _txt(payload.gender),
        "occupation": _txt(payload.occupation),
        "expected_consultation_date": "",
        "lead_data": {},
        "created_at": now,
        "updated_at": now,
    }
    await v3_col("leads").insert_one(lead.copy())
    await v3_col("lead_activity").insert_one(
        lead_created_row(lead, f"{name} (client)", "client", f"filled the link sent by {row.get('created_by') or 'the clinic'}"),
    )
    await v3_col(COL).update_one({"token": token}, {"$set": {"lead_id": lead["id"]}})
    return {"submitted": True}
