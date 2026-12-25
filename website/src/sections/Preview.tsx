import type { ReactNode } from "react";
import { CheckList, ContainerTimeline, DiffView, HypothesisList, VerdictLabel } from "../components/investigation";
import { sampleTrace as trace } from "../data/sample";
import { momentAt } from "../lib/trace";

const moment = momentAt(trace, trace.events.length - 1);
const patchedFile = /^\+\+\+ b\/(.+)$/m.exec(trace.repair?.patch ?? "")?.[1];
const patchTitle = patchedFile ? `Patch to ${patchedFile}` : "Patch";

function Panel({ title, className = "", children }: { title: string; className?: string; children: ReactNode }) {
  return (
    <div className={`min-w-0 bg-panel p-5 ${className}`}>
      <p className="mb-4 text-[13px] font-medium text-soft">{title}</p>
      {children}
    </div>
  );
}

export function Preview() {
  return (
    <section aria-label="Product preview" className="mx-auto max-w-6xl px-5 pb-20 md:px-8 md:pb-28">
      <figure>
        <div className="overflow-hidden rounded-lg border border-line-strong bg-line">
          <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2 bg-raised px-5 py-3.5">
            <p className="flex flex-wrap items-center gap-x-4 gap-y-1 font-mono text-[13px]">
              <span>{trace.project.name} <span className="text-faint">$</span> {trace.contract.command}</span>
              {trace.kind === "sample" && (
                <span className="rounded border border-warn/45 px-2 py-0.5 font-sans text-xs font-medium text-warn">Sample data</span>
              )}
            </p>
            {trace.verification && (
              <p className="flex items-center gap-4 text-sm">
                <span className="font-mono text-[13px] text-soft">{moment.event.at} s</span>
                <VerdictLabel verdict={trace.verification.verdict} />
              </p>
            )}
          </div>
          <div className="mt-px grid gap-px lg:grid-cols-[minmax(0,4fr)_minmax(0,8fr)]">
            <Panel title="Hypotheses" className="lg:row-span-2"><HypothesisList moment={moment} /></Panel>
            <Panel title="Experiments, by container"><ContainerTimeline trace={trace} moment={moment} /></Panel>
            <div className="grid gap-px sm:grid-cols-[minmax(0,5fr)_minmax(0,3fr)]">
              <Panel title={patchTitle}>
                {trace.repair && <DiffView patch={trace.repair.patch} compact />}
              </Panel>
              <Panel title="Verification"><CheckList moment={moment} detailed={false} /></Panel>
            </div>
          </div>
        </div>
        <figcaption className="mt-4 max-w-3xl text-sm text-soft">
          Design of the planned web view, filled with sample data. Today, Newcomer reports in the terminal and
          can export a whole investigation as JSON.
        </figcaption>
      </figure>
    </section>
  );
}
