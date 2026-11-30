// Quit stays visible in All Stages, but must override stale branch/treatment stages.
// Cancel is the former consultation-stage name still present in older records.
export const quitStageLabel = (lead) => ["Quit", "Cancel"].includes(lead.consultation_stage) ? "Quit" : null;
