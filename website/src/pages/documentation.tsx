import { PageHeader } from "../components/ui";
import { mount } from "../mount";
import { Guide } from "../sections/Guide";

mount(
  "documentation",
  <>
    <PageHeader title="Documentation" intro="How to investigate a failing command, from the first run to a verified patch." />
    <Guide />
  </>,
);
