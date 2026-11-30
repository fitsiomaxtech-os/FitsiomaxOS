import { isBranchLeadVisible } from "./branchLeadVisibility";

test.each(["Quit", "Cancel"])("excludes %s despite stale branch and treatment fields", (consultation_stage) => {
  expect(isBranchLeadVisible({ consultation_stage, branch_stage: "Appointment", assigned_physio_id: "physio", total_sessions: 10 })).toBe(false);
});

test.each([undefined, "Consultation Booked", "Physio Assign", "Completed"])("keeps existing visibility for %s", (consultation_stage) => {
  expect(isBranchLeadVisible({ consultation_stage })).toBe(true);
});

test("quit leaves the shared table/count/export list without deleting the consultation record", () => {
  const leads = [{ id: "quit", consultation_stage: "Quit" }, { id: "active", consultation_stage: "Physio Assign" }, { id: "lost", branch_stage: "Lost" }];
  expect(leads.filter(isBranchLeadVisible).map((lead) => lead.id)).toEqual(["active", "lost"]);
  expect(leads).toHaveLength(3);
});
