import { PageHeader } from "../components/ui";
import { mount } from "../mount";
import { Changes } from "../sections/Changes";

mount(
  "changelog",
  <>
    <PageHeader title="Changelog" intro="What has been built so far. No version has been released yet." />
    <Changes />
  </>,
);
