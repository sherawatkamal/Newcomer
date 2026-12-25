import { InvestigationRows } from "../components/Rows";
import { LinkButton, Loading, PageTitle, Panel, Problem, STATUS, StatusBadge } from "../components/ui";
import { useGet } from "../lib/api";
import { count, duration, plural } from "../lib/format";
import { useLive } from "../lib/live";
import { Link } from "../lib/router";
import type { Diagnostics, Status, Summary } from "../lib/types";
import { ToolRows } from "./System";

export function Overview() {
  const { job } = useLive();
  const list = useGet<Summary[]>("/api/investigations", `${job?.state} ${job?.investigation_id}`);
  const system = useGet<Diagnostics>("/api/diagnostics");
  const all = list.data;
  if (list.error && !all) return <Problem>{list.error.message}</Problem>;
  if (!all) return <Loading />;
  return (
    <>
      <PageTitle title="Overview" action={<LinkButton href="/new">New investigation</LinkButton>} />
      <div className="grid items-start gap-5 xl:grid-cols-[minmax(0,1fr)_21rem]">
        <div className="min-w-0 space-y-5">
          {all.length === 0 ? <Welcome /> : (
            <>
              <Outcomes list={all} />
              <Panel title="Recent activity" flush action={<Link href="/history" className="text-model hover:underline">All {count(all.length)}</Link>}>
                <InvestigationRows list={all.slice(0, 8)} />
              </Panel>
            </>
          )}
        </div>
        <div className="space-y-5">
          <Panel title="Engine">
            {system.data ? <ToolRows found={system.data} /> : system.error ? <Problem>{system.error.message}</Problem> : <Loading what="Checking Docker, Git and Ollama" />}
          </Panel>
          {all.length > 0 && <Usage list={all} />}
        </div>
      </div>
    </>
  );
}

function Outcomes({ list }: { list: Summary[] }) {
  const counts = new Map<Status, number>();
  for (const { result } of list) counts.set(result.status, (counts.get(result.status) ?? 0) + 1);
  return (
    <Panel title="Outcomes" action={plural(list.length, "investigation")}>
      <ul className="grid gap-x-8 gap-y-1 sm:grid-cols-2">
        {(Object.keys(STATUS) as Status[]).filter((status) => counts.has(status)).map((status) => (
          <li key={status}>
            <Link href={`/history?status=${status}`} className="-mx-2 grid grid-cols-[2rem_1fr] items-start gap-3 rounded-md px-2 py-2 hover:bg-raised">
              <span className="text-right text-xl font-semibold leading-6 tabular-nums">{counts.get(status)}</span>
              <span><StatusBadge status={status} /><span className="mt-1 block text-xs text-soft">{STATUS[status].means}</span></span>
            </Link>
          </li>
        ))}
      </ul>
    </Panel>
  );
}

function Usage({ list }: { list: Summary[] }) {
  const models = new Map<string, { runs: number; tokens: number; seconds: number }>();
  for (const one of list) {
    if (!one.model) continue;
    const known = models.get(one.model) ?? { runs: 0, tokens: 0, seconds: 0 };
    models.set(one.model, { runs: known.runs + 1, tokens: known.tokens + one.tokens, seconds: known.seconds + one.model_seconds });
  }
  return (
    <Panel title="Model usage">
      {models.size === 0 ? <p className="text-sm text-soft">No investigation has used a model.</p> : (
        <ul className="space-y-4">
          {[...models].map(([name, used]) => (
            <li key={name} className="text-sm">
              <span className="font-mono text-[13px]">{name}</span>
              <span className="mt-1 block text-xl font-semibold tabular-nums">{count(used.tokens)} tokens</span>
              <span className="text-[13px] text-soft">{duration(used.seconds)} of model time in {plural(used.runs, "investigation")}</span>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}

function Welcome() {
  return (
    <Panel title="No investigations yet">
      <p className="max-w-xl text-sm text-soft">
        Give Newcomer a Git repository and a command that fails. It repeats the failure in new containers, tests
        explanations for it, and checks any repair from scratch. Your files are never changed.
      </p>
      <ol className="my-5 space-y-3 text-sm">
        {["Check under “Engine” that Docker and Git are available. A local model is only needed to find a cause or a repair.",
          "Choose the repository and the failing command.",
          "Start with “Reproduce”. It needs no model and shows whether the failure appears in a new container."].map((step, index) => (
          <li key={step} className="grid grid-cols-[1.5rem_1fr]"><span className="font-mono text-model">{index + 1}</span>{step}</li>
        ))}
      </ol>
      <LinkButton href="/new">New investigation</LinkButton>
      <p className="mt-4 text-[13px] text-faint">Investigations from <code className="font-mono">newcomer investigate</code> appear here too.</p>
    </Panel>
  );
}
