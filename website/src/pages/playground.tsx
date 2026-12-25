import { useState } from "react";
import { InvestigationReplay } from "../components/InvestigationReplay";
import { ActorKey, PageHeader, WIDTH } from "../components/ui";
import { recordedTraces } from "../data/recorded";
import { sampleTrace } from "../data/sample";
import { mount } from "../mount";

const TRACES = [...recordedTraces, sampleTrace];

function Playground() {
  const [selected, setSelected] = useState(0);
  const trace = TRACES[selected] ?? sampleTrace;
  return (
    <div className={`${WIDTH} pb-20 md:pb-28`}>
      <div className="mb-5 flex flex-wrap items-center justify-between gap-x-8 gap-y-4">
        <div role="group" aria-label="Investigation" className="flex flex-wrap gap-2">
          {TRACES.map(({ project, kind }, index) => (
            <button
              key={project.name}
              type="button"
              aria-pressed={index === selected}
              onClick={() => setSelected(index)}
              className={`min-h-11 rounded-md border px-4 font-mono text-[13px] transition-colors ${
                index === selected ? "border-model text-ink" : "border-line-strong text-soft hover:border-soft hover:text-ink"
              }`}
            >
              {project.name}{kind === "sample" && " (sample)"}
            </button>
          ))}
        </div>
        <ActorKey />
      </div>
      {/* A new player for each file, so that it starts at the beginning. */}
      <InvestigationReplay key={trace.project.name} trace={trace} />
    </div>
  );
}

mount(
  "playground",
  <>
    <PageHeader
      title="Playground"
      intro="Replay three recorded investigations, one of them with a wrong patch, or a sample. They show how Newcomer works, not how often it succeeds. This page only plays back files: it runs no Docker and no model."
    />
    <Playground />
  </>,
);
