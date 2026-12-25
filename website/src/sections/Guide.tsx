import type { ReactNode } from "react";
import { CopyCommand } from "../components/CopyCommand";
import { useLinks } from "../components/page";
import { LINK, MaturityTag, WIDTH } from "../components/ui";
import { repoFile, site } from "../config/site";

const PREREQUISITES: [name: string, detail: string, href?: string][] = [
  ["macOS or Linux", "Windows isn't supported for now"],
  ["Python 3.11 or newer, and uv", "uv installs what Newcomer needs", "https://docs.astral.sh/uv/"],
  ["Docker", "installed and running", "https://docs.docker.com/get-started/get-docker/"],
  ["Git", "the project must be a Git repository"],
  ["Ollama", "only to let a model find the cause and write a repair", "https://ollama.com"],
  ["Memory", "about 8 GB free for the default model, on top of what Docker uses"],
];

const PLAN = `{
  "hypotheses": [
    { "id": "H1", "statement": "Werkzeug 3 is too new for Flask 2.0", "category": "dependency" }
  ],
  "experiments": [
    {
      "hypothesis_id": "H1",
      "action": {
        "kind": "intervene",
        "changes": [{ "kind": "package", "language": "python", "name": "werkzeug", "version": "2.3.8" }]
      },
      "expectation": { "kind": "target", "result": "passes" }
    }
  ]
}`;

const REPAIRS = `{
  "repairs": [
    {
      "explanation": "Rounding up creates cents, so round down and hand out the rest",
      "edits": [{ "path": "src/split.js", "old": "Math.round(", "new": "Math.floor(" }]
    }
  ]
}`;

const OPTIONS: [option: string, meaning: string][] = [
  ["--expect TEXT", "Part of the error you see, so that another error isn't mistaken for it"],
  ["--setup COMMAND", "What to run first. Repeat it for more commands. By default, it is found in the project's files."],
  ["--check COMMAND", "Must still work after a repair. By default, the project's tests."],
  ["--accept COMMAND", "A check of the behavior you expect. A repair must make it succeed, also if it fails now."],
  ["--folder FOLDER", "Where the commands start, inside the repository"],
  ["--timeout SECONDS", "Time limit for each command, 300 by default"],
  ["--at-once N", "Experiments that run at the same time, 2 by default"],
  ["--diagnose", "Lets a local model look for the cause"],
  ["--fix", "Like --diagnose, then writes a patch and verifies it from scratch. It is saved, never applied."],
  ["--max-experiments N", "Changes to try, 12 by default"],
  ["--max-observations N", "Commands that only look, 8 by default"],
  ["--max-repairs N", "Patches to verify before giving up, 3 by default"],
  ["--max-tokens N", "For the diagnosis, and again for the repair"],
  ["--max-rounds N", "Rounds of experiments when a model investigates, 6 by default"],
  ["--max-minutes N", "Time limit for all experiments and the model together, and again for a repair, 30 by default"],
  ["--show ID", "Shows a saved investigation again. With --json, all of it as JSON."],
];

const VERDICTS: [verdict: string, exitCode: number, meaning: string][] = [
  ["verified", 0, "The failure is gone, and every test that passed before still passes, compared by name"],
  ["target_resolved", 3, "The failing command passes, but nothing showed test by test that the rest still works. Not verified: the patch may be wrong, so review it"],
  ["rejected", 1, "It still fails, breaks something, or touches protected files"],
  ["inconclusive", 5, "Not enough evidence"],
  ["error", 2, "The check itself failed"],
];

const DOCS: { title: string; body: string; path: string }[] = [
  { title: "User guide", body: "The README, with all options and formats", path: "README.md" },
  { title: "Design and rules", body: "How evidence is judged, and what isn't detected", path: "docs/investigate-plan.md" },
  { title: "Evaluation", body: "Method, all results, and why runs failed", path: "docs/investigate-evaluation.md" },
  { title: "Contributing", body: "How to report a problem or propose a change", path: site.contributingFile },
  { title: "License", body: `${site.license}`, path: site.licenseFile },
  { title: "Example investigations", body: "Three recorded runs in full, with one wrong patch", path: "docs/demos/README.md" },
  { title: "Dashboard", body: "Options, security and how it works", path: "docs/dashboard.md" },
];

