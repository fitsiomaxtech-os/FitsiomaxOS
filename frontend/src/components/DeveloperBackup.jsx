import { useEffect, useRef, useState } from "react";
import { DatabaseBackup, Download, FileUp, HeartPulse, Loader2, RefreshCw, ShieldCheck, Upload, Users, Database, X } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { toast } from "@/components/ui/sonner";
import { downloadDataExport, getDataExportSummary, restoreDataBackup } from "@/lib/api";

const n = (v) => (v || 0).toLocaleString("en-IN");

const FORMATS = [
  { key: "zip", label: "ZIP (CSV + JSON)" },
  { key: "xlsx", label: "Excel (.xlsx)" },
  { key: "json", label: "JSON" },
];

const SCOPES = [
  {
    scope: "staff",
    title: "Staff Data",
    icon: Users,
    tone: "text-sky-700 bg-sky-100",
    stat: (s) => `${n(s?.employees)} employees · ${n(s?.staff_accounts)} accounts`,
    items: "Employees, doctor profiles, departments, attendance, clock days, shifts, absences, payslips",
  },
  {
    scope: "patients",
    title: "Patients Data",
    icon: HeartPulse,
    tone: "text-emerald-700 bg-emerald-100",
    stat: (s) => `${n(s?.patients)} patients · ${n(s?.past_clients)} past clients`,
    items: "Patients, activity, appointments, sessions, reviews, diet, rehab, Zumba, Fitness, payments, bills, feedback, past data",
  },
  {
    scope: "all",
    title: "Whole Data (Staff + Patients)",
    icon: Database,
    tone: "text-purple-700 bg-purple-100",
    stat: (s) => `${n((s?.employees || 0) + (s?.patients || 0))} records`,
    items: "Everything above in one file",
  },
];

// A failed blob request carries its JSON error as a Blob; read it back into `detail`.
const readBlobError = async (e) => {
  const data = e?.response?.data;
  if (data && typeof data.text === "function") {
    try {
      const parsed = JSON.parse(await data.text());
      return { ...e, response: { ...e.response, data: parsed } };
    } catch { /* not JSON */ }
  }
  return e;
};

/**
 * Developer Access > Backup: the whole Staff and Patients record down as ZIP / Excel / JSON,
 * and back up from any of those. Upload is a merge — each row matched on its id and updated,
 * new rows added, nothing deleted — and always runs as a dry run first, so what it will do is
 * read before anything is written. No login credentials go out or come in.
 *
 * `onRefused` is the zone's own error handler: a refused password locks the zone.
 */
