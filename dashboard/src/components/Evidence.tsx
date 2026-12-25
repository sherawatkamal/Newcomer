/** The parts of an investigation: what failed, what was tried, and what checked the repair. */
import { ShieldCheck } from "lucide-react";
import { changeText, duration, expectationText, plural, words } from "../lib/format";
import { Link } from "../lib/router";
import type { Change, Check, Detail, Execution, ExperimentState, RepairState, SuiteComparison } from "../lib/types";
import type { Shown } from "./OutputDialog";
import type { Tone } from "./ui";
import { Bullets, Code, Empty, Mark, StatusBadge, TextButton } from "./ui";

type Show = (output: Shown) => void;

const ROLES: Record<string, string> = { target: "Failing command", acceptance: "Acceptance", intervention: "Change" };
const exitText = (one: Execution) => (one.timed_out ? "timed out" : `exit code ${one.exit_code}`);

/** `brief`: without the commands, where the text around them already says what ran. */
export function Executions({ list, show, brief = false }: { list: Execution[]; show: Show; brief?: boolean }) {
  return (
    <ul className="space-y-1.5">
      {list.map((one) => (
        <li key={one.id} className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5 text-[13px]">
          {!brief && <Code>{one.command}</Code>}
          <span className={`whitespace-nowrap text-soft ${brief ? "" : "ml-auto"}`}>{ROLES[one.role] ?? words(one.role)}: {exitText(one)}, {duration(one.seconds)}</span>
          <TextButton onClick={() => show({ id: one.id, command: one.command })}>Output</TextButton>
        </li>
      ))}
    </ul>
  );
}

const RUN_TONES: Record<string, Tone> = { failed: "quiet", passed: "good", unfinished: "busy" };
const RUN_WORDS: Record<string, string> = { failed: "The command failed", passed: "The command passed", unfinished: "Running" };

export function Reproduction({ detail, show }: { detail: Detail; show: Show }) {
  const { runs, comparison } = detail.investigation;
  const running = detail.summary.result.status === "running";
  if (!runs.length) return <Empty>{running ? "Waiting for the first container." : "It never got that far."}</Empty>;
  const failure = runs.find((run) => run.fingerprint)?.fingerprint?.failures;
  return (
    <div className="space-y-5">
      <ul className="grid gap-4 xl:grid-cols-2">
        {runs.map((run) => (
          <li key={run.number} className="min-w-0 rounded-md border border-line p-3">
            <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-sm font-medium">Run {run.number}</h3>
              <Mark tone={run.status === "unfinished" && !running ? "quiet" : (RUN_TONES[run.status] ?? "warn")}>
                {run.status === "unfinished" && !running ? "Never finished" : (RUN_WORDS[run.status] ?? words(run.status))}
              </Mark>
            </div>
            <Executions list={run.executions} show={show} />
            {run.detail && <p className="mt-2 text-[13px] text-soft">{run.detail}</p>}
            {run.environment && (
              <p className="mt-2.5 text-xs text-faint">
                {[...Object.entries(run.environment.runtimes).map(([name, version]) => `${words(name)} ${version}`), run.environment.system].filter(Boolean).join(", ")}
              </p>
            )}
          </li>
        ))}
      </ul>
      {comparison && (
        <p className="text-sm">
          <Mark tone={comparison.result === "same" ? "good" : "warn"}>{comparison.result === "same" ? "Same failure in both" : words(comparison.result)}</Mark>
          <span className="mt-1 block text-[13px] text-soft">{comparison.reason}</span>
        </p>
      )}
      {failure && failure.length > 0 && (
        <div>
          <h3 className="mb-2 text-sm font-medium">What fails</h3>
          <ul className="space-y-2">
            {failure.slice(0, 5).map((one, index) => (
              <li key={index} className="border-l-2 border-fail pl-3 text-[13px]">
                {one.test && <span className="block font-mono text-xs text-soft [overflow-wrap:anywhere]">{one.test}</span>}
                <Code>{one.error_type ? `${one.error_type}: ` : ""}{one.raw_message || one.message}</Code>
                {one.location && <span className="block text-xs text-faint">{one.location.path}:{one.location.line}{one.location.function && `, in ${one.location.function}`}</span>}
              </li>
            ))}
          </ul>
          {failure.length > 5 && <p className="mt-2 text-[13px] text-soft">and {failure.length - 5} more</p>}
        </div>
      )}
    </div>
  );
}

