import type { FormEvent, ReactNode } from "react";
import { useId, useState } from "react";
import { Button, Mark, PageTitle, Panel, Problem } from "../components/ui";
import { ApiError, post, useGet } from "../lib/api";
import { plural } from "../lib/format";
import { useLive } from "../lib/live";
import { Link, navigate } from "../lib/router";
import type { Budgets, Diagnostics, Job, Mode, NewInvestigation as Asked, RepositoryReport } from "../lib/types";

const MODES: { mode: Mode; title: string; text: string }[] = [
  { mode: "reproduce", title: "Reproduce", text: "Runs the command in two new containers and compares the failures. Uses no model." },
  { mode: "diagnose", title: "Diagnose", text: "Then a local model proposes causes and tests them in separate containers." },
  { mode: "repair", title: "Repair", text: "Then it writes a patch, which is checked from scratch. The patch is saved, never applied." },
];

type LimitName = keyof Budgets | "timeout_seconds";
const LIMITS: { name: LimitName; label: string; from: Mode; start: string; min: number; max: number; unit?: string }[] = [
  { name: "timeout_seconds", label: "Time for each command", from: "reproduce", start: "300", min: 1, max: 7200, unit: "s" },
  { name: "cpus", label: "CPUs per container", from: "reproduce", start: "2", min: 0.5, max: 32 },
  { name: "memory_mb", label: "Memory per container", from: "reproduce", start: "", min: 256, max: 262144, unit: "MB" },
  { name: "disk_mb", label: "Disk per container", from: "reproduce", start: "8192", min: 512, max: 262144, unit: "MB" },
  { name: "max_minutes", label: "Total time, and again for a repair", from: "diagnose", start: "30", min: 1, max: 240, unit: "min" },
  { name: "max_tokens", label: "Tokens, and again for a repair", from: "diagnose", start: "250000", min: 10000, max: 5000000 },
  { name: "max_rounds", label: "Rounds of changes", from: "diagnose", start: "6", min: 1, max: 30 },
  { name: "max_experiments", label: "Changes to try", from: "diagnose", start: "12", min: 1, max: 50 },
  { name: "max_observations", label: "Observations", from: "diagnose", start: "8", min: 1, max: 50 },
  { name: "experiment_seconds", label: "Time for each experiment", from: "diagnose", start: "300", min: 5, max: 3600, unit: "s" },
  { name: "at_once", label: "Containers at once", from: "diagnose", start: "2", min: 1, max: 4 },
  { name: "max_repairs", label: "Patches to verify", from: "repair", start: "3", min: 1, max: 10 },
];
const ORDER: Mode[] = ["reproduce", "diagnose", "repair"];

const START = {
  path: "", folder: ".", command: "", expected: "", setup: "", regression: "", acceptance: "", model: "",
  mode: "reproduce" as Mode, setupBy: "found" as "found" | "given" | "none", regressionBy: "found" as "found" | "given" | "none",
  limits: Object.fromEntries(LIMITS.map(({ name, start }) => [name, start])) as Record<LimitName, string>,
};

/** Fields that have another name in the form. */
const FIELDS: Record<string, string> = { expected_error: "expected" };

const lines = (text: string) => text.split("\n").map((line) => line.trim()).filter(Boolean);
const chosen = (by: "found" | "given" | "none", text: string) => (by === "found" ? null : by === "none" ? [] : lines(text));

/** What is missing, by field. The server checks everything again, and more. */
function check(form: typeof START, model: string): Record<string, string> {
  const wrong: Record<string, string> = {};
  if (!/^(\/|~\/)/.test(form.path.trim())) wrong.path = "Give the full path, starting with / or ~/.";
  if (!form.command.trim()) wrong.command = "Give the command that fails.";
  if (form.setupBy === "given" && !lines(form.setup).length) wrong.setup = "Give at least one command, or choose another option.";
  if (form.regressionBy === "given" && !lines(form.regression).length) wrong.regression = "Give at least one command, or choose another option.";
  if (form.mode !== "reproduce" && !model) wrong.model = "Choose a model.";
  for (const { name, min, max } of LIMITS) {
    const text = form.limits[name];
    if (name === "memory_mb" && !text) continue;
    if (!text || !(Number(text) >= min && Number(text) <= max)) wrong[name] = `Between ${min} and ${max}.`;
  }
  return wrong;
}

