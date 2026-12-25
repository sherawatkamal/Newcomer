import { ArrowUpRight } from "lucide-react";
import { GitHubLink, Section } from "../components/ui";
import { repoFile, site } from "../config/site";

const DOCS: { title: string; body: string; path: string | null; missing?: string }[] = [
  { title: "User guide", body: "Requirements, options, file formats and exit codes", path: "README.md" },
  { title: "Design and rules", body: "How evidence is judged, what is protected, and what isn't detected", path: "docs/investigate-plan.md" },
  { title: "Evaluation", body: "Method, all results, and why two runs failed", path: "docs/investigate-evaluation.md" },
  { title: "Contributing", body: "How to report a problem or propose a change", path: site.contributingFile, missing: "Not written yet" },
  { title: "License", body: "Terms for using and changing the code", path: site.licenseFile, missing: "To be chosen before the release" },
];

const VERDICTS: [verdict: string, exitCode: number, meaning: string][] = [
  ["verified", 0, "The failure is gone, and what passed before still passes"],
  ["verified_without_regression_tests", 3, "The failure is gone, but no test could show if something else broke"],
  ["rejected", 1, "It still fails, breaks something, or touches protected files"],
  ["inconclusive", 5, "Not enough evidence"],
  ["error", 2, "The check itself failed"],
];

export function Documentation() {
  return (
    <Section id="documentation" title="Documentation and contributing">
      <div className="grid gap-14 lg:grid-cols-2 lg:gap-16">
        <div>
          <ul className="border-b border-line">
            {DOCS.map(({ title, body, path, missing }) => {
              const href = repoFile(path);
              const content = (
                <>
                  <span>
                    <span className="block font-medium">{title}</span>
                    <span className="block text-sm text-soft">{body}</span>
                  </span>
                  {href ? (
                    <ArrowUpRight aria-hidden className="size-4 shrink-0 text-soft" />
                  ) : (
                    <span className="shrink-0 text-right text-[13px] text-faint">{path ? "Not public yet" : missing}</span>
                  )}
                </>
              );
              const style = "flex items-center justify-between gap-6 py-4";
              return (
                <li key={title} className="border-t border-line">
                  {href ? <a href={href} className={`${style} hover:text-model`}>{content}</a> : <div className={style}>{content}</div>}
                </li>
              );
            })}
          </ul>
          <div className="mt-8"><GitHubLink label="View GitHub" variant="button" /></div>
        </div>
        <div>
          <h3 className="text-lg font-semibold">Verdicts on a repair</h3>
          <p className="mt-2 text-[15px] text-soft">Use the exit code in scripts. &ldquo;Verified&rdquo; doesn&rsquo;t mean proven correct.</p>
          <table className="mt-5 w-full text-left text-sm">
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
                    <code className="font-mono text-[13px] [overflow-wrap:anywhere]">{verdict}</code>
                    <span className="block text-soft">{meaning}</span>
                  </th>
                  <td className="py-3 pl-4 text-right font-mono tabular-nums">{exitCode}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </Section>
  );
}