const HYPOTHESIS: Record<string, { label: string; tone: Tone }> = {
  proposed: { label: "Proposed", tone: "quiet" },
  supported: { label: "Supported by observations", tone: "quiet" },
  weakened: { label: "Weakened", tone: "warn" },
  refuted: { label: "Refuted", tone: "warn" },
  intervention_validated: { label: "A change confirms it", tone: "good" },
  target_resolved: { label: "Target resolved, not verified", tone: "warn" },
  repair_verified: { label: "Its repair is verified", tone: "good" },
};

function ChangeView({ change }: { change: Change }) {
  if (change.kind !== "edit") return <Code>{changeText(change)}</Code>;
  return (
    <details className="text-[13px]">
      <summary className="w-fit"><Code>{changeText(change)}</Code></summary>
      <pre className="mt-1.5 rounded border border-line bg-ground py-1.5 font-mono text-xs leading-5">
        {change.old.split("\n").map((line, index) => <div key={`old${index}`} className="whitespace-pre-wrap bg-fail/12 px-3 [overflow-wrap:anywhere]"><span className="text-fail">- </span>{line}</div>)}
        {change.new.split("\n").map((line, index) => <div key={`new${index}`} className="whitespace-pre-wrap bg-code/12 px-3 [overflow-wrap:anywhere]"><span className="text-code">+ </span>{line}</div>)}
      </pre>
    </details>
  );
}

const PREDICTIONS: Record<string, { label: string; tone: Tone }> = {
  met: { label: "As predicted", tone: "good" },
  contradicted: { label: "Not as predicted", tone: "warn" },
  undecided: { label: "Decides nothing", tone: "quiet" },
};

function ExperimentItem({ state, running, show }: { state: ExperimentState; running: boolean; show: Show }) {
  const { experiment, result } = state;
  const { action, expectation, builds_on } = experiment.proposal;
  return (
    <li id={experiment.id} className="border-t border-line py-3">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="font-mono text-[13px] text-soft">{experiment.id}</span>
        <span className="text-[13px] text-faint">{action.kind === "observe" ? "Observation" : "Change"}{builds_on && `, builds on ${builds_on}`}</span>
        <span className="ml-auto">
          {result ? <Mark tone={PREDICTIONS[result.prediction]?.tone ?? "quiet"}>{PREDICTIONS[result.prediction]?.label}</Mark>
            : running ? <Mark tone="busy">{state.container ? "Running" : "Waiting for a container"}</Mark>
            : <Mark tone="quiet">Never finished</Mark>}
        </span>
      </div>
      <div className="mt-1.5 space-y-1">
        {action.changes.map((change, index) => <ChangeView key={index} change={change} />)}
        {action.kind === "observe" && <Code>{action.command}</Code>}
      </div>
      <p className="mt-1.5 text-[13px] text-soft">Predicts: {expectationText(expectation)}</p>
      {result && (
        <>
          <p className="mt-1 text-[13px]"><span className="font-medium">{words(result.outcome)}.</span> <span className="text-soft">{result.reason}</span></p>
          {result.evidence.map((one, index) => one.ref && one.ref.text && (
            <pre key={index} className="mt-2 whitespace-pre-wrap border-l-2 border-line-strong pl-3 font-mono text-xs leading-5 text-soft [overflow-wrap:anywhere]">{one.ref.text}</pre>
          ))}
          {result.violations.map((one) => <p key={one.reason} className="mt-1 text-[13px] text-warn">{one.reason}</p>)}
        </>
      )}
      {state.executions.length > 0 && <div className="mt-2.5"><Executions list={state.executions} show={show} brief /></div>}
    </li>
  );
}