export function NewInvestigation() {
  const { job } = useLive();
  const system = useGet<Diagnostics>("/api/diagnostics");
  const [form, setForm] = useState(START);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const [found, setFound] = useState<{ of: string; report: RepositoryReport } | null>(null);
  const change = (part: Partial<typeof START>) => {
    setForm((old) => ({ ...old, ...part }));
    // What was wrong with a field is no longer known once it changes.
    const changed = new Set([...Object.keys(part), ...("limits" in part ? LIMITS.map(({ name }) => name) : [])]);
    setErrors((old) => Object.fromEntries(Object.entries(old).filter(([name]) => !changed.has(FIELDS[name] ?? name))));
  };

  const models = system.data?.ollama.models.filter((one) => one.tools !== false) ?? [];
  const model = form.model || models[0]?.name || "";
  const place = `${form.path.trim()}\n${form.folder.trim()}`;
  const report = found?.of === place ? found.report : null;

  const fail = (error: unknown) => {
    if (!(error instanceof ApiError)) return setProblem(String(error));
    const fields = Object.fromEntries(Object.entries(error.fields).map(([name, text]) => [name.replace("budgets.", "").split(".")[0] ?? name, text]));
    setErrors(fields);
    setProblem(error.message);
  };
  const look = async () => {
    setErrors({});
    setProblem("");
    if (!/^(\/|~\/)/.test(form.path.trim())) return setErrors({ path: "Give the full path, starting with / or ~/." });
    setBusy(true);
    try {
      setFound({ of: place, report: await post<RepositoryReport>("/api/repositories/check", { path: form.path, folder: form.folder.trim() || "." }) });
    } catch (error) {
      fail(error);
    } finally {
      setBusy(false);
    }
  };
  const start = async (event: FormEvent) => {
    event.preventDefault();
    const wrong = check(form, model);
    setErrors(wrong);
    setProblem(Object.keys(wrong).length ? "Some fields need your attention." : "");
    if (Object.keys(wrong).length) return;
    const { timeout_seconds, memory_mb, ...rest } = form.limits;
    const numbers = Object.fromEntries(Object.entries(rest).map(([name, text]) => [name, Number(text)]));
    const asked: Asked = {
      path: form.path, folder: form.folder.trim() || ".", mode: form.mode, command: form.command.trim(),
      setup: chosen(form.setupBy, form.setup), expected_error: form.expected.trim(),
      regression: chosen(form.regressionBy, form.regression), acceptance: lines(form.acceptance),
      timeout_seconds: Number(timeout_seconds), model: form.mode === "reproduce" ? null : model,
      budgets: { ...numbers, memory_mb: memory_mb ? Number(memory_mb) : null } as Budgets,
    };
    setBusy(true);
    try {
      await post<Job>("/api/investigations", asked);
      navigate("/live");
    } catch (error) {
      fail(error);
      setBusy(false);
    }
  };

  const looking = form.mode !== "reproduce" && !system.data && !system.error;
  const docker = system.data?.docker;
  const limitErrors = LIMITS.some(({ name }) => errors[name]);
  return (
    <form onSubmit={(event) => void start(event)} noValidate className="max-w-4xl">
      <PageTitle title="New investigation" intro="Newcomer copies the files that Git tracks into containers. Your repository is only read." />
      <div className="space-y-5">
        {job?.active && <Problem action={<Link href={job.investigation_id ? `/investigations/${job.investigation_id}` : "/live"} className="text-model underline">Watch it</Link>}>An investigation of {job.repo} is running. Only one can run at a time.</Problem>}
        {docker && !docker.available && <Problem>{docker.problem}</Problem>}
        <Panel title="Project">
          <div className="space-y-4">
            <Field label="Repository" error={errors.path} hint="The full path of the root of a Git repository on this computer.">
              {(props) => (
                <div className="flex gap-2">
                  <input {...props} className="field font-mono" placeholder="~/code/my-project" spellCheck={false} value={form.path} onChange={(event) => change({ path: event.target.value })} />
                  <Button onClick={() => void look()} disabled={busy || !form.path.trim()}>Check</Button>
                </div>
              )}
            </Field>
            {report && (
              <div className="rounded-md border border-line bg-ground p-3 text-[13px]">
                <Mark tone="good">{report.name}: {plural(report.files, "tracked file")}{report.languages.length > 0 && `, ${report.languages.join(" and ")}`}</Mark>
                {report.warnings.map((text) => <p key={text} className="mt-1 text-soft">{text}</p>)}
              </div>
            )}
            <Field label="Failing command" error={errors.command} hint="It runs only inside containers.">
              {(props) => <input {...props} className="field font-mono" placeholder="python -m pytest tests/test_dates.py" spellCheck={false} value={form.command} onChange={(event) => change({ command: event.target.value })} />}
            </Field>
            <Field label="Expected error" optional error={errors.expected_error} hint="Part of the message that you see. It makes sure that the right failure is investigated.">
              {(props) => <input {...props} className="field font-mono" placeholder="KeyError: 'date'" spellCheck={false} value={form.expected} onChange={(event) => change({ expected: event.target.value })} />}
            </Field>
          </div>
        </Panel>
        <Panel title="How far to go">
          <fieldset>
            <legend className="sr-only">Mode</legend>
            <div className="grid gap-3 md:grid-cols-3">
              {MODES.map(({ mode, title, text }) => (
                <label key={mode} className={`cursor-pointer rounded-md border p-3 has-focus-visible:outline-2 has-focus-visible:outline-model ${form.mode === mode ? "border-model bg-model/10" : "border-line-strong hover:border-soft"}`}>
                  <input type="radio" name="mode" className="sr-only" checked={form.mode === mode} onChange={() => change({ mode })} />
                  <span className="text-sm font-medium">{title}</span><span className="mt-1 block text-[13px] text-soft">{text}</span>
                </label>
              ))}
            </div>
          </fieldset>
          {form.mode !== "reproduce" && (
            <div className="mt-4 max-w-md">
              <Field label="Local model" error={errors.model} hint={system.data?.ollama.problem || "Parts of the project's code and outputs are sent to this model server on your computer. Models that run in Ollama's cloud are not offered."}>
                {(props) => (
                  <select {...props} className="field" value={model} onChange={(event) => change({ model: event.target.value })}>
                    {!models.length && <option value="">{system.data ? "No usable model found" : "Looking for models"}</option>}
                    {models.map((one) => <option key={one.name} value={one.name}>{one.name}{one.parameters && ` (${one.parameters})`}</option>)}
                  </select>
                )}
              </Field>
            </div>
          )}
        </Panel>
        <Section title="Setup and checks" note="Found in the project's files unless you change it" open={Boolean(errors.setup ?? errors.regression ?? errors.acceptance ?? errors.folder)}>
          <Choice label="Setup" name="setup" by={form.setupBy} text={form.setup} error={errors.setup} none="Run nothing first"
            found={report ? (report.setup ? report.setup.join("\n") || "Nothing is needed." : report.setup_note) : ""}
            onBy={(setupBy) => change({ setupBy })} onText={(setup) => change({ setup })} placeholder={"pip install -r requirements.txt"} />
          <Choice label="Regression commands" name="regression" by={form.regressionBy} text={form.regression} error={errors.regression} none="None, so no repair can be verified"
            found={report ? report.regression.join("\n") || "No tests were found, so a repair could not be verified." : ""}
            onBy={(regressionBy) => change({ regressionBy })} onText={(regression) => change({ regression })} placeholder={"python -m pytest"} />
          <Field label="Behavioral acceptance commands" optional error={errors.acceptance} hint="One per line. Each must succeed with a repair, also if it fails now. The model doesn't see them before one has rejected a repair.">
            {(props) => <textarea {...props} rows={2} className="field font-mono" spellCheck={false} value={form.acceptance} onChange={(event) => change({ acceptance: event.target.value })} />}
          </Field>
          <Field label="Folder" error={errors.folder} hint="Where every command starts, inside the repository.">
            {(props) => <input {...props} className="field font-mono" spellCheck={false} value={form.folder} onChange={(event) => change({ folder: event.target.value })} />}
          </Field>
        </Section>
        <Section title="Limits" note="The defaults suit most projects" open={limitErrors}>
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {LIMITS.filter(({ from }) => ORDER.indexOf(from) <= ORDER.indexOf(form.mode)).map(({ name, label, unit, min, max }) => (
              <Field key={name} label={unit ? `${label} (${unit})` : label} error={errors[name]}>
                {(props) => <input {...props} type="number" min={min} max={max} step="any" className="field tabular-nums" placeholder={name === "memory_mb" ? "Automatic" : ""} value={form.limits[name]} onChange={(event) => change({ limits: { ...form.limits, [name]: event.target.value } })} />}
              </Field>
            ))}
          </div>
        </Section>
        {problem && <Problem>{problem}</Problem>}
        <div className="flex flex-wrap items-center gap-4">
          <Button look="primary" type="submit" disabled={busy || looking || job?.active}>{busy ? "Checking" : looking ? "Looking for models" : "Start investigation"}</Button>
          <p className="max-w-xl text-[13px] text-soft">The project&apos;s code runs in containers that can reach the internet, but not this computer or your network.</p>
        </div>
      </div>
    </form>
  );
}

