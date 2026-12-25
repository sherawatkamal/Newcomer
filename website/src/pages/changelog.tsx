import { PageHeader } from "../components/ui";
import { mount } from "../mount";
import { Changes } from "../sections/Changes";

mount(
  "changelog",
  <>
    <PageHeader title="Changelog" intro="What has been built so far. The first version, 0.1.0-alpha, is a Developer Preview and not released yet." />
    <Changes />
  </>,
);