export function Hypotheses({ detail, show }: { detail: Detail; show: Show }) {
  const { hypotheses, experiments, experiments_note } = detail.investigation;
  const running = detail.summary.result.status === "running";
  if (!hypotheses.length) {
    return <Empty>{detail.summary.mode === "reproduce" ? "This investigation only reproduced the failure." : running ? "The model has not proposed an explanation yet." : "No explanation was proposed."}</Empty>;
  }
  return (
    <div>
      <ul className="space-y-6">
        {hypotheses.map(({ hypothesis, status, reason, abandoned }) => {
          const known = HYPOTHESIS[status] ?? { label: words(status), tone: "quiet" as const };
          return (
            <li key={hypothesis.id}>
              <div className="flex flex-wrap items-start gap-x-3 gap-y-1">
                <span className="font-mono text-[13px] leading-6 text-model">{hypothesis.id}</span>
                <p className="min-w-0 flex-1 basis-60 text-sm font-medium leading-6 [overflow-wrap:anywhere]">{hypothesis.statement}</p>
                <Mark tone={known.tone}>{known.label}</Mark>
              </div>
              {reason && <p className="mt-1 text-[13px] text-soft">{reason}</p>}
              {abandoned && <p className="mt-1 text-[13px] text-soft">Given up by the model: {abandoned}</p>}
              <ul className="mt-3 pl-4">
                {experiments.filter((one) => one.experiment.proposal.hypothesis_id === hypothesis.id).map((one) => (
                  <ExperimentItem key={one.experiment.id} state={one} running={running} show={show} />
                ))}
              </ul>
            </li>
          );
        })}
      </ul>
      {experiments_note && <p className="mt-4 text-[13px] text-warn">{experiments_note}</p>}
    </div>
  );
}

const SOURCES = { given: "Written by hand", experiment: "The edits of a confirmed experiment, unchanged", model: "Written by the model" };

/** target_resolved in the words of the verifier. It must never look verified. */
export const verdictStatus = (verdict: string) =>
  verdict === "verified" ? "verified" as const
    : verdict === "target_resolved" || verdict === "verified_without_regression_tests" ? "target_resolved" as const
    : verdict === "rejected" ? "rejected" as const
    : verdict === "error" ? "error" as const
    : "inconclusive" as const;

export function RepairStatus({ state, running }: { state: RepairState; running: boolean }) {
  if (state.result) return <StatusBadge status={verdictStatus(state.result.verdict)} />;
  return running ? <Mark tone="busy">Being verified</Mark> : <Mark tone="quiet">Never verified</Mark>;
}

export function Repairs({ detail }: { detail: Detail }) {
  const { repairs, repairs_note, repair_outcome } = detail.investigation;
  const running = detail.summary.result.status === "running";
  if (!repairs.length) {
    const why = repair_outcome?.reason || repairs_note;
    return <Empty>{why || (detail.summary.mode !== "repair" ? "No repair was asked for." : running ? "No repair was proposed yet." : "No repair was proposed.")}</Empty>;
  }
  return (
    <ul className="divide-y divide-line">
      {repairs.map((state) => (
        <li key={state.candidate.id} className="relative py-4 first:pt-0 last:pb-0">
          <div className="flex flex-wrap items-center gap-3">
            <Link href={`/investigations/${detail.summary.id}/repairs/${state.candidate.id}`} className="font-mono text-sm text-model underline decoration-model/40 underline-offset-4 hover:decoration-model">
              {state.candidate.id}
            </Link>
            <span className="text-[13px] text-soft">{SOURCES[state.candidate.source]}{state.patch && `, ${plural(state.patch.lines, "line")} in ${state.patch.files.join(", ")}`}</span>
            <span className="ml-auto"><RepairStatus state={state} running={running} /></span>
          </div>
          <p className="mt-2 text-sm [overflow-wrap:anywhere]">{state.candidate.proposal.explanation}</p>
          {state.result && <p className="mt-1.5 text-[13px] text-soft">{state.result.reason}</p>}
          {state.result && <div className="mt-3"><Checks checks={state.result.checks} brief /></div>}
        </li>
      ))}
    </ul>
  );
}

const CHECKS: Record<Check["result"], { tone: Tone; label: string }> = {
  passed: { tone: "good", label: "passed" },
  failed: { tone: "bad", label: "failed" },
  unclear: { tone: "warn", label: "unclear" },
  unavailable: { tone: "warn", label: "not shown" },
};
const CHECK_NAMES: Record<string, string> = {
  policy: "Policy", patch: "Patch applies", setup: "Setup", environment: "Environment", target: "Failing command",
  regression: "Regression", acceptance: "Your acceptance check",
};

export function Checks({ checks, brief = false, show }: { checks: Check[]; brief?: boolean; show?: Show }) {
  return (
    <ul className={brief ? "flex flex-wrap gap-x-5 gap-y-1.5" : "divide-y divide-line"}>
      {checks.map((check, index) => {
        const { tone, label } = CHECKS[check.result];
        return (
          <li key={index} className={brief ? "" : "py-2.5 first:pt-0 last:pb-0"}>
            <Mark tone={tone}>{CHECK_NAMES[check.name] ?? words(check.name)}: {label}</Mark>
            {!brief && (
              <p className="mt-0.5 pl-5 text-[13px] text-soft [overflow-wrap:anywhere]">
                {check.detail}{" "}
                {check.execution_id && show && <TextButton onClick={() => show({ id: check.execution_id })}>Output</TextButton>}
              </p>
            )}
          </li>
        );
      })}
    </ul>
  );
}