interface InputProps { id: string; "aria-invalid": boolean; "aria-describedby": string }

function Field({ label, hint, error, optional = false, children }: {
  label: string; hint?: string; error?: string | undefined; optional?: boolean; children: (props: InputProps) => ReactNode;
}) {
  const id = useId();
  return (
    <div>
      <label htmlFor={id} className="mb-1.5 block text-sm font-medium">{label}{optional && <span className="ml-1.5 font-normal text-faint">optional</span>}</label>
      {children({ id, "aria-invalid": Boolean(error), "aria-describedby": `${id}-note` })}
      <p id={`${id}-note`} className={`mt-1 text-[13px] ${error ? "text-fail" : "text-soft"}`}>{error ?? hint}</p>
    </div>
  );
}

function Section({ title, note, open, children }: { title: string; note: string; open: boolean; children: ReactNode }) {
  return (
    <details open={open || undefined} className="group rounded-lg border border-line bg-panel">
      <summary className="flex min-h-12 items-center gap-3 px-4 py-2 marker:text-faint">
        <span className="text-[15px] font-semibold">{title}</span><span className="text-[13px] text-soft">{note}</span>
      </summary>
      <div className="space-y-5 border-t border-line p-4">{children}</div>
    </details>
  );
}

type By = "found" | "given" | "none";

