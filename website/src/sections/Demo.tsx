import { InvestigationReplay } from "../components/InvestigationReplay";
import { ActorKey, Section } from "../components/ui";
import { sampleTrace } from "../data/sample";

export function Demo() {
  return (
    <Section
      id="demo"
      title="Watch an investigation, step by step"
      intro="A test says that 1.9.0 is newer than 1.10.0. Follow three explanations until one is left, and its patch is checked. This page only plays back a file: it runs no Docker and no model."
    >
      <div className="mb-6"><ActorKey /></div>
      <InvestigationReplay trace={sampleTrace} />
    </Section>
  );
}
