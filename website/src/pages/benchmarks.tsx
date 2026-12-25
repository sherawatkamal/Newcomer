import { PageHeader } from "../components/ui";
import { mount } from "../mount";
import { Benchmarks } from "../sections/Benchmarks";

mount(
  "benchmarks",
  <>
    <PageHeader
      title="Measured. Tested. Transparent."
      intro="Historical development measurements on controlled samples, reported in full. They are not a promise about your project."
    />
    <Benchmarks />
  </>,
);
