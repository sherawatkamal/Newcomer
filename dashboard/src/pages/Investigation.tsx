import { Check } from "lucide-react";
import { useState } from "react";
import { CancelButton } from "../components/CancelButton";
import { EventLog } from "../components/EventLog";
import { Hypotheses, Limits, OlderRuleNote, Repairs, Reproduction, TargetResolvedNote, VerifiedNote } from "../components/Evidence";
import type { Shown } from "../components/OutputDialog";
import { OutputDialog } from "../components/OutputDialog";
import { SandboxTimeline } from "../components/SandboxTimeline";
import { Code, Commands, Facts, LinkButton, Loading, Mark, Panel, Problem, StatusBadge } from "../components/ui";
import { investigationUrl, useGet } from "../lib/api";
import { clock, count, dateTime, duration, seconds, plural } from "../lib/format";
import { useLive } from "../lib/live";
import type { Detail, StageName, StageState } from "../lib/types";

export function Investigation({ id }: { id: string }) {
  const { job, records, complete } = useLive();
  const mine = job?.investigation_id === id ? job : null;
  // Loaded again after new events. The server puts them together, not this page.
  const { data, error } = useGet<Detail>(investigationUrl(id), `${records.at(-1)?.seq ?? 0} ${mine?.state}`, 200);
  const [shown, setShown] = useState<Shown | null>(null);
  if (!data) return error ? <Problem>{error.message}</Problem> : <Loading what="Reading the investigation" />;
  const { summary, investigation, accepted_repair } = data;
  const { result } = summary;
  const { contract, diagnosis, conclusion } = investigation;
  const running = result.status === "running";
  const limits = [
    ...(conclusion?.limits ?? []),
    ...investigation.experiments.flatMap((one) => one.result?.limits ?? []),
    ...investigation.repairs.flatMap((one) => one.result?.limits ?? []),
  ];
  return (
    <>
      <header className="mb-5">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-3"><h1 className="display text-2xl">{summary.repo}</h1><StatusBadge status={result.status} large /></div>
            <p className="mt-2"><Code>{summary.command}</Code></p>
            <p className="mt-1 text-[13px] text-faint">{summary.id}, started {dateTime(summary.created_at)}, {running ? "running" : `took ${duration(seconds(summary.created_at, summary.last_event_at))}`}</p>
          </div>
          {mine?.active && <CancelButton job={mine} />}
          {!running && accepted_repair && <LinkButton href={`/investigations/${id}/repairs/${accepted_repair}`}>Review the patch</LinkButton>}
        </div>
      </header>
      <div className="space-y-5">
        {error && <Problem>{error.message}</Problem>}
        {mine?.message && <Problem>{mine.message}</Problem>}
        <Stages stages={data.stages} verified={result.status === "verified"} />
        {!running && (
          <div>
            <p className="text-lg font-semibold">{result.headline}</p>
            <p className="mt-1 max-w-4xl text-sm text-soft">{result.reason}</p>
          </div>
        )}
        {result.status === "target_resolved" && <TargetResolvedNote />}
        {result.status === "verified" && <VerifiedNote />}
        <OlderRuleNote text={result.note} />
        {data.running_commands.length > 0 && (
          <Panel title="Running now">
            <ul className="space-y-1.5">
              {data.running_commands.map((one) => (
                <li key={one.execution_id} className="flex flex-wrap items-baseline justify-between gap-x-4 text-sm"><Code>{one.command}</Code><span className="text-[13px] text-soft">{one.execution_id}, since {clock(one.since)}</span></li>
              ))}
            </ul>
            <p className="mt-3 text-xs text-faint">The output appears when a command ends.</p>
          </Panel>
        )}
        <Panel title="Sandboxes"><SandboxTimeline detail={data} /></Panel>
        <div className="grid items-start gap-5 xl:grid-cols-[minmax(0,1fr)_24rem]">
          <div className="min-w-0 space-y-5">
            <Panel title="Reproduction"><Reproduction detail={data} show={setShown} /></Panel>
            {diagnosis && (
              <Panel title="Diagnosis">
                <p className="text-sm [overflow-wrap:anywhere]">{diagnosis.claim?.explanation ?? "The model reached no conclusion."}</p>
                {diagnosis.claim && <p className="mt-1.5 text-[13px] text-faint">Written by the model. Based on: {diagnosis.claim.evidence.join(", ") || "nothing"}</p>}
                <p className="mt-2 text-[13px] text-soft">{diagnosis.reason}</p>
              </Panel>
            )}
            <Panel title="Hypotheses and experiments"><Hypotheses detail={data} show={setShown} /></Panel>
            <Panel title="Repair candidates"><Repairs detail={data} /></Panel>
          </div>
          <div className="min-w-0 space-y-5">
            <Panel title="Model usage" action={summary.model && <span className="font-mono text-xs">{summary.model}</span>}>
              {data.agents.length === 0 ? <p className="text-sm text-soft">{running && summary.mode !== "reproduce" ? "The model has not replied yet." : "No model was used."}</p> : (
                <Facts rows={data.agents.map((one) => [one.agent === "Agent" ? "Diagnosis" : one.agent, (
                  <span key={one.agent} className="tabular-nums">{count(one.input_tokens + one.output_tokens)} tokens<span className="block text-[13px] text-soft">{count(one.input_tokens)} read, {count(one.output_tokens)} written, {one.turns} replies, {one.retries > 0 && `${plural(one.retries, "retry", "retries")} after server errors, `}{duration(one.seconds)}</span></span>
                )])} />
              )}
            </Panel>
            {contract && (
              <Panel title="Contract" action="Fixed before anything ran">
                <Facts rows={[
                  ["Setup", <Commands key="s" list={contract.setup} />],
                  ["Failing command", <Code key="c">{contract.command}</Code>],
                  ["Expected error", contract.expected_error ? <Code key="e">{contract.expected_error}</Code> : <span key="e" className="text-faint">Not given</span>],
                  ["Regression", <Commands key="r" list={contract.regression} />],
                  ["Acceptance", <Commands key="a" list={contract.acceptance} />],
                  ["Folder", <Code key="f">{contract.folder}</Code>],
                  ["Time limit", `${contract.timeout_seconds} s for each command`],
                ]} />
              </Panel>
            )}
            <Panel title="Events" flush action={complete ? count(records.length) : <Mark tone={running ? "busy" : "quiet"}>{count(records.length)}</Mark>}>
              <EventLog investigation={id} records={records} following={!complete} />
            </Panel>
            {!running && <Panel title="What this does not show"><Limits items={limits} /></Panel>}
          </div>
        </div>
      </div>
      {shown && <OutputDialog key={shown.id} investigation={id} shown={shown} onClose={() => setShown(null)} />}
    </>
  );
}

