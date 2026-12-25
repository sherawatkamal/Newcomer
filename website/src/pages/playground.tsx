import { InvestigationReplay } from "../components/InvestigationReplay";
import { ActorKey, PageHeader, WIDTH } from "../components/ui";
import { sampleTrace } from "../data/sample";
import { mount } from "../mount";

mount(
  "playground",
  <>
    <PageHeader
      title="Playground"
      intro="Replay an investigation at your own pace. This page only plays back a file: it runs no Docker and no model."
    />
    <div className={`${WIDTH} pb-20 md:pb-28`}>
      <div className="mb-5"><ActorKey /></div>
      <InvestigationReplay trace={sampleTrace} />
    </div>
  </>,
);