function Choice({ label, name, by, text, found, none, error, placeholder, onBy, onText }: {
  label: string; name: string; by: By; text: string; found: string; none: string; error: string | undefined; placeholder: string;
  onBy: (by: By) => void; onText: (text: string) => void;
}) {
  const options: [By, string][] = [["found", "Find it in the project's files"], ["given", "Use these commands"], ["none", none]];
  return (
    <fieldset>
      <legend className="mb-2 text-sm font-medium">{label}</legend>
      <div className="space-y-1.5">
        {options.map(([value, title]) => (
          <div key={value}>
            <label className="flex w-fit cursor-pointer items-center gap-2.5 text-sm"><input type="radio" name={name} className="size-4 accent-model" checked={by === value} onChange={() => onBy(value)} /> {title}</label>
            {value === "found" && by === "found" && <pre className="ml-6.5 mt-1 whitespace-pre-wrap font-mono text-xs text-soft">{found || "Check the repository above to see what is found."}</pre>}
            {value === "given" && by === "given" && <textarea aria-label={`${label}, one command per line`} aria-invalid={Boolean(error)} rows={3} className="field mt-1.5 font-mono" placeholder={placeholder} spellCheck={false} value={text} onChange={(event) => onText(event.target.value)} />}
          </div>
        ))}
      </div>
      {error && <p className="mt-1 text-[13px] text-fail">{error}</p>}
    </fieldset>
  );
}
