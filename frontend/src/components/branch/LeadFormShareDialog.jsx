import { useCallback, useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { Check, Copy, ExternalLink, Link2, Loader2, MessageCircle, RefreshCw, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { toast } from "@/components/ui/sonner";
import { createLeadFormLink, leadFormLink } from "@/lib/api";

/**
 * Branch Admin > Leads toolbar > Share link: the Consultation Form's steps as a link a new
 * patient fills themselves (pages/ClientLeadFormPage), creating the lead. Opening this mints a fresh one-time link;
 * New Link mints another for the next patient. Copy, WhatsApp or Open it.
 */
export const LeadFormShareDialog = ({ branchId, department = null, onClose }) => {
  const [token, setToken] = useState("");
  const [busy, setBusy] = useState(true);
  const [copied, setCopied] = useState(false);

  const mint = useCallback(async () => {
    setBusy(true);
    setCopied(false);
    try {
      const { token: t } = await createLeadFormLink(branchId, department);
      setToken(t);
    } catch (e) {
      toast.error(e?.response?.data?.detail || "Couldn't create the link");
      onClose();
    } finally {
      setBusy(false);
    }
  }, [branchId, department, onClose]);

  useEffect(() => { mint(); }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const link = token ? leadFormLink(token) : "";
  const message = `Hi, please fill your Fitsiomax consultation form using this link:\n${link}`;

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(link);
      setCopied(true);
      toast.success("Link copied");
      setTimeout(() => setCopied(false), 1800);
    } catch {
      toast.error("Couldn't copy — select the link and copy it");
    }
  };

  return createPortal(
    <div className="fixed inset-0 z-[60] flex items-center justify-center bg-slate-900/40 p-4" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }} data-testid="lead-form-share">
      <div className="w-full max-w-md rounded-[4px] bg-white p-5 shadow-xl">
        <div className="flex items-start justify-between gap-3">
          <div>
            <p className="flex items-center gap-2 text-base font-semibold text-slate-800"><Link2 className="h-4 w-4 text-sky-600" />Consultation Form link — New Lead</p>
            <p className="mt-1 text-xs text-slate-500">
              The patient fills the Consultation Form; sending it creates the lead here with their form attached. One link per patient — use New Link for the next one.
            </p>
          </div>
          <button type="button" onClick={onClose} className="rounded-full p-1 text-slate-400 hover:bg-slate-100" aria-label="Close" data-testid="lead-form-share-close"><X className="h-4 w-4" /></button>
        </div>
        <div className="mt-4 flex items-center gap-2 rounded-[4px] border border-slate-200 bg-slate-50 px-3 py-2">
          {busy
            ? <span className="flex flex-1 items-center gap-2 text-xs text-slate-400"><Loader2 className="h-3.5 w-3.5 animate-spin" />Creating link…</span>
            : <input readOnly value={link} onFocus={(e) => e.target.select()} className="min-w-0 flex-1 bg-transparent text-xs text-slate-700 outline-none" data-testid="lead-form-share-link" />}
        </div>
        <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
          <Button type="button" variant="outline" size="sm" disabled={busy} onClick={copy} className="gap-1.5 rounded-[4px]" data-testid="lead-form-share-copy">
            {copied ? <Check className="h-4 w-4 text-emerald-600" /> : <Copy className="h-4 w-4" />}Copy
          </Button>
          <Button
            type="button"
            size="sm"
            disabled={busy}
            onClick={() => window.open(`https://wa.me/?text=${encodeURIComponent(message)}`, "_blank", "noopener")}
            className="gap-1.5 rounded-[4px] bg-emerald-600 hover:bg-emerald-700"
            data-testid="lead-form-share-whatsapp"
          >
            <MessageCircle className="h-4 w-4" />WhatsApp
          </Button>
          <Button type="button" variant="outline" size="sm" disabled={busy} onClick={() => window.open(link, "_blank", "noopener")} className="gap-1.5 rounded-[4px]" data-testid="lead-form-share-open">
            <ExternalLink className="h-4 w-4" />Open
          </Button>
          <Button type="button" variant="outline" size="sm" disabled={busy} onClick={mint} className="gap-1.5 rounded-[4px]" data-testid="lead-form-share-new">
            <RefreshCw className="h-4 w-4" />New Link
          </Button>
        </div>
      </div>
    </div>,
    document.body,
  );
};

export default LeadFormShareDialog;