const TOC = [
  ["requirements", "Requirements"],
  ["get-started", "Get started"],
  ["dashboard", "Dashboard"],
  ["explanations", "Test your own explanations"],
  ["repairs", "Verify a repair"],
  ["options", "Options"],
  ["verdicts", "Verdicts and exit codes"],
  ["repository", "In the repository"],
] as const;

const code = "font-mono text-[0.9em] text-ink";

function Part({ id, children }: { id: (typeof TOC)[number][0]; children: ReactNode }) {
  return (
    <section aria-labelledby={id} className="border-t border-line py-10 first:border-t-0 first:pt-0">
      <h2 id={id} className="text-2xl font-semibold">{TOC.find(([key]) => key === id)?.[1]}</h2>
      <div className="mt-5 space-y-4 text-soft">{children}</div>
    </section>
  );
}

function Step({ title, children }: { title: string; children: ReactNode }) {
  return (
    <li className="space-y-3 pt-4">
      <h3 className="text-lg font-semibold text-ink">{title}</h3>
      {children}
    </li>
  );
}

export function Guide() {
  const { to } = useLinks();
  return (
    <div className={`${WIDTH} grid gap-12 pb-20 md:pb-28 lg:grid-cols-[13rem_minmax(0,46rem)] lg:gap-20`}>
      <nav aria-label="On this page" className="h-fit text-[15px] lg:sticky lg:top-24">
        <p className="mb-2 text-sm text-faint">On this page</p>
        {TOC.map(([id, label]) => (
          <a key={id} href={`#${id}`} className="block py-1.5 text-soft transition-colors hover:text-ink">{label}</a>
        ))}
      </nav>

      <div className="min-w-0">
        <Part id="requirements">
          <ul className="grid gap-x-8 sm:grid-cols-2">
            {PREREQUISITES.map(([name, detail, href]) => (
              <li key={name} className="border-t border-line py-3 text-[15px]">
                {href ? <a href={href} className={`font-medium text-ink ${LINK}`}>{name}</a> : <span className="font-medium text-ink">{name}</span>}
                <span className="block text-sm">{detail}</span>
              </li>
            ))}
          </ul>
          <p>
            Python projects that use pip and Node projects that use npm are supported. For others, give the setup
            commands with <code className={code}>--setup</code>.
          </p>
        </Part>

        <Part id="get-started">
          <p>This is a Developer Preview, version {site.version}. It isn&rsquo;t released or on PyPI yet, so it runs from a copy of the repository.</p>
          <ol className="space-y-6">
            <Step title="1. Get the source">
              {site.sourcePublished ? (
                <CopyCommand command={`git clone ${site.githubUrl}.git && cd Newcomer`} />
              ) : (
                <p>The source isn&rsquo;t published yet. The command to clone it will be here once it is.</p>
              )}
              <p>Run the following commands in that folder.</p>
            </Step>
            <Step title="2. Check your computer">
              <CopyCommand command="uv run newcomer doctor" />
              <p>It says what is missing and what to do about it. It installs and changes nothing.</p>
            </Step>
            <Step title="3. Reproduce a failure">
              <CopyCommand command={'uv run newcomer investigate path/to/repo --command "npm test"'} />
              <p>This needs no model. The first run builds a container image of about 2 GB, which takes a few minutes.</p>
            </Step>
            <Step title="4. Let a local model find the cause">
              <CopyCommand command="ollama pull qwen3.5:9b" />
              <CopyCommand command={'uv run newcomer investigate path/to/repo --command "npm test" --diagnose'} />
              <p>The model is a download of about 8 GB, needed once. Choose another one with <code className={code}>--model</code>.</p>
            </Step>
            <Step title="5. Let it write a repair, too">
              <CopyCommand command={'uv run newcomer investigate path/to/repo --command "npm test" --fix'} />
              <p className="flex flex-wrap items-center gap-3"><MaturityTag level="experimental" /> It fails more often than it works. Read every patch before you apply it.</p>
            </Step>
            <Step title="Once it is on PyPI">
              <p className="flex flex-wrap items-center gap-3">
                <MaturityTag level="planned" /> <code className={`${code} [overflow-wrap:anywhere]`}>{site.plannedCommand}</code>
              </p>
              <p>The same without a copy of the repository. It doesn&rsquo;t work yet.</p>
            </Step>
          </ol>
        </Part>

        <Part id="dashboard">
          <p>
            A web application on your own computer to start, watch and read investigations. It shows the same saved
            investigations as the command line. Build its pages once, which needs Node.js 22.18 or newer:
          </p>
          <CopyCommand command="(cd dashboard && npm ci && npm run build)" />
          <p>Then start it. The browser opens by itself, and Ctrl+C ends it.</p>
          <CopyCommand command="uv run --extra web newcomer serve" />
          <p>
            Once Newcomer is on PyPI, <code className={`${code} [overflow-wrap:anywhere]`}>pip install &#39;newcomer[web]&#39;</code> will
            include the built pages, so it won&rsquo;t need Node.js, npm or uv. It isn&rsquo;t there yet.
          </p>
          <p>
            It listens only on your computer. The link that it prints gives access until it stops, so don&rsquo;t share it.
          </p>
        </Part>

        <Part id="explanations">
          <p>Write down what you think the cause is, what to change, and what you expect. For example, in <code className={code}>plan.json</code>:</p>
          <CopyCommand command={PLAN} label="plan.json example" />
          <CopyCommand command={'uv run newcomer investigate path/to/repo --command "python -m pytest" --experiments plan.json'} />
          <p>
            A change can be a <code className={code}>package</code>, a <code className={code}>runtime</code> version, an
            environment <code className={code}>variable</code> or an <code className={code}>edit</code> of a file. Each
            experiment runs in a container of its own.
          </p>
        </Part>

        <Part id="repairs">
          <p>Write the repair as exact edits, for example in <code className={code}>repairs.json</code>. The <code className={code}>old</code> text must occur exactly once in the file.</p>
          <CopyCommand command={REPAIRS} label="repairs.json example" />
          <CopyCommand command={'uv run newcomer investigate path/to/repo --command "npm test" --repairs repairs.json'} />
          <p>Your own files are never changed. The patch is saved, and you apply it yourself.</p>
        </Part>

        <Part id="options">
          <dl className="text-[15px]">
            {OPTIONS.map(([option, meaning]) => (
              <div key={option} className="grid gap-x-6 gap-y-1 border-t border-line py-3 sm:grid-cols-[13rem_1fr]">
                <dt className="font-mono text-[13px] leading-6 text-ink">{option}</dt>
                <dd>{meaning}</dd>
              </div>
            ))}
          </dl>
        </Part>

        <Part id="verdicts">
          <p>What Newcomer says about a repair. Use the exit code in scripts. &ldquo;Verified&rdquo; doesn&rsquo;t mean proven correct.</p>
          <table className="w-full text-left text-sm">
            <thead className="text-[13px] text-faint">
              <tr>
                <th scope="col" className="pb-2 font-normal">Verdict</th>
                <th scope="col" className="pb-2 pl-4 text-right font-normal">Exit code</th>
              </tr>
            </thead>
            <tbody>
              {VERDICTS.map(([verdict, exitCode, meaning]) => (
                <tr key={verdict} className="border-t border-line align-top">
                  <th scope="row" className="py-3 font-normal">
                    <code className="font-mono text-[13px] text-ink [overflow-wrap:anywhere]">{verdict}</code>
                    <span className="block">{meaning}</span>
                  </th>
                  <td className="py-3 pl-4 text-right font-mono tabular-nums text-ink">{exitCode}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Part>

        <Part id="repository">
          <ul>
            {DOCS.map(({ title, body, path }) => {
              const href = repoFile(path);
              return (
                <li key={title} className="flex items-center justify-between gap-6 border-t border-line py-4 text-[15px]">
                  <span>
                    {href ? <a href={href} className={`font-medium text-ink ${LINK}`}>{title}</a> : <span className="font-medium text-ink">{title}</span>}
                    <span className="block text-sm">{body}</span>
                  </span>
                  {!href && <span className="shrink-0 text-right text-[13px] text-faint">Not published yet</span>}
                </li>
              );
            })}
          </ul>
          <p>
            For how the parts work together, see the <a href={to("architecture")} className={`text-ink ${LINK}`}>architecture</a>.
          </p>
        </Part>
      </div>
    </div>
  );
}
