import { InvestigationReplay } from "../components/InvestigationReplay";
import { Section } from "../components/ui";
import { sampleTrace } from "../data/sample";
import { mount } from "../mount";
import { Closing } from "../sections/Closing";
import { Difference } from "../sections/Difference";
import { Hero } from "../sections/Hero";
import { Highlights } from "../sections/Highlights";
import { QuickStart } from "../sections/QuickStart";
import { Results } from "../sections/Results";
import { Workflow } from "../sections/Workflow";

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
      intro="A test says that 1.9.0 is newer than 1.10.0. Three explanations compete, and one leads to a checked patch."
    >
      <InvestigationReplay trace={sampleTrace} />
    </Section>
    <Highlights />
    <Results />
    <QuickStart />
    <Closing />
  </>,
);