const NAMES: Record<StageName, string> = { reproduce: "Reproduce", diagnose: "Diagnose", repair: "Repair", verify: "Verify" };
const STATES: Record<StageState, { label: string; line: string; text: string }> = {
  done: { label: "Reached", line: "bg-mark-code", text: "text-ink" },
  active: { label: "Now", line: "bg-model", text: "text-model" },
  waiting: { label: "Next", line: "bg-line-strong", text: "text-soft" },
  not_reached: { label: "Not reached", line: "bg-line", text: "text-faint" },
  not_requested: { label: "Not asked for", line: "bg-line", text: "text-faint" },
};

/** That a verification ran doesn't mean that it was passed, so it gets a tick only for a verified repair. */
function look(name: StageName, state: StageState, verified: boolean) {
  if (name === "verify" && state === "done" && !verified) return { label: "Ran, not verified", line: "bg-mark-warn", text: "text-ink", tick: false };
  return { ...STATES[state], tick: state === "done" };
}

function Stages({ stages, verified }: { stages: Detail["stages"]; verified: boolean }) {
  return (
    <ol aria-label="Stages" className="grid grid-cols-2 gap-3 sm:grid-cols-4">
      {stages.map(({ name, state }) => {
        const { label, line, text, tick } = look(name, state, verified);
        return (
          <li key={name} aria-current={state === "active" ? "step" : undefined}>
            <span aria-hidden className={`block h-1 rounded-full ${line} ${state === "active" ? "animate-pulse" : ""}`} />
            <span className={`mt-2 flex items-center gap-1.5 text-sm font-medium ${text}`}>{NAMES[name]}{tick && <Check aria-hidden className="size-3.5 text-code" />}</span>
            <span className="text-xs text-faint">{label}</span>
          </li>
        );
      })}
    </ol>
  );
}
