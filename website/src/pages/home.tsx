import { InvestigationReplay } from "../components/InvestigationReplay";
import { useLinks } from "../components/page";
import { ArrowLink, Section } from "../components/ui";
import { sampleTrace } from "../data/sample";
import { mount } from "../mount";
import { Closing } from "../sections/Closing";
import { Difference } from "../sections/Difference";
import { Hero } from "../sections/Hero";
import { Highlights } from "../sections/Highlights";
import { QuickStart } from "../sections/QuickStart";
import { Results } from "../sections/Results";
import { Workflow } from "../sections/Workflow";

function PlaygroundLink() {
  const { to } = useLinks();
  return <ArrowLink href={to("playground")}>Recorded runs</ArrowLink>;
}

mount(
  "home",
  <>
    <Hero />
    <Workflow />
    <Difference />
    <Section
      id="demo"
      tone="panel"
      title="Watch an investigation"
      action={<PlaygroundLink />}
      intro="A sample, written by hand: a test says that 1.9.0 is newer than 1.10.0, and three explanations compete. Recorded runs, with their mistakes, are in the playground."
    >
      <InvestigationReplay trace={sampleTrace} />
    </Section>
    <Highlights />
    <Results />
    <QuickStart />
    <Closing />
  </>,
);
