/** Views of an investigation at one moment. The preview and the replay both use them. */
import { Check as CheckIcon, Circle, CircleAlert, CircleCheck, CircleDashed, CircleMinus, CircleX, ShieldCheck } from "lucide-react";
import type { ReactNode } from "react";
import type { ExperimentOutcome, HypothesisStatus, Moment, Trace, Verdict } from "../lib/trace";
import { parseDiff } from "../lib/trace";

const STATUS: Record<HypothesisStatus, { label: string; style: string; Icon: typeof Circle }> = {
  proposed: { label: "Proposed", style: "text-model", Icon: CircleDashed },
  supported: { label: "Supported", style: "text-ink", Icon: Circle },
  weakened: { label: "Weakened", style: "text-warn", Icon: CircleMinus },
  intervention_validated: { label: "Intervention-validated", style: "text-code", Icon: CircleCheck },
  target_resolved: { label: "Target resolved, needs review", style: "text-warn", Icon: CircleAlert },
  repair_verified: { label: "Repair verified", style: "text-code", Icon: ShieldCheck },
};

const OUTCOME: Record<ExperimentOutcome, string> = {
  target_passes: "Command passes",
  original_failure: "Same failure",
  different_failure: "Different failure",
  observed: "Observed",
  insufficient_evidence: "Not enough evidence",
  not_applied: "Not applied",
  timed_out: "Timed out",
  resource_limit: "Out of resources",
  invalid: "Invalid",
  infrastructure_error: "Container error",
};

const VERDICT: Record<Verdict, string> = {
  verified: "Verified",
  target_resolved: "Target resolved, needs review",
  rejected: "Rejected",
  inconclusive: "Inconclusive",
  error: "Error",
};

export function Empty({ children }: { children: ReactNode }) {
  return <p className="rounded-md border border-dashed border-line-strong px-4 py-8 text-center text-sm text-soft">{children}</p>;
}

export function HypothesisList({ moment }: { moment: Moment }) {
  return (
    <ul className="divide-y divide-line">
      {moment.hypotheses.map(({ hypothesis, status }) => {
        const { label, style, Icon } = STATUS[status];
        return (
          <li key={hypothesis.id} className="grid grid-cols-[2rem_1fr] gap-x-2 py-3.5 first:pt-0 last:pb-0">
            <span className="font-mono text-[13px] leading-6 text-faint">{hypothesis.id}</span>
            <div>
              <p className="text-sm leading-6">{hypothesis.statement}</p>
              <p className={`mt-1 flex items-center gap-1.5 text-[13px] font-medium ${style}`}>
                <Icon aria-hidden className="size-3.5 shrink-0" /> {label}
              </p>
            </div>
          </li>
        );
      })}
    </ul>
  );
}

/** Which experiment ran in which container, and when. */
export function ContainerTimeline({ trace, moment }: { trace: Trace; moment: Moment }) {
  if (trace.experiments.length === 0) return null;
  const start = Math.min(...trace.experiments.map((item) => item.queuedAt));
  const end = Math.max(...trace.experiments.map((item) => item.finishedAt));
  const length = Math.max(end - start, 1);
  const slots = [...new Set(trace.experiments.map((item) => item.slot))].sort((a, b) => a - b);
  const now = Math.min(Math.max(moment.event.at, start), end);

  return (
    // In a narrow place, the names of the containers go above the bars.
    <div className="@container">
      <div className="space-y-2">
        {slots.map((slot) => (
          <div key={slot} className="grid items-center gap-x-3 gap-y-1 @md:grid-cols-[5.75rem_1fr]">
            <span className="text-[13px] text-soft">Container {slot}</span>
            <div className="relative h-9 rounded bg-raised">
              {moment.experiments
                .filter(({ experiment, progress }) => experiment.slot === slot && (progress === "running" || progress === "finished"))
                .map(({ experiment, progress }) => {
                  const until = progress === "finished" ? experiment.finishedAt : now;
                  const color =
                    progress === "running" ? "border-model bg-model/15"
                    : experiment.met ? "border-code bg-code/20"
                    : "border-warn bg-warn/15";
                  return (
                    <div
                      key={experiment.id}
                      title={`${experiment.id}: ${experiment.action}, ${experiment.finishedAt - experiment.startedAt} s`}
                      className={`absolute inset-y-1 flex items-center overflow-hidden whitespace-nowrap rounded-sm border-l-2 px-1.5 font-mono text-xs transition-[width] duration-500 ${color}`}
                      style={{
                        left: `min(${((experiment.startedAt - start) / length) * 100}%, calc(100% - 14px))`,
                        width: `max(3px, calc(${((until - experiment.startedAt) / length) * 100}% - 2px))`,
                      }}
                    >
                      {/* In a long investigation, a short experiment has no room for its name. */}
                      {(experiment.finishedAt - experiment.startedAt) / length > 0.1 && experiment.id}
                    </div>
                  );
                })}
            </div>
          </div>
        ))}
      </div>
      <div className="mt-1.5 flex justify-between font-mono @md:pl-[6.5rem] text-xs text-faint">
        <span>{start} s</span>
        <span>{end} s</span>
      </div>
    </div>
  );
}

