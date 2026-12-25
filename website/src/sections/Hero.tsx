import { Boxes, HardDrive, Play, ShieldCheck } from "lucide-react";
import { ProductPreview } from "../components/ProductPreview";
import { GitHubLink, PrimaryLink, SecondaryLink, WIDTH } from "../components/ui";
import { site } from "../config/site";
import { sampleTrace } from "../data/sample";

const PRINCIPLES = [
  { Icon: HardDrive, title: "Local-first", body: "Newcomer uploads none of your code" },
  { Icon: Boxes, title: "Isolated execution", body: "Project code runs only in containers" },
  { Icon: ShieldCheck, title: "Independent verification", body: "Patches are checked without a model" },
];

export function Hero() {
  return (
    <section aria-labelledby="hero-title" className={`${WIDTH} pb-16 pt-10 md:pb-20 md:pt-14`}>
      <div className="grid gap-12 lg:grid-cols-[minmax(0,9fr)_minmax(0,13fr)] lg:gap-14">
        <div className="lg:pt-3">
          <h1 id="hero-title" className="display text-[2.75rem] sm:text-6xl lg:text-[3.4rem] xl:text-[4.1rem]">
            AI debugging. Backed by evidence.
          </h1>
          <p className="mt-6 max-w-lg text-lg text-soft">
            Newcomer reproduces a failing command, tests competing explanations, and checks every repair from
            scratch.
          </p>
          <p className="mt-3 text-lg font-medium">Don&rsquo;t guess. Investigate. Verify.</p>
          <div className="mt-7 flex flex-wrap items-center gap-3">
            <PrimaryLink href="#demo"><Play aria-hidden className="size-4" /> Watch it work</PrimaryLink>
            <SecondaryLink href="#quick-start">Get started</SecondaryLink>
          </div>
          <p className="mt-4 flex flex-wrap gap-x-6 gap-y-1 text-[15px]">
            <GitHubLink label="View GitHub" />
            <span className="text-soft">{site.stage}, {site.version}, not released yet</span>
          </p>
          <ul className="mt-8 grid gap-4 border-t border-line pt-6 sm:grid-cols-3 lg:grid-cols-1 lg:gap-3">
            {PRINCIPLES.map(({ Icon, title, body }) => (
              <li key={title} className="grid grid-cols-[1.25rem_1fr] gap-x-3 text-[15px]">
                <Icon aria-hidden className="mt-1 size-4.5 text-code" />
                <p><span className="font-medium">{title}</span><span className="block text-sm text-soft">{body}</span></p>
              </li>
            ))}
          </ul>
        </div>
        <ProductPreview trace={sampleTrace} />
      </div>
    </section>
  );
}
