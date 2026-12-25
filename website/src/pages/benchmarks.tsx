import { PageHeader } from "../components/ui";
import { mount } from "../mount";
import { Benchmarks } from "../sections/Benchmarks";

mount(
  "benchmarks",
  <>
    <PageHeader
      title="Measured. Tested. Transparent."
      intro="Single runs on public projects and on small samples, with every failure. They are not a promise about your project."
    />
    <Benchmarks />
  </>,
);