export function ExperimentList({ moment }: { moment: Moment }) {
  return (
    <ul className="divide-y divide-line">
      {moment.experiments
        .filter(({ progress }) => progress !== "hidden")
        .map(({ experiment, progress }) => (
          <li key={experiment.id} className="py-4 last:pb-0">
            <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
              <span className="font-mono text-[13px] text-faint">{experiment.id}</span>
              <span className="text-[13px] text-faint">tests {experiment.hypothesisId}</span>
              <span
                className={`ml-auto text-[13px] font-medium ${
                  progress !== "finished" ? "text-model" : experiment.met ? "text-code" : "text-warn"
                }`}
              >
                {progress === "finished" ? OUTCOME[experiment.outcome] : progress === "running" ? "Running" : "Waiting for a container"}
              </span>
            </div>
            <p className="mt-1 text-sm [overflow-wrap:anywhere]">{experiment.action}</p>
            <p className="mt-0.5 text-[13px] text-soft">Prediction: {experiment.prediction}</p>
            {progress === "finished" && (
              <>
                <p className="mt-2 text-[13px] text-soft">{experiment.reason}</p>
                <details className="mt-2 text-[13px]">
                  <summary className="w-fit py-1 text-soft hover:text-ink">Output</summary>
                  <pre className="mt-1 whitespace-pre-wrap rounded bg-ground p-3 font-mono text-xs leading-5 text-soft [overflow-wrap:anywhere]">
                    {experiment.output}
                  </pre>
                </details>
              </>
            )}
          </li>
        ))}
    </ul>
  );
}

const DIFF_STYLE = {
  file: "text-faint",
  hunk: "text-model",
  added: "bg-code/12 text-ink",
  removed: "bg-fail/12 text-ink",
  context: "text-soft",
};
const DIFF_SIGN = { file: "", hunk: "", added: "+", removed: "-", context: " " };

export function DiffView({ patch, compact = false }: { patch: string; compact?: boolean }) {
  const lines = parseDiff(patch).filter((line) => !compact || (line.kind !== "file" && line.kind !== "hunk"));
  return (
    <pre className="overflow-hidden rounded-md border border-line bg-ground py-2 font-mono text-xs leading-6">
      {lines.map((line, index) => (
        <div key={index} className={`grid grid-cols-[2.25rem_1.25rem_1fr] pr-3 ${DIFF_STYLE[line.kind]}`}>
          <span aria-hidden className="select-none pr-2 text-right text-faint">{line.after ?? line.before ?? ""}</span>
          <span className={line.kind === "added" ? "text-code" : line.kind === "removed" ? "text-fail" : ""}>
            {DIFF_SIGN[line.kind]}
          </span>
          <span className="whitespace-pre-wrap [overflow-wrap:anywhere]">{line.text}</span>
        </div>
      ))}
    </pre>
  );
}

export function CheckList({ moment, detailed = true }: { moment: Moment; detailed?: boolean }) {
  return (
    <ul className={`grid gap-x-6 gap-y-2.5 ${detailed ? "sm:grid-cols-2" : "grid-cols-2"}`}>
      {moment.checks.map((check) => (
        <li key={check.name} className="grid grid-cols-[1.25rem_1fr] text-sm">
          {check.result === "passed" ? (
            <CheckIcon aria-hidden className="mt-1 size-3.5 text-code" />
          ) : check.result === "failed" ? (
            <CircleX aria-hidden className="mt-1 size-3.5 text-fail" />
          ) : (
            <CircleMinus aria-hidden className="mt-1 size-3.5 text-warn" />
          )}
          <div>
            <span className="font-medium capitalize">{check.name}</span>
            <span className="sr-only"> {check.result}</span>
            {detailed && <span className="block [overflow-wrap:anywhere] text-[13px] text-soft">{check.detail}</span>}
          </div>
        </li>
      ))}
    </ul>
  );
}

