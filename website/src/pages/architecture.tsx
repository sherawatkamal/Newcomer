import { PageHeader } from "../components/ui";
import { mount } from "../mount";
import { Diagram } from "../sections/Diagram";
import { Features } from "../sections/Features";
import { Reasons } from "../sections/Reasons";

mount(
  "architecture",
  <>
    <PageHeader
      title="AI proposes. Deterministic software executes and verifies."
      intro="A model is good at ideas and bad at judging its own work. So Newcomer splits the two."
    />
    <Diagram />
    <Features />
    <Reasons />
  </>,
);
