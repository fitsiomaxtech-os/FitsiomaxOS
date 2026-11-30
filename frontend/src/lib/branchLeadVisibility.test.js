import { quitStageLabel } from "./branchLeadVisibility";

test.each(["Quit", "Cancel"])("labels %s as Quit despite stale branch and treatment fields", (consultation_stage) => {
  expect(quitStageLabel({ consultation_stage, branch_stage: "Appointment", assigned_physio_id: "physio", total_sessions: 10 })).toBe("Quit");
});

test.each([undefined, "Consultation Booked", "Physio Assign", "Completed"])("does not override %s", (consultation_stage) => {
  expect(quitStageLabel({ consultation_stage })).toBeNull();
});

test.each(["Lost", "New Leads", "Pre Book"])("Quit overrides an older %s branch stage", (branch_stage) => {
  expect(quitStageLabel({ branch_stage, consultation_stage: "Quit", total_sessions: 10, completed_sessions: 10 })).toBe("Quit");
});