const SUITES: Record<SuiteComparison["result"], { tone: Tone; label: string }> = {
  kept: { tone: "good", label: "The tests that passed still pass" },
  regressed: { tone: "bad", label: "Something broke" },
  unclear: { tone: "warn", label: "Unclear" },
  unproven: { tone: "warn", label: "No regression seen, but the tests could not be compared one by one" },
  nothing_to_keep: { tone: "warn", label: "Nothing passed before, so this shows nothing" },
};

function counts(run: SuiteComparison["before"]): string {
  if (run.level === "exit_code") return run.exit_code === null ? "timed out" : `exit code ${run.exit_code}`;
  const { passed, failed, skipped, could_not_run } = run.counts;
  return [`${passed} passed`, `${failed} failed`, skipped && `${skipped} skipped`, could_not_run && `${could_not_run} could not run`].filter(Boolean).join(", ");
}

export function Suites({ suites, show }: { suites: SuiteComparison[]; show: Show }) {
  if (!suites.length) return <Empty>No commands were compared.</Empty>;
  return (
    <ul className="divide-y divide-line">
      {suites.map((suite, index) => (
        <li key={index} className="py-4 first:pt-0 last:pb-0">
          <div className="flex flex-wrap items-baseline justify-between gap-2"><Code>{suite.command}</Code><Mark tone={SUITES[suite.result].tone}>{SUITES[suite.result].label}</Mark></div>
          <table className="mt-2 text-[13px]">
            <tbody>
              {([["Without the patch", suite.before], ["With the patch", suite.after]] as const).map(([name, run]) => (
                <tr key={name}>
                  <th scope="row" className="pr-5 text-left font-normal text-soft">{name}</th>
                  <td className="pr-5 tabular-nums">{counts(run)}</td>
                  <td><TextButton onClick={() => show({ id: run.execution_id, command: run.command })}>Output</TextButton></td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="mt-1.5 text-[13px] text-soft">{suite.reason}</p>
          <Names title="Broken by the patch" names={suite.regressions} style="border-fail" />
          <Names title="Fixed by the patch" names={suite.now_passing} style="border-code" />
          <Names title="Failed before and still fail" names={suite.still_failing} style="border-line-strong" />
        </li>
      ))}
    </ul>
  );
}

function Names({ title, names, style }: { title: string; names: string[]; style: string }) {
  if (!names.length) return null;
  return (
    <details open={names.length <= 5} className={`mt-2.5 border-l-2 pl-3 text-[13px] ${style}`}>
      <summary>{title}: {names.length}</summary>
      <ul className="mt-1 max-h-60 overflow-auto font-mono text-xs leading-5 text-soft">{names.map((name) => <li key={name} className="[overflow-wrap:anywhere]">{name}</li>)}</ul>
    </details>
  );
}

export function TargetResolvedNote() {
  return (
    <div className="rounded-md border border-warn/60 bg-warn/10 p-4 text-sm">
      <p className="font-medium text-warn">This repair is not verified</p>
      <p className="mt-1 text-soft">The failing command passes with this patch, but it was not shown test by test that nothing else broke. The regression results say what was compared. The patch may be wrong. Read it before you use it.</p>
    </div>
  );
}

/** The engine's own words about a record that an older rule judged. */
export function OlderRuleNote({ text }: { text: string }) {
  return text ? <p className="rounded-md border border-warn/60 bg-warn/10 p-4 text-sm text-soft">{text}</p> : null;
}

export function VerifiedNote() {
  return (
    <div className="flex gap-3 rounded-md border border-code/50 bg-code/10 p-4 text-sm">
      <ShieldCheck aria-hidden className="size-5 shrink-0 text-code" />
      <p><span className="font-medium text-code">Verified from scratch.</span> <span className="text-soft">In a new container, the failure is gone and the tests that passed before still pass. This says nothing about behavior that no test covers.</span></p>
    </div>
  );
}

export function Limits({ items }: { items: string[] }) {
  const all = [...new Set(items)];
  return all.length ? <Bullets items={all} /> : <p className="text-sm text-soft">Nothing beyond what every result here shares: it holds for these containers, commands and versions only.</p>;
}
