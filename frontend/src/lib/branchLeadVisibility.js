// Quit belongs to Consultation's history, not the actionable Branch Leads list.
// Cancel is the former consultation-stage name still present in older records.
export const isBranchLeadVisible = (lead) => !["Quit", "Cancel"].includes(lead.consultation_stage);
