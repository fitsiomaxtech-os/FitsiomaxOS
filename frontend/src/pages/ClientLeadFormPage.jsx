import { useEffect, useState } from "react";
import axios from "axios";
import { useParams } from "react-router-dom";
import { CheckCircle2, Loader2, XCircle } from "lucide-react";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";

const BACKEND_URL = process.env.REACT_APP_BACKEND_URL;

const BLANK = {
  name: "", phone: "", alternative_phone: "", email: "", address: "", city: "", state: "",
  condition: "", months_of_pain: "", age: "", gender: "", occupation: "",
};
const GENDERS = ["Male", "Female", "Other"];
const GRID = "grid grid-cols-2 gap-x-3 gap-y-3 sm:gap-x-4";
const WIDE = "col-span-2";

/**
 * Public, no login (/lead-form/<token>): the Add New Lead popup's Lead Details, sent to the
 * patient from Branch Admin > Leads toolbar > Share link. Sending it files the lead on that
 * branch, once -- see routers/v3_lead_form_links.py.
 */
export const ClientLeadFormPage = () => {
  const { token } = useParams();
  const [state, setState] = useState("loading"); // loading | open | done | submitted | invalid
  const [branchName, setBranchName] = useState("");
  const [form, setForm] = useState(BLANK);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    document.title = "New Patient Form · Fitsiomax";
    axios
      .get(`${BACKEND_URL}/api/v3/public/lead-form/${token}`)
      .then(({ data }) => {
        setBranchName(data.branch_name || "");
        setState(data.status === "open" ? "open" : "submitted");
      })
      .catch(() => setState("invalid"));
  }, [token]);

  const set = (k, v) => setForm((p) => ({ ...p, [k]: v }));

  const submit = async (e) => {
    e.preventDefault();
    if (sending) return;
    if (!form.name.trim()) { setError("Please enter your name"); return; }
    if (!/^\d{10}$/.test(form.phone)) { setError("Phone must be exactly 10 digits"); return; }
    setSending(true);
    setError("");
    try {
      await axios.post(`${BACKEND_URL}/api/v3/public/lead-form/${token}`, form);
      setState("done");
      window.scrollTo({ top: 0 });
    } catch (err) {
      if (err?.response?.status === 409) setState("submitted");
      else setError(typeof err?.response?.data?.detail === "string" ? err.response.data.detail : "Couldn't send the form. Please check your connection and try again.");
    } finally {
      setSending(false);
    }
  };

  const Notice = ({ icon: Icon, tone, title, text }) => (
    <div className="flex min-h-screen items-center justify-center bg-slate-100 px-4">
      <div className="w-full max-w-md rounded-[4px] bg-white p-8 text-center shadow-sm" data-testid={`client-lead-form-${state}`}>
        <img src="/logo-icon-192.png" alt="Fitsiomax" className="mx-auto h-14 w-14 object-contain" />
        <Icon className={`mx-auto mt-4 h-10 w-10 ${tone}`} />
        <p className="mt-3 text-lg font-semibold text-slate-800">{title}</p>
        <p className="mt-1 text-sm text-slate-500">{text}</p>
      </div>
    </div>
  );

  if (state === "loading") {
    return <div className="flex min-h-screen items-center justify-center bg-slate-100 text-slate-400"><Loader2 className="h-6 w-6 animate-spin" /></div>;
  }
  if (state === "invalid") return <Notice icon={XCircle} tone="text-rose-500" title="Link not valid" text="This form link is not valid. Please ask the clinic for a new one." />;
  if (state === "done") return <Notice icon={CheckCircle2} tone="text-emerald-500" title="Thank you!" text="Your details have been sent. Our team will contact you shortly." />;
  if (state === "submitted") return <Notice icon={CheckCircle2} tone="text-emerald-500" title="Already submitted" text="This form has already been filled. Contact the clinic if you need to change anything." />;

  const field = (label, key, props = {}, wide = false) => (
    <div className={`space-y-1 ${wide ? WIDE : ""}`}>
      <label className="block text-xs font-medium text-slate-700 sm:text-sm">{label}</label>
      <Input
        value={form[key]}
        onChange={(e) => set(key, props.digits ? e.target.value.replace(/\D/g, "").slice(0, props.digits) : e.target.value)}
        className="h-9 text-sm"
        inputMode={props.digits ? "numeric" : undefined}
        type={props.type || "text"}
        placeholder={props.placeholder}
        data-testid={`client-lead-form-${key}`}
      />
    </div>
  );

  return (
    <div className="min-h-screen bg-slate-100 px-3 py-6 sm:px-4 sm:py-10">
      <form onSubmit={submit} className="mx-auto w-full max-w-2xl overflow-hidden rounded-xl bg-white shadow-lg" data-testid="client-lead-form">
        <div className="flex items-center gap-3 bg-[#0284C7] px-5 py-4">
          <img src="/logo-icon-192.png" alt="Fitsiomax" className="h-9 w-9 rounded-md bg-white object-contain p-0.5" />
          <div className="min-w-0">
            <p className="text-base font-semibold text-white">New Patient Form</p>
            <p className="truncate text-xs text-white/80">{branchName ? `Fitsiomax · ${branchName}` : "Fitsiomax"}</p>
          </div>
        </div>

        <div className="space-y-5 px-5 py-5">
          <div className={GRID}>
            {field("Name *", "name", {}, true)}
            {field("Phone *", "phone", { digits: 10, type: "tel", placeholder: "10-digit number" })}
            {field("Alternative Phone", "alternative_phone", { digits: 10, type: "tel" })}
            {field("Email", "email", { type: "email" }, true)}
            {field("Address", "address", {}, true)}
            {field("City", "city")}
            {field("State", "state")}
          </div>

          <div className={GRID}>
            {field("Condition / Pain Area", "condition", {}, true)}
            {field("Months of Pain", "months_of_pain", { digits: 3 })}
            {field("Age", "age", { digits: 3 })}
            <div className={`space-y-1 ${WIDE}`}>
              <label className="block text-xs font-medium text-slate-700 sm:text-sm">Gender</label>
              <div className="grid grid-cols-3 gap-2">
                {GENDERS.map((g) => (
                  <button
                    key={g}
                    type="button"
                    onClick={() => set("gender", form.gender === g ? "" : g)}
                    className={`h-9 rounded-md border text-sm transition ${form.gender === g ? "border-sky-600 bg-sky-50 font-semibold text-sky-700" : "border-slate-200 text-slate-600 hover:border-slate-300"}`}
                    data-testid={`client-lead-form-gender-${g.toLowerCase()}`}
                  >
                    {g}
                  </button>
                ))}
              </div>
            </div>
            {field("Occupation", "occupation", {}, true)}
          </div>

          {error && <p className="rounded-md bg-rose-50 px-3 py-2 text-sm text-rose-600" data-testid="client-lead-form-error">{error}</p>}

          <Button type="submit" disabled={sending} className="h-10 w-full bg-[#0284C7] text-white hover:bg-sky-700" data-testid="client-lead-form-submit">
            {sending ? "Sending…" : "Submit"}
          </Button>
        </div>
      </form>
    </div>
  );
};

export default ClientLeadFormPage;
