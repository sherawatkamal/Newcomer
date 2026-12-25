import { useEffect, useState } from "react";
import { duration, plural } from "../lib/format";
import { placeSandboxes } from "../lib/lanes";
import type { Detail, Sandbox } from "../lib/types";
import { Empty } from "./ui";

const KINDS: Record<Sandbox["kind"], string> = {
  run: "Reproduces the failure", preparation: "Prepares the project", control: "Repeats the failure in the prepared project",
  experiment: "Experiment", baseline: "Runs the contract without a patch", verification: "Verifies a repair",
};
const LOOKS = {
  running: { style: "border-model bg-model/20", name: "Running" },
  good: { style: "border-code bg-code/20", name: "As predicted, or verified" },
  warn: { style: "border-warn bg-warn/15", name: "Not as predicted, or not verified" },
  bad: { style: "border-fail bg-fail/15", name: "Rejected" },
  plain: { style: "border-line-strong bg-line", name: "No prediction" },
};

function look(sandbox: Sandbox, detail: Detail): keyof typeof LOOKS {
  if (!sandbox.ended_at) return detail.summary.result.status === "running" ? "running" : "plain";
  if (sandbox.kind === "experiment") {
    const result = detail.investigation.experiments.find((one) => one.experiment.id === sandbox.label)?.result;
    return result?.prediction === "met" ? "good" : "warn";
  }
  if (sandbox.kind === "verification") {
    const verdict = detail.investigation.repairs.find((one) => one.candidate.id === sandbox.label)?.result?.verdict;
    return verdict === "verified" ? "good" : verdict === "rejected" ? "bad" : "warn";
  }
  return "plain";
}

/** Which container ran when. Each row is a place for one container, so rows show what ran at the same time. */
export function SandboxTimeline({ detail }: { detail: Detail }) {
  const running = detail.summary.result.status === "running";
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [running]);
  if (!detail.sandboxes.length) return <Empty>{running ? "The first containers are starting." : "No container was started."}</Empty>;

  const { placed, lanes, from, to } = placeSandboxes(detail.sandboxes, running ? now : new Date(detail.summary.last_event_at).getTime());
  const share = (time: number) => ((time - from) / (to - from)) * 100;
  const looks = placed.map((one) => look(one.sandbox, detail));
  const active = placed.filter((one) => !one.sandbox.ended_at).length;
  return (
    <div>
      <div role="list" aria-label="Containers" className="space-y-1.5">
        {Array.from({ length: lanes }, (_, lane) => (
          <div key={lane} role="presentation" className="relative h-9 rounded bg-raised">
            {placed.map((one, index) => {
              if (one.lane !== lane) return null;
              const { style, name } = LOOKS[looks[index] ?? "plain"];
              const took = duration((one.end - one.start) / 1000);
              const text = `${one.sandbox.label}: ${KINDS[one.sandbox.kind]}. ${took}. ${name}. ${one.sandbox.container}`;
              const left = share(one.start);
              const width = share(one.end) - left;
              // In a short bar, half a name is worse than none. The pointer and screen readers get all of it.
              const fits = width > one.sandbox.label.length * 0.75 + 1.5;
              return (
                <div
                  key={one.sandbox.container + one.sandbox.label}
                  role="listitem"
                  aria-label={text}
                  className={`group absolute inset-y-1 rounded-sm border-l-2 hover:z-10 ${style}`}
                  style={{ left: `${left}%`, width: `max(4px, calc(${width}% - 2px))` }}
                >
                  <span className="block h-full overflow-hidden whitespace-nowrap px-1.5 font-mono text-xs leading-7">{fits && one.sandbox.label}</span>
                  <span className={`pointer-events-none absolute top-full mt-1 hidden w-60 rounded-md border border-line-strong bg-ground p-2.5 text-xs shadow-lg group-hover:block ${left > 60 ? "right-0" : "left-0"}`}>
                    <strong className="font-medium">{one.sandbox.label}</strong> · {took}
                    <span className="mt-0.5 block text-soft">{KINDS[one.sandbox.kind]}. {name}.</span>
                    <span className="mt-0.5 block font-mono text-faint">{one.sandbox.container}</span>
                  </span>
                </div>
              );
            })}
          </div>
        ))}
      </div>
      <div className="mt-1.5 flex justify-between font-mono text-xs text-faint"><span>0 s</span><span>{duration((to - from) / 1000)}</span></div>
      <div className="mt-3 flex flex-wrap items-center gap-x-5 gap-y-1.5 text-xs text-soft">
        <span>{running ? `${plural(active, "container")} active` : plural(placed.length, "container")}{detail.containers_at_once ? `, at most ${detail.containers_at_once} at once` : ""}</span>
        {[...new Set(looks)].map((name) => (
          <span key={name} className="flex items-center gap-1.5"><span aria-hidden className={`h-3 w-3.5 rounded-sm border-l-2 ${LOOKS[name].style}`} /> {LOOKS[name].name}</span>
        ))}
      </div>
    </div>
  );
}
