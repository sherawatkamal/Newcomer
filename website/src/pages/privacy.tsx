import { PageHeader } from "../components/ui";
import { mount } from "../mount";
import { Privacy } from "../sections/Privacy";

mount(
  "privacy",
  <>
    <PageHeader
      title="Newcomer doesn't upload your code"
      intro="It works on your own computer and doesn't upload your repository. But the project's own code runs in containers with internet access, and that code could transmit data."
    />
    <Privacy />
  </>,
);
