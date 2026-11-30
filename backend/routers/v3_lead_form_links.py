"""New Lead links: the Consultation Form's steps, sent to a new patient to fill themselves.

Branch Admin > Leads toolbar > Share link icon. Each press mints a fresh, unguessable token
(one link per patient) kept in `lead_form_links` against the board's branch -- or, on an
online arm's board, against no branch and the arm's department. The public page at
/lead-form/<token> is the client Consultation Form link's own steps (ClientFormStages),
blank but for today's date and the branch.

Sending it does two things at once:
  * files the lead, as Add New Lead would (see v3_manual_lead in v3_leads.py): on the
    branch's opening stage, with a patient number, logged as created;
  * keeps the answers as that lead's Consultation Form (v3_consultation_forms.py), tied by
    lead_id and marked filled by the client, so the lead's Form button opens them.

One submission per link: once sent, the link answers "already submitted", so a link
forwarded around cannot file the same patient twice or file strangers onto the branch.
"""
import re
import uuid
from typing import Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from database import v3_col
from deps import is_branch_admin_role, v3_require_roles, vertical_names_an_arm
from physio_scope import user_branch_ids
from routers.v3_consultation_forms import CLIENT_FIELDS, COL as FORMS_COL, FIELDS, _clean, _offline_branch_names
from schemas.v3 import V3UserOut
from stage_utils import first_branch_stage_for, first_branch_stage_for_branch, lead_created_row
from utils import generate_patient_number, now_iso
import lead_control

router = APIRouter(prefix="/api/v3", tags=["lead-form-links"])

COL = "lead_form_links"
SOURCE = "Shared Link"
# The lead's Condition column is one line; the whole answer stays on the form.
CONDITION_MAX = 300


class LeadFormLinkCreate(BaseModel):
    branch_id: Optional[str] = None
    # Set by an online arm's board, whose leads are found by department, not by branch.
    department: Optional[str] = None


class LeadFormSubmit(BaseModel):
    fields: Dict[str, Optional[str]] = {}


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


async def _branch_name(branch_id: Optional[str]) -> str:
    if not branch_id:
        return ""
    row = await v3_col("branches").find_one({"id": branch_id}, {"_id": 0, "branch_name": 1}) or {}
    return row.get("branch_name") or ""


@router.get("/public/lead-form/{token}")
async def public_get_lead_form(token: str):
    row = await _by_token(token)
    return {
        "branch_name": await _branch_name(row.get("branch_id")),
        "branches": await _offline_branch_names(),
        "status": "open" if row.get("status") == "open" else "submitted",
    }


def _int(v: str) -> Optional[int]:
    return int(v) if v.isdigit() and 0 < int(v) <= 120 else None


@router.post("/public/lead-form/{token}")
async def public_submit_lead_form(token: str, payload: LeadFormSubmit):
    row = await _by_token(token)
    if row.get("status") != "open":
        raise HTTPException(status_code=409, detail="This form has already been submitted. Contact the clinic to change it.")
    answers = _clean(payload.fields, keys=CLIENT_FIELDS)
    phone = answers["contact_no"]
    if not 6 <= len(re.sub(r"\D", "", phone)) <= 15:
        raise HTTPException(status_code=400, detail="Please enter a valid mobile number")

    # Claim the link before filing, so two quick sends cannot both create a lead.
    now = now_iso()
    claimed = await v3_col(COL).update_one(
        {"token": token, "status": "open"},
        {"$set": {"status": "submitted", "submitted_at": now}},
    )
    if not claimed.modified_count:
        raise HTTPException(status_code=409, detail="This form has already been submitted. Contact the clinic to change it.")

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
    condition = answers["symptoms_root_cause"].replace("\n", " ")
    lead = {
        "id": str(uuid.uuid4()),
        "patient_number": patient_number,
        "name": answers["name"],
        "phone": phone,
        "email": answers["mail_id"],
        "vertical": vertical,
        "source_tab": SOURCE,
        "source_type": "manual",
        "stage": "New Leads",
        "branch_id": branch_id,
        "branch_stage": branch_stage,
        "notes": None,
        "extra_fields": {},
        "alternative_phone": "",
        "address": "",
        "city": answers["place"],
        "state": "",
        "location": "",
        "department": department,
        "condition": condition[:CONDITION_MAX],
        "months_of_pain": None,
        "age": _int(answers["age"]),
        "gender": answers["sex"],
        "occupation": answers["nature_of_job"],
        "expected_consultation_date": "",
        "lead_data": {},
        "created_at": now,
        "updated_at": now,
    }
    by = f"{answers['name']} (client)"
    await v3_col("leads").insert_one(lead.copy())
    await v3_col("lead_activity").insert_one(
        lead_created_row(lead, by, "client", f"filled the Consultation Form link sent by {row.get('created_by') or 'the clinic'}"),
    )

    # The answers as the lead's Consultation Form. Forms are kept per branch, so a link
    # from an online arm's board (no branch) files the lead alone.
    form_id = None
    if branch_id:
        form_id = str(uuid.uuid4())
        await v3_col(FORMS_COL).insert_one({
            "id": form_id,
            "branch_id": branch_id,
            **{k: "" for k in FIELDS},
            **answers,
            "lead_id": lead["id"],
            "client_status": "submitted",
            "client_submitted_at": now,
            "created_by": by,
            "created_at": now,
            "updated_by": by,
            "updated_at": now,
        })
    await v3_col(COL).update_one({"token": token}, {"$set": {"lead_id": lead["id"], "form_id": form_id}})
    return {"submitted": True}
