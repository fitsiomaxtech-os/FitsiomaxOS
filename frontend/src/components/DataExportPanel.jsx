import { useEffect, useState } from "react";
import { Database, Download, HeartPulse, Loader2, RefreshCw, ShieldCheck, Users } from "lucide-react";
import { Button } from "@/components/ui/button";
import { toast } from "@/components/ui/sonner";
import { downloadDataExport, getDataExportSummary } from "@/lib/api";

const n = (v) => (v || 0).toLocaleString("en-IN");

// Whole class names, not built at runtime: Tailwind only compiles the names it can read.
const TONES = {
  sky: { border: "border-sky-200", bg: "bg-sky-50/60", text: "text-sky-700", icon: "bg-sky-100 text-sky-700", btn: "bg-sky-600 hover:bg-sky-700" },
  emerald: { border: "border-emerald-200", bg: "bg-emerald-50/60", text: "text-emerald-700", icon: "bg-emerald-100 text-emerald-700", btn: "bg-emerald-600 hover:bg-emerald-700" },
  purple: { border: "border-purple-200", bg: "bg-purple-50/60", text: "text-purple-700", icon: "bg-purple-100 text-purple-700", btn: "bg-purple-600 hover:bg-purple-700" },
};

const CARDS = [
  {
    scope: "staff",
    title: "Staff Data",
    icon: Users,
    tone: "sky",
    stat: (s) => `${n(s?.employees)} employees · ${n(s?.staff_accounts)} accounts`,
    items: "Employees (HR profile, salary, bank), doctor profiles, departments, attendance, clock days, shifts, absences, payslips.",
  },
  {
    scope: "patients",
    title: "Patients Data",
    icon: HeartPulse,
    tone: "emerald",
    stat: (s) => `${n(s?.patients)} patients · ${n(s?.past_clients)} past clients`,
    items: "Patients, activity, follow-ups, appointments, treatment sessions, reviews, diet, rehab, Zumba, Fitness, payments, bills, feedback, past data.",
  },
  {
    scope: "all",
    title: "Full Data (Both)",
    icon: Database,
    tone: "purple",
    stat: (s) => `${n((s?.employees || 0) + (s?.patients || 0))} records`,
    items: "Staff and Patients together in one ZIP, each in its own folder.",
  },
];

/**
 * Settings -> Data Export: Staff and Patients data downloaded as a ZIP, for Super Admin.
 * Each table comes as .csv (Excel) and .json. The server leaves out every login credential
 * (passwords, OTP, 2FA, tokens, staff login emails) and every Client Portal account.
 *
 * `leading` is Settings' sub-tab switcher, with Refresh at the right of its row.
 */
export const DataExportPanel = ({ leading = null }) => {
  const [summary, setSummary] = useState(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [busy, setBusy] = useState("");

  useEffect(() => {
    let live = true;
    getDataExportSummary()
      .then((res) => { if (live) setSummary(res); })
      .catch((e) => { if (live) toast.error(e?.response?.data?.detail || "Could not load export counts"); });
    return () => { live = false; };
  }, [reloadKey]);

  const download = async (scope) => {
    setBusy(scope);
    try {
      const { blob, filename } = await downloadDataExport(scope);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
      toast.success(`${filename} downloaded`);
    } catch (e) {
      let msg = "Could not download the export";
      // A failed blob request carries its JSON error as a Blob too.
      try {
        const text = await e?.response?.data?.text?.();
        msg = JSON.parse(text)?.detail || msg;
      } catch { /* keep the default */ }
      toast.error(msg);
    } finally {
      setBusy("");
    }
  };

  return (
    <div className="space-y-5" data-testid="data-export-page">
      <div className="flex flex-wrap items-center justify-between gap-3">
        {leading}
        <Button
          variant="ghost"
          onClick={() => setReloadKey((k) => k + 1)}
          className="ml-auto h-8 w-8 shrink-0 p-0 text-sky-600 shadow-none hover:bg-transparent hover:text-sky-700"
          title="Refresh counts"
          aria-label="Refresh counts"
          data-testid="data-export-refresh"
        >
          <RefreshCw className="h-4 w-4" />
        </Button>
      </div>

      <div className="flex items-start gap-2 rounded-[5px] border border-amber-200 bg-amber-50/70 px-3 py-2.5 text-xs text-amber-800" data-testid="data-export-note">
        <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0" />
        <p>
          No login credentials are included — no passwords, OTP, 2FA, tokens, staff login emails or Client Portal
          logins. The ZIP still holds personal data (phone, address, Aadhaar, PAN, bank, medical notes): store it safely.
        </p>
      </div>

      <div className="grid gap-4 md:grid-cols-3">
        {CARDS.map((c) => {
          const t = TONES[c.tone];
          const Icon = c.icon;
          const loading = busy === c.scope;
          return (
            <div
              key={c.scope}
              className={`flex flex-col rounded-[5px] border ${t.border} ${t.bg} p-4 shadow-[0_1px_2px_rgba(15,23,42,0.04),0_4px_14px_rgba(15,23,42,0.07)]`}
              data-testid={`data-export-card-${c.scope}`}
            >
              <div className="flex items-center gap-3">
                <span className={`flex h-9 w-9 items-center justify-center rounded-md ${t.icon}`}>
                  <Icon className="h-5 w-5" />
                </span>
                <div className="min-w-0">
                  <p className={`text-sm font-bold ${t.text}`}>{c.title}</p>
                  <p className="text-xs tabular-nums text-slate-500">{summary ? c.stat(summary) : "…"}</p>
                </div>
              </div>
              <p className="mt-3 flex-1 text-xs leading-relaxed text-slate-600">{c.items}</p>
              <Button
                onClick={() => download(c.scope)}
                disabled={!!busy}
                className={`mt-4 h-9 w-full gap-2 text-white ${t.btn}`}
                data-testid={`data-export-download-${c.scope}`}
              >
                {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Download className="h-4 w-4" />}
                {loading ? "Preparing ZIP…" : "Download ZIP"}
              </Button>
            </div>
          );
        })}
      </div>
    </div>
  );
};