function TestResult({ result }: { result: string }) {
  const color = result === "passed" ? "text-code" : result === "failed" ? "text-fail" : "text-soft";
  return <span className={color}>{result === "missing" ? "didn't run" : result}</span>;
}

export function TestTable({ trace }: { trace: Trace }) {
  if (!trace.verification) return null;
  const { tests, kept } = trace.verification;
  if (tests.length === 0) {
    return <p className="text-[13px] text-soft">{kept?.before ? "No test has another result than before." : "No test names could be read, so nothing can be compared."}</p>;
  }
  return (
    <table className="w-full text-left text-[13px]">
      <thead className="text-faint">
        <tr>
          <th scope="col" className="pb-2 font-normal">Test</th>
          <th scope="col" className="pb-2 pl-3 font-normal">Before</th>
          <th scope="col" className="pb-2 pl-3 font-normal">After</th>
        </tr>
      </thead>
      <tbody>
        {tests.map((test) => (
          <tr key={test.name} className="border-t border-line align-top">
            <td className="py-2 [overflow-wrap:anywhere]">{test.name}</td>
            <td className="py-2 pl-3"><TestResult result={test.before} /></td>
            <td className="py-2 pl-3"><TestResult result={test.after} /></td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function look(verdict: Verdict) {
  if (verdict === "verified") return { good: true, Icon: ShieldCheck };
  return { good: false, Icon: verdict === "target_resolved" ? CircleAlert : CircleX };
}

export function VerdictLabel({ verdict }: { verdict: Verdict }) {
  const { good, Icon } = look(verdict);
  return (
    <span className={`inline-flex items-center gap-1.5 font-medium ${good ? "text-code" : "text-warn"}`}>
      <Icon aria-hidden className="size-4" />
      {VERDICT[verdict]}
    </span>
  );
}

/** The end of an investigation. The numbers are counted from the compared tests. */
export function VerdictPanel({ trace }: { trace: Trace }) {
  const verification = trace.verification;
  if (!verification) return null;
  const { good, Icon } = look(verification.verdict);
  const count = (before: string) => verification.tests.filter((test) => test.before === before && test.after === "passed").length;
  const repaired = count("failed");
  const started = count("missing");
  const kept = verification.kept ?? {
    before: verification.tests.filter((test) => test.before === "passed").length,
    after: count("passed"),
  };
  return (
    <div className={`rounded-md border p-4 md:p-5 ${good ? "border-code/50 bg-code/10" : "border-warn/50 bg-warn/10"}`}>
      <p className={`flex items-center gap-3 text-2xl font-semibold tracking-tight ${good ? "text-code" : "text-warn"}`}>
        <Icon aria-hidden className="size-7 shrink-0" /> {VERDICT[verification.verdict]}
      </p>
      <p className="mt-2 flex flex-wrap gap-x-5 gap-y-1 text-sm font-medium">
        {repaired > 0 && <span>{repaired} failing {repaired === 1 ? "test" : "tests"} repaired</span>}
        {started > 0 && <span>{started} {started === 1 ? "test" : "tests"} that couldn&rsquo;t run before now {started === 1 ? "passes" : "pass"}</span>}
        <span>{kept.before > 0 ? `${kept.after} of ${kept.before} passing tests kept` : "No test is known to have passed before"}</span>
      </p>
      <p className="mt-2 text-sm text-soft">{verification.reason}</p>
    </div>
  );
}

/** What is fixed before anything runs. */
export function ContractView({ trace }: { trace: Trace }) {
  const { contract } = trace;
  const rows = [
    ["Setup", contract.setup.join(" && ")],
    ["Failing command", contract.command],
    ["Expected error", contract.expectedError],
    ["Time limit", `${contract.timeoutSeconds} s for each command`],
  ];
  return (
    <div>
      <p className="text-sm text-soft">
        The contract is fixed before anything else. The failure must be reproduced twice before any hypothesis.
      </p>
      <dl className="mt-4 divide-y divide-line border-y border-line text-sm">
        {rows.map(([term, value]) => (
          <div key={term} className="grid gap-x-4 py-3 sm:grid-cols-[9rem_1fr]">
            <dt className="text-soft">{term}</dt>
            <dd className="font-mono text-[13px] leading-6 [overflow-wrap:anywhere]">{value}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}
