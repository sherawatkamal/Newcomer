import { CopyCommand } from "../components/CopyCommand";
import { useLinks } from "../components/page";
import { ArrowLink, MaturityTag, Section } from "../components/ui";
import { site } from "../config/site";

const STEPS = [
  { title: "Reproduce a failure", command: 'uv run newcomer investigate path/to/repo --command "npm test"', note: "Needs Docker, Git, Python 3.11 and uv. No model." },
  { title: "Find the cause", command: 'uv run newcomer investigate path/to/repo --command "npm test" --diagnose', note: "Needs Ollama too, and the model qwen3.5:9b. Experimental, like --fix, which also writes a patch." },
];

export function QuickStart() {
  const { to } = useLinks();
  return (
    <Section
      id="quick-start"
      title="Try it on a failing command"
      intro={
        site.sourcePublished
          ? "This is a Developer Preview, not on PyPI yet. Clone the repository and run these in its folder."
          : "Newcomer runs from a copy of its source, which isn't published yet. These are the commands to run in its folder."
      }
      action={<ArrowLink href={to("documentation")}>Full guide</ArrowLink>}
    >
      {site.sourcePublished && <div className="mb-8"><CopyCommand command={`git clone ${site.githubUrl}.git && cd Newcomer`} /></div>}
      <ol className="grid gap-8 lg:grid-cols-2">
        {STEPS.map(({ title, command, note }) => (
          <li key={title} className="min-w-0">
            <h3 className="mb-3 text-lg font-semibold">{title}</h3>
            <CopyCommand command={command} />
            <p className="mt-3 text-sm text-soft">{note}</p>
          </li>
        ))}
      </ol>
      {!site.publishedToPyPI && (
        <p className="mt-10 flex flex-wrap items-center gap-x-3 gap-y-2 text-sm text-soft">
          <MaturityTag level="planned" /> Once it is on PyPI, one command:
          <code className="font-mono text-[13px] [overflow-wrap:anywhere]">{site.plannedCommand}</code>
        </p>
      )}
    </Section>
  );
}
