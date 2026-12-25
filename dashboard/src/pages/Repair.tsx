import { useState } from "react";
import { DiffView } from "../components/DiffView";
import { Checks, Executions, Limits, OlderRuleNote, RepairStatus, Suites, TargetResolvedNote, verdictStatus, VerifiedNote } from "../components/Evidence";
import type { Shown } from "../components/OutputDialog";
import { OutputDialog } from "../components/OutputDialog";
import { Bullets, Button, Code, Facts, Loading, Mark, PageTitle, Panel, Problem } from "../components/ui";
import { download, investigationUrl, useGet } from "../lib/api";
import { duration, plural } from "../lib/format";
import { useLive } from "../lib/live";
import { Link } from "../lib/router";
import type { Detail, PatchPart, RepairState } from "../lib/types";

export function Repair({ id, candidate }: { id: string; candidate: string }) {
  const { records } = useLive();
  const { data, error } = useGet<Detail>(investigationUrl(id), records.at(-1)?.seq ?? 0, 200);
  const [shown, setShown] = useState<Shown | null>(null);
  const state = data?.investigation.repairs.find((one) => one.candidate.id === candidate);
  const patch = useGet<PatchPart>(state?.patch ? `${investigationUrl(id)}/repairs/${encodeURIComponent(candidate)}/patch` : null, state?.result?.verdict);
  if (!data) return error ? <Problem>{error.message}</Problem> : <Loading />;
  if (!state) return <Problem>There is no repair {candidate} in this investigation.</Problem>;
  const { result } = state;
  const { hypothesis_id, explanation } = state.candidate.proposal;
  return (
    <>
      <p className="mb-3 text-sm"><Link href={`/investigations/${id}`} className="text-model hover:underline">{data.summary.repo}</Link> <span className="text-faint">/ {candidate}</span></p>
      <PageTitle title={<span className="flex flex-wrap items-center gap-3">Repair {candidate} <RepairStatus state={state} running={data.summary.result.status === "running"} /></span>} intro={explanation} />
      <div className="space-y-5">
        {result && verdictStatus(result.verdict) === "target_resolved" && <TargetResolvedNote />}
        {result?.verdict === "verified" && <><VerifiedNote /><OlderRuleNote text={data.summary.result.note} /></>}
        <div className="grid items-start gap-5 xl:grid-cols-[minmax(0,1fr)_25rem]">
          <div className="min-w-0 space-y-5">
            <Panel title="Patch" flush action={state.patch && `${plural(state.patch.lines, "line")} in ${plural(state.patch.files.length, "file")}`}>
              {patch.data?.altered && <p className="border-b border-line px-4 py-2 text-[13px] text-warn">Something that looks like a secret or a control code is hidden here. The saved file still has it.</p>}
              {patch.data ? <DiffView patch={patch.data.text} /> : <div className="p-4">{patch.error ? <Problem>{patch.error.message}</Problem> : state.patch ? <Loading /> : <p className="text-sm text-soft">No patch was made from this proposal.</p>}</div>}
            </Panel>
            <Panel title="Regression results">{result ? <Suites suites={result.suites} show={setShown} /> : <p className="text-sm text-soft">Not verified yet.</p>}</Panel>
            {state.executions.length > 0 && <Panel title="Commands in the new container"><Executions list={state.executions} show={setShown} /></Panel>}
          </div>
          <div className="min-w-0 space-y-5">
            {patch.data && <Download id={id} state={state} patch={patch.data} />}
            <Panel title="Verification" action={result && duration(result.seconds)}>
              {result ? (
                <><p className="mb-4 text-sm">{result.reason}</p><Checks checks={result.checks} show={setShown} />
                  {result.violations.length > 0 && <div className="mt-4"><Bullets items={result.violations.map((one) => `${one.path ? `${one.path}: ` : ""}${one.reason}`)} /></div>}</>
              ) : <p className="text-sm text-soft">There is no result yet.</p>}
            </Panel>
            <Panel title="Limitations"><Limits items={[...(result?.limits ?? []), ...(result?.suites.flatMap((suite) => suite.limits) ?? []), ...(result?.environment_differences ?? [])]} /></Panel>
            <Panel title="Origin">
              <Facts rows={[
                ["Written by", state.candidate.source === "model" ? "The model" : state.candidate.source === "given" ? "Hand" : "An experiment's edits, unchanged"],
                ["Based on", [hypothesis_id, state.candidate.based_on].filter(Boolean).join(", ") || "–"],
                ["Files", state.patch?.files.join(", ") ?? "–"],
                ["Patch SHA-256", <Code key="h">{state.patch?.sha256 ?? "–"}</Code>],
              ]} />
            </Panel>
          </div>
        </div>
      </div>
      {shown && <OutputDialog key={shown.id} investigation={id} shown={shown} onClose={() => setShown(null)} />}
    </>
  );
}

function Download({ id, state, patch }: { id: string; state: RepairState; patch: PatchPart }) {
  const [known, setKnown] = useState(false);
  const [problem, setProblem] = useState("");
  if (!patch.downloadable) {
    return <Panel title="Download"><p className="text-sm text-soft">Only a patch that the verifier accepted can be downloaded.</p></Panel>;
  }
  const blocked = patch.needs_acknowledgement && !known;
  const path = `${investigationUrl(id)}/repairs/${encodeURIComponent(patch.candidate_id)}/patch/download${patch.needs_acknowledgement ? "?acknowledged=true" : ""}` as const;
  const save = () => {
    setProblem("");
    download(path, state.patch?.file ?? "fix.patch").catch((error: unknown) => setProblem(error instanceof Error ? error.message : String(error)));
  };
  return (
    <Panel title="Download" action={patch.needs_acknowledgement ? <Mark tone="warn">Needs your review</Mark> : undefined}>
      {patch.needs_acknowledgement && (
        <label className="mb-4 grid cursor-pointer grid-cols-[1.25rem_1fr] gap-2 text-sm">
          <input type="checkbox" checked={known} onChange={(event) => setKnown(event.target.checked)} className="mt-1 size-4 accent-model" />
          <span>{state.patch?.seems_secret ? "The patch may contain a secret. " : ""}{state.result?.verdict === "verified" ? "I have read the patch." : "I have read the patch, and I know that it is not verified."}</span>
        </label>
      )}
      <Button look="primary" disabled={blocked} onClick={save}>Download patch</Button>
      {problem && <div className="mt-3"><Problem>{problem}</Problem></div>}
      <p className="mt-3 text-[13px] text-soft">Newcomer never changes your repository. To use the patch, run this there yourself:</p>
      <pre className="mt-2 whitespace-pre-wrap rounded bg-ground p-3 font-mono text-xs text-soft [overflow-wrap:anywhere]">git apply ~/Downloads/{state.patch?.file}</pre>
    </Panel>
  );
}
