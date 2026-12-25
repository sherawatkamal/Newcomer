import { useLinks } from "../components/page";
import { ArrowLink, GitHubLink, LINK, Section } from "../components/ui";
import { repoFile, site } from "../config/site";

export function Closing() {
  const { to } = useLinks();
  const contributing = repoFile(site.contributingFile);
  const license = repoFile(site.licenseFile);
  return (
    <Section id="open" tone="panel" title="Private by design, open about its limits">
      <div className="grid gap-12 md:grid-cols-2 md:gap-16">
        <div>
          <h3 className="text-lg font-semibold">Newcomer doesn&rsquo;t upload your code</h3>
          <p className="mt-3 text-soft">
            It works with a model, containers and traces on your own computer. But the containers have internet
            access, to install packages, so the project&rsquo;s own code could send data out.
          </p>
          <div className="mt-3"><ArrowLink href={to("privacy")}>What containers can reach</ArrowLink></div>
        </div>
        <div>
          <h3 className="text-lg font-semibold">Contribute</h3>
          <p className="mt-3 text-soft">
            {site.sourcePublished ? "Newcomer is open source" : "Newcomer will be open source"} under the {license ? <a href={license} className={LINK}>{site.license} license</a> : `${site.license} license`}.{" "}
            {contributing
              ? "Report a failure that it got wrong, or propose a change."
              : "Until then, the changelog shows what has been built."}
          </p>
          <div className="mt-3 flex flex-wrap items-center gap-x-6">
            <ArrowLink href={contributing ?? to("changelog")}>{contributing ? "How to contribute" : "Follow the progress"}</ArrowLink>
            <GitHubLink label="GitHub" />
          </div>
        </div>
      </div>
    </Section>
  );
}
