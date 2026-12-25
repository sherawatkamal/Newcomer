/** The features that the workflow on the homepage doesn't already show. */
import { Cpu, FileClock, LockKeyhole, PencilLine } from "lucide-react";
import { ContainerTimeline } from "../components/investigation";
import { useLinks } from "../components/page";
import { ArrowLink, Section } from "../components/ui";
import { sampleTrace } from "../data/sample";
import { momentAt } from "../lib/trace";

const moment = momentAt(sampleTrace, sampleTrace.events.length - 1);

const FILES = [
  ["src/latest.js", false],
  ["test/latest.test.js", true],
  ['package.json, "test" script', true],
  [".github/workflows/", true],
] as const;

const SMALL = [
  { Icon: FileClock, title: "A trace you can reopen", body: "Every event, output and decision is saved on your computer, and can be exported as JSON." },
  { Icon: PencilLine, title: "Works without a model", body: "Write your own hypotheses or repairs in a JSON file, and let Newcomer test them. These parts are the most dependable." },
  { Icon: Cpu, title: "Bounded runs", body: "Limits for rounds, experiments and time, each with an option to change it." },
];

export function Highlights() {
  const { to } = useLinks();
  return (
    <Section
      id="features"
      title="Built so that a result means something"
      action={<ArrowLink href={to("architecture", "features")}>All features and their status</ArrowLink>}
    >
      <div className="grid gap-5 lg:grid-cols-2">
        <article className="rounded-lg border border-line bg-panel p-6 md:p-8">
          <h3 className="text-xl font-semibold">Parallel experiments</h3>
          <p className="mt-2 text-soft">Each change gets its own container. Two run at once if there is enough memory, and the next waits for a free one.</p>
          <div className="mt-7"><ContainerTimeline trace={sampleTrace} moment={moment} /></div>
          <p className="mt-3 text-[13px] text-soft">From the sample trace</p>
        </article>
        <article className="rounded-lg border border-line bg-panel p-6 md:p-8">
          <h3 className="text-xl font-semibold">Guardrails in code, not in a prompt</h3>
          <p className="mt-2 text-soft">An experiment or patch that touches a protected file doesn&rsquo;t count, whatever the model says about it.</p>
          <ul className="mt-5 divide-y divide-line border-y border-line text-sm">
            {FILES.map(([file, isProtected]) => (
              <li key={file} className="flex items-center justify-between gap-4 py-2.5">
                <span className="font-mono text-[13px] [overflow-wrap:anywhere]">{file}</span>
                {isProtected ? (
                  <span className="flex shrink-0 items-center gap-1.5 text-code"><LockKeyhole aria-hidden className="size-3.5" /> Protected</span>
                ) : (
                  <span className="shrink-0 text-soft">May change</span>
                )}
              </li>
            ))}
          </ul>
        </article>
      </div>
      <ul className="mt-10 grid gap-8 md:grid-cols-3">
        {SMALL.map(({ Icon, title, body }) => (
          <li key={title}>
            <Icon aria-hidden className="size-5 text-code" />
            <h3 className="mt-3 font-semibold">{title}</h3>
            <p className="mt-1 text-[15px] text-soft">{body}</p>
          </li>
        ))}
      </ul>
    </Section>
  );
}
