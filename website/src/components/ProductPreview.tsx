/** An overview of a finished investigation, filled from an investigation file at its last event. */
import type { ReactNode } from "react";
import type { Trace } from "../lib/trace";
import { momentAt } from "../lib/trace";
import { CheckList, ContainerTimeline, DiffView, HypothesisList, VerdictLabel } from "./investigation";

function Panel({ title, className = "", children }: { title: string; className?: string; children: ReactNode }) {
  return (
    <div className={`min-w-0 bg-panel p-4 md:p-5 ${className}`}>
      <p className="mb-3 text-[13px] font-medium text-soft">{title}</p>
      {children}
    </div>
  );
}

export function ProductPreview({ trace }: { trace: Trace }) {
  const moment = momentAt(trace, trace.events.length - 1);
  const patchedFile = /^\+\+\+ b\/(.+)$/m.exec(trace.repair?.patch ?? "")?.[1];
  return (
    <figure>
      <div className="overflow-hidden rounded-lg border border-line-strong bg-line shadow-[0_24px_60px_-20px_rgb(0_0_0/0.7)]">
        <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2 bg-raised px-4 py-3 md:px-5">
          <p className="flex flex-wrap items-center gap-x-4 gap-y-1 font-mono text-[13px]">
            <span>{trace.project.name} <span className="text-faint">$</span> {trace.contract.command}</span>
            {trace.kind === "sample" && (
              <span className="rounded border border-warn/45 px-2 py-0.5 font-sans text-xs font-medium text-warn">Sample data</span>
            )}
          </p>
          {trace.verification && <p className="text-sm"><VerdictLabel verdict={trace.verification.verdict} /></p>}
        </div>
        <div className="mt-px grid gap-px sm:grid-cols-2">
          <Panel title="Hypotheses" className="sm:row-span-2"><HypothesisList moment={moment} /></Panel>
          <Panel title="Experiments, by container"><ContainerTimeline trace={trace} moment={moment} /></Panel>
          <Panel title="Verification"><CheckList moment={moment} detailed={false} /></Panel>
        </div>
        {trace.repair && (
          <div className="mt-px">
            <Panel title={patchedFile ? `Patch to ${patchedFile}` : "Patch"}><DiffView patch={trace.repair.patch} compact /></Panel>
          </div>
        )}
      </div>
      <figcaption className="mt-3 text-[13px] text-soft">
        An overview with sample data. Real investigations appear in the terminal and in the local dashboard.
      </figcaption>
    </figure>
  );
}
