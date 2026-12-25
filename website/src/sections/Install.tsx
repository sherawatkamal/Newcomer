import type { ReactNode } from "react";
import { CopyCommand } from "../components/CopyCommand";
import { MaturityTag, Section } from "../components/ui";
import { site } from "../config/site";

const PREREQUISITES: [name: string, detail: string, href?: string][] = [
  ["macOS or Linux", "Windows isn't supported for now"],
  ["Python 3.11 or newer", "with uv", "https://docs.astral.sh/uv/"],
  ["Docker", "installed and running", "https://docs.docker.com/get-started/get-docker/"],
  ["Git", "the project must be a Git repository"],
  ["Ollama", "only to let a model find the cause", "https://ollama.com"],
  ["Memory", "about 8 GB free for the default model, on top of what Docker uses"],
];

function Step({ title, children }: { title: string; children: ReactNode }) {
  return (
    <li className="border-t border-line py-7 first:border-t-0 first:pt-0">
      <h3 className="text-lg font-semibold">{title}</h3>
      <div className="mt-3 space-y-3 text-[15px] text-soft">{children}</div>
    </li>
  );
}

const code = "font-mono text-[0.9em] text-ink";

export function Install() {
  return (
    <Section
      id="get-started"
      title="Run it from source"
      intro="Newcomer isn't on PyPI yet, and its package name isn't confirmed. Until then, run it from a copy of the repository."
    >
      <div className="grid gap-12 lg:grid-cols-[minmax(0,4fr)_minmax(0,8fr)] lg:gap-16">
        <div>
          <h3 className="text-lg font-semibold">You need</h3>
          <ul className="mt-4 text-[15px]">
            {PREREQUISITES.map(([name, detail, href]) => (
              <li key={name} className="border-t border-line py-3">
                {href ? (
                  <a href={href} className="font-medium underline decoration-line-strong underline-offset-4 hover:decoration-ink">{name}</a>
                ) : (
                  <span className="font-medium">{name}</span>
                )}
                <span className="block text-sm text-soft">{detail}</span>
              </li>
            ))}
          </ul>
          <p className="mt-6 text-sm text-soft">
            It supports Python projects that use pip and Node projects that use npm. For others, give the setup
            commands with <code className={code}>--setup</code>.
          </p>
        </div>

        <ol>
          <Step title="1. Get the source">
            {site.githubUrl ? (
              <CopyCommand command={`git clone ${site.githubUrl}.git newcomer && cd newcomer`} />
            ) : (
              <p>The repository isn&rsquo;t public yet. The command to clone it will be here once it is.</p>
            )}
            <p>Run the following commands in that folder.</p>
          </Step>
          <Step title="2. Reproduce a failure">
            <CopyCommand command={'uv run newcomer investigate path/to/repo --command "npm test"'} />
            <p>This needs no model. The first run builds a container image of about 2 GB, which takes a few minutes.</p>
          </Step>
          <Step title="3. Let a local model find the cause">
            <CopyCommand command="ollama pull qwen3.5:9b" />
            <CopyCommand command={'uv run newcomer investigate path/to/repo --command "npm test" --diagnose'} />
            <p>The model is a download of about 8 GB, needed once. Choose another one with <code className={code}>--model</code>.</p>
          </Step>
          <Step title="4. Verify a repair">
            <CopyCommand command={'uv run newcomer investigate path/to/repo --command "npm test" --repairs repairs.json'} />
            <p>
              Checks repairs that you wrote down in <code className={code}>repairs.json</code>. Your own files are
              never changed: you apply the saved patch yourself.
            </p>
          </Step>
          <Step title="After the release">
            <div className="flex flex-wrap items-center gap-3">
              <MaturityTag level="planned" />
              <code className={`${code} [overflow-wrap:anywhere]`}>{site.plannedCommand}</code>
            </div>
            <p>One command from failure to verified patch, without a copy of the repository. It doesn&rsquo;t work yet.</p>
          </Step>
        </ol>
      </div>
    </Section>
  );
}