export const DeveloperBackup = ({ devPassword, onRefused }) => {
  const [summary, setSummary] = useState(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [format, setFormat] = useState("zip");
  const [busy, setBusy] = useState("");
  const [file, setFile] = useState(null);
  const [preview, setPreview] = useState(null);
  const [result, setResult] = useState(null);
  const [checking, setChecking] = useState(false);
  const [restoring, setRestoring] = useState(false);
  const inputRef = useRef(null);

  const fail = (e, fallback) => {
    if (!e?.response?.data?.detail) e = { ...e, response: { ...e?.response, data: { detail: fallback } } };
    onRefused(e);
  };

  useEffect(() => {
    if (!devPassword) return;
    let live = true;
    getDataExportSummary(devPassword)
      .then((r) => { if (live) setSummary(r); })
      .catch((e) => { if (live) fail(e, "Could not load backup counts"); });
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [devPassword, reloadKey]);

  const download = async (scope) => {
    setBusy(scope);
    try {
      const { blob, filename } = await downloadDataExport(devPassword, scope, format);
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
      fail(await readBlobError(e), "Could not download the backup");
    } finally {
      setBusy("");
    }
  };

  const pick = async (f) => {
    setResult(null);
    setPreview(null);
    setFile(f || null);
    if (!f) return;
    setChecking(true);
    try {
      setPreview(await restoreDataBackup(devPassword, f, true));
    } catch (e) {
      setFile(null);
      fail(e, e?.response?.status === 413 ? "File is too large to upload" : "Could not read the file");
    } finally {
      setChecking(false);
      if (inputRef.current) inputRef.current.value = "";
    }
  };

  const restore = async () => {
    if (!file || !preview) return;
    const t = preview.totals;
    const ok = window.confirm(
      `Restore data from ${file.name}?\n\n${n(t.inserted)} new rows will be added and ${n(t.updated)} existing rows updated with the file's values.\nNothing is deleted. Login credentials are not touched.\n\nThis cannot be undone — download a backup first if unsure.`,
    );
    if (!ok) return;
    setRestoring(true);
    try {
      const r = await restoreDataBackup(devPassword, file, false);
      setResult(r);
      setPreview(null);
      setFile(null);
      if (r.totals.errors) toast.warning(`Restored with ${n(r.totals.errors)} row errors`);
      else toast.success(`Restored: ${n(r.totals.inserted)} added, ${n(r.totals.updated)} updated`);
      setReloadKey((k) => k + 1);
    } catch (e) {
      fail(e, "Restore failed");
    } finally {
      setRestoring(false);
    }
  };

  const report = result || preview;

  return (
    <div className="space-y-5" data-testid="developer-backup">
      <div className="flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50/70 px-3 py-2.5 text-xs text-amber-800">
        <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0" />
        <p>
          No login credentials go out or come in — no passwords, OTP, 2FA, tokens, staff login emails or Client Portal
          logins. Files still hold personal data (phone, address, Aadhaar, PAN, bank, medical notes): store them safely.
        </p>
      </div>

      <Card data-testid="backup-download-card">
        <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-3 space-y-0">
          <CardTitle className="flex items-center gap-2 text-base">
            <DatabaseBackup className="h-4 w-4 text-emerald-600" /> Download Backup
          </CardTitle>
          <div className="flex items-center gap-2">
            <div className="flex flex-wrap gap-1 rounded-lg bg-slate-100 p-1" data-testid="backup-format">
              {FORMATS.map((f) => (
                <button
                  key={f.key}
                  type="button"
                  onClick={() => setFormat(f.key)}
                  className={`rounded-md px-2.5 py-1 text-xs font-semibold transition ${format === f.key ? "bg-white text-emerald-700 shadow-sm" : "text-slate-500 hover:bg-white/60"}`}
                  data-testid={`backup-format-${f.key}`}
                >
                  {f.label}
                </button>
              ))}
            </div>
            <button
              type="button"
              onClick={() => setReloadKey((k) => k + 1)}
              className="rounded-md p-1.5 text-sky-600 hover:text-sky-700"
              title="Refresh counts"
              aria-label="Refresh counts"
            >
              <RefreshCw className="h-4 w-4" />
            </button>
          </div>
        </CardHeader>
        <CardContent>
          <div className="divide-y divide-slate-100 overflow-hidden rounded-lg border border-slate-200">
            {SCOPES.map((s) => {
              const Icon = s.icon;
              const loading = busy === s.scope;
              return (
                <div key={s.scope} className="flex flex-wrap items-center justify-between gap-3 px-4 py-3" data-testid={`backup-row-${s.scope}`}>
                  <div className="flex min-w-0 items-center gap-3">
                    <span className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-md ${s.tone}`}>
                      <Icon className="h-5 w-5" />
                    </span>
                    <div className="min-w-0">
                      <p className="text-sm font-semibold text-slate-800">
                        {s.title} <span className="ml-1 text-xs font-medium tabular-nums text-slate-400">{summary ? s.stat(summary) : "…"}</span>
                      </p>
                      <p className="text-xs text-slate-500">{s.items}</p>
                    </div>
                  </div>
                  <Button
                    size="sm"
                    onClick={() => download(s.scope)}
                    disabled={!!busy}
                    className="w-44 justify-center gap-1.5 bg-emerald-600 text-white hover:bg-emerald-700"
                    data-testid={`backup-download-${s.scope}`}
                  >
                    {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Download className="h-4 w-4" />}
                    {loading ? "Preparing…" : `Download ${format === "xlsx" ? "Excel" : format.toUpperCase()}`}
                  </Button>
                </div>
              );
            })}
          </div>
        </CardContent>
      </Card>

      <Card data-testid="backup-upload-card">
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-base">
            <Upload className="h-4 w-4 text-sky-600" /> Upload / Restore Data
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          <button
            type="button"
            onClick={() => inputRef.current?.click()}
            onDragOver={(e) => e.preventDefault()}
            onDrop={(e) => { e.preventDefault(); pick(e.dataTransfer.files?.[0]); }}
            disabled={checking || restoring}
            className="flex w-full flex-col items-center justify-center gap-1.5 rounded-lg border-2 border-dashed border-slate-300 bg-slate-50 px-4 py-6 text-center transition hover:border-sky-400 hover:bg-sky-50/50"
            data-testid="backup-upload-drop"
          >
            {checking ? <Loader2 className="h-6 w-6 animate-spin text-sky-600" /> : <FileUp className="h-6 w-6 text-sky-600" />}
            <span className="text-sm font-semibold text-slate-700">
              {checking ? "Reading file…" : file ? file.name : "Choose or drop a backup file"}
            </span>
            <span className="text-xs text-slate-500">.zip (CSV / JSON / Excel inside) · .json · .csv · .xlsx — up to 500 MB</span>
          </button>
          <input
            ref={inputRef}
            type="file"
            accept=".zip,.json,.csv,.xlsx,.xlsm"
            className="hidden"
            onChange={(e) => pick(e.target.files?.[0])}
            data-testid="backup-upload-input"
          />
          <p className="text-xs text-slate-500">
            Merge only: rows are matched by their id and updated, new rows are added, nothing is deleted. A CSV / Excel sheet is
            matched to its table by file or sheet name (e.g. <span className="font-mono">employees.csv</span>, <span className="font-mono">patients.csv</span>).
            Logins are never created; existing ones only get name / branch updates.
          </p>

          {report && (
            <div className="space-y-3" data-testid="backup-report">
              <p className="text-sm font-semibold text-slate-800">
                {result ? "Restore result" : "Preview — nothing written yet"}
                <span className="ml-2 text-xs font-medium text-slate-500">
                  {n(report.totals.rows)} rows · {n(report.totals.inserted)} new · {n(report.totals.updated)} update · {n(report.totals.skipped)} skipped
                  {report.totals.errors ? ` · ${n(report.totals.errors)} errors` : ""}
                </span>
              </p>
              <div className="overflow-x-auto rounded-lg border border-slate-200">
                <table className="w-full text-xs">
                  <thead className="bg-slate-100 text-left text-[11px] uppercase tracking-wide text-slate-500">
                    <tr>
                      <th className="px-3 py-2">Table</th>
                      <th className="px-3 py-2 text-right">Rows</th>
                      <th className="px-3 py-2 text-right">New</th>
                      <th className="px-3 py-2 text-right">Update</th>
                      <th className="px-3 py-2 text-right">Skipped</th>
                      <th className="px-3 py-2">Note</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {report.tables.map((t) => (
                      <tr key={t.table} className={t.collection ? "" : "text-slate-400"}>
                        <td className="px-3 py-1.5 font-medium text-slate-700">{t.table}</td>
                        <td className="px-3 py-1.5 text-right tabular-nums">{n(t.rows)}</td>
                        <td className="px-3 py-1.5 text-right tabular-nums text-emerald-700">{n(t.inserted)}</td>
                        <td className="px-3 py-1.5 text-right tabular-nums text-sky-700">{n(t.updated)}</td>
                        <td className="px-3 py-1.5 text-right tabular-nums text-amber-700">{n(t.skipped)}</td>
                        <td className="px-3 py-1.5 text-slate-500">{t.errors ? `${n(t.errors)} errors. ` : ""}{t.note}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {preview && (
                <div className="flex flex-wrap justify-end gap-2">
                  <Button variant="outline" size="sm" onClick={() => pick(null)} disabled={restoring}>
                    <X className="mr-1 h-4 w-4" /> Clear
                  </Button>
                  <Button
                    size="sm"
                    onClick={restore}
                    disabled={restoring || !(preview.totals.inserted + preview.totals.updated)}
                    className="w-44 justify-center gap-1.5 bg-sky-600 text-white hover:bg-sky-700"
                    data-testid="backup-restore-btn"
                  >
                    {restoring ? <Loader2 className="h-4 w-4 animate-spin" /> : <Upload className="h-4 w-4" />}
                    {restoring ? "Restoring…" : "Restore Data"}
                  </Button>
                </div>
              )}
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
};
