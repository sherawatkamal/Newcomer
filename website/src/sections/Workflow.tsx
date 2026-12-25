import * as m from "motion/react-m";
import type { ReactNode } from "react";
import { useLinks } from "../components/page";
import { ArrowLink, MaturityTag, Section } from "../components/ui";
import type { Maturity } from "../config/features";

/** Lines that stand for text. */
function Lines({ x, y, widths, gap = 11 }: { x: number; y: number; widths: number[]; gap?: number }) {
  return widths.map((width, index) => (
    <path key={index} d={`M${x} ${y + index * gap}h${width}`} className="stroke-line-strong" strokeWidth="3" />
  ));
}

function Frame({ x, y, width, height, className = "stroke-line-strong" }: {
  x: number; y: number; width: number; height: number; className?: string;
}) {
  return <rect x={x} y={y} width={width} height={height} rx="6" className={`fill-ground ${className}`} strokeWidth="1.5" />;
}

const Cross = ({ x, y }: { x: number; y: number }) => (
  <path d={`M${x - 5} ${y - 5}l10 10m0-10l-10 10`} className="stroke-fail" strokeWidth="2.5" />
);
const Tick = ({ x, y }: { x: number; y: number }) => (
  <path d={`M${x - 6} ${y}l4 4.5l8-9`} className="stroke-code" strokeWidth="2.5" />
);

/** Two runs that fail in the same way. */
function ReproduceArt() {
  return (
    <>
      {[14, 138].map((x) => (
        <g key={x}>
          <Frame x={x} y={16} width={88} height={88} />
          <Lines x={x + 14} y={34} widths={[44, 58]} />
          <path d={`M${x + 32} 72h34`} className="stroke-fail" strokeWidth="3" />
          <Cross x={x + 19} y={72} />
        </g>
      ))}
      <path d="M114 55h12M114 65h12" className="stroke-code" strokeWidth="2.5" />
    </>
  );
}

/** Three explanations, of which one holds. */
function InvestigateArt() {
  return (
    <>
      <path d="M36 60C80 60 74 24 118 24H190" className="stroke-line-strong" strokeWidth="2" />
      <path d="M36 60H190" className="stroke-line-strong" strokeWidth="2" />
      <path d="M36 60C80 60 74 96 118 96H190" className="stroke-model" strokeWidth="2.5" />
      <circle cx="32" cy="60" r="8" className="fill-mark-model" />
      {[24, 60, 96].map((y) => (
        <Frame key={y} x={112} y={y - 13} width={44} height={26} className={y === 96 ? "stroke-model" : undefined} />
      ))}
      <Lines x={122} y={24} widths={[24]} /><Lines x={122} y={60} widths={[24]} /><Lines x={122} y={96} widths={[24]} />
      {[24, 60].map((y) => <path key={y} d={`M197 ${y}h12`} className="stroke-warn" strokeWidth="2.5" />)}
      {[24, 60, 96].map((y) => (
        <circle key={y} cx="203" cy={y} r="11" strokeWidth="1.75" className={y === 96 ? "stroke-code" : "stroke-warn"} />
      ))}
      <Tick x={203} y={96} />
    </>
  );
}

/** One line replaced by another. */
function RepairArt() {
  return (
    <>
      <Frame x={34} y={12} width={172} height={96} />
      <Lines x={64} y={30} widths={[74]} />
      <rect x="35" y="41" width="170" height="17" className="fill-fail/15" />
      <rect x="35" y="59" width="170" height="17" className="fill-code/15" />
      <path d="M44 49.5h8" className="stroke-fail" strokeWidth="2.5" />
      <path d="M44 67.5h8m-4-4v8" className="stroke-code" strokeWidth="2.5" />
      <path d="M64 49.5h66" className="stroke-fail" strokeWidth="3" />
      <path d="M64 67.5h108" className="stroke-code" strokeWidth="3" />
      <Lines x={64} y={90} widths={[52]} />
    </>
  );
}

/** A clean container in which every check passes. */
function VerifyArt() {
  return (
    <>
      <Frame x={34} y={12} width={172} height={96} className="stroke-code" />
      {[34, 60, 86].map((y, index) => (
        <g key={y}>
          <Tick x={56} y={y} />
          <Lines x={76} y={y} widths={[[92, 66, 104][index] ?? 80]} />
        </g>
      ))}
    </>
  );
}

const STAGES: { name: string; body: string; maturity: Maturity; Art: () => ReactNode }[] = [
  { name: "Reproduce", body: "Run the failing command twice in new containers. It must fail the same way.", maturity: "implemented", Art: ReproduceArt },
  { name: "Investigate", body: "Test competing explanations, each with one change and a prediction.", maturity: "experimental", Art: InvestigateArt },
  { name: "Repair", body: "Turn the change that worked into a small patch. Your files stay untouched.", maturity: "experimental", Art: RepairArt },
  { name: "Verify", body: "Apply the patch to a clean copy and compare its tests, before and after.", maturity: "implemented", Art: VerifyArt },
];

export function Workflow() {
  const { to } = useLinks();
  return (
    <Section
      id="workflow"
      tone="panel"
      title="Four stages, one trail of evidence"
      action={<ArrowLink href={to("architecture")}>See the architecture</ArrowLink>}
    >
      <ol className="relative grid gap-x-6 gap-y-10 sm:grid-cols-2 lg:grid-cols-4">
        {STAGES.map(({ name, body, maturity, Art }, index) => (
          <li key={name} className="grid grid-cols-[7.5rem_1fr] gap-x-5 sm:flex sm:flex-col">
            <div className="rounded-lg border border-line bg-raised/60 p-2 self-start sm:self-auto sm:px-3 sm:py-5">
              <svg viewBox="0 0 240 120" fill="none" strokeLinecap="round" strokeLinejoin="round" aria-hidden className="mx-auto w-full max-w-64">
                <Art />
              </svg>
            </div>
            {/* The line fills from stage to stage, once, when it is first seen. */}
            <div aria-hidden className={`relative mt-5 hidden h-0.5 bg-line sm:block ${index < STAGES.length - 1 ? "lg:-mr-6" : ""}`}>
              <m.div
                className="absolute inset-0 origin-left bg-mark-code"
                initial={{ scaleX: 0 }}
                whileInView={{ scaleX: 1 }}
                viewport={{ once: true, amount: 1 }}
                transition={{ duration: 0.5, delay: index * 0.4, ease: "linear" }}
              />
              <span className="absolute -top-[5px] left-0 size-3 rounded-full border-2 border-mark-code bg-panel" />
            </div>
            <div className="sm:mt-5">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                <h3 className="text-xl font-semibold">{name}</h3>
                {maturity !== "implemented" && <MaturityTag level={maturity} />}
              </div>
              <p className="mt-1.5 text-[15px] text-soft">{body}</p>
            </div>
          </li>
        ))}
      </ol>
    </Section>
  );
}
