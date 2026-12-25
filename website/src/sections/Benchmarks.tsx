import { CircleCheck, CircleMinus } from "lucide-react";
import { LINK, WIDTH } from "../components/ui";
import { evaluation, limitations, metrics, settings, speedup, testSuite, unsuccessful } from "../config/metrics";
import { repoFile } from "../config/site";

export function Benchmarks() {
  const longest = Math.max(...evaluation.runs.map((run) => run.seconds));
  const source = repoFile(evaluation.source);
  return (
    <div className={`${WIDTH} pb-20 md:pb-28`}>
      <dl className="grid gap-x-10 gap-y-10 md:grid-cols-3">
        {metrics.map((metric) => (
          <div key={metric.label} className="flex flex-col border-t border-line-strong pt-5">
            <dt className="order-2 mt-2 font-medium">{metric.label}</dt>
            <dd className="display order-1 text-5xl">{metric.value}</dd>
            <dd className="order-3 mt-1 text-sm text-soft">{metric.scope}</dd>
          </div>
        ))}
      </dl>

      <div className="mt-20 grid gap-12 lg:grid-cols-[minmax(0,8fr)_minmax(0,4fr)]">
        <div>
          <h2 className="text-2xl font-semibold">Every run of the diagnosis evaluation</h2>
          <p className="mt-2 text-soft">
            One run per repository on <time dateTime={evaluation.date}>{evaluation.date}</time>, with{" "}
            <code className="font-mono text-[0.9em]">{evaluation.model}</code> on {evaluation.machine}. No run was
            repeated or replaced. <em className="not-italic text-ink">Intervention-validated</em> means that a change the hypothesis called for removed
            the original failure, as predicted. That is evidence, not proof of the only cause.
          </p>
          <table className="mt-6 w-full text-left text-sm">
            <thead className="text-[13px] text-faint">
              <tr>
                <th scope="col" className="pb-2 font-normal">Repository</th>
                <th scope="col" className="hidden pb-2 pl-4 font-normal sm:table-cell">Experiments</th>
                <th scope="col" className="w-2/5 pb-2 pl-4 font-normal">Time</th>
              </tr>
            </thead>
            <tbody>
              {evaluation.runs.map((run) => {
                const Icon = run.validated ? CircleCheck : CircleMinus;
                return (
                  <tr key={run.repo} className="border-t border-line align-top">
                    <th scope="row" className="py-3.5 font-normal">
                      <span className="block font-mono text-[13px]">{run.repo}</span>
                      <span className={`mt-1 flex items-center gap-1.5 text-[13px] font-medium ${run.validated ? "text-code" : "text-warn"}`}>
                        <Icon aria-hidden className="size-3.5 shrink-0" /> {run.validated ? "Intervention-validated" : "Not validated"}
                      </span>
                      <span className="mt-0.5 block text-[13px] text-soft">{run.note}</span>
                    </th>
                    <td className="hidden py-3.5 pl-4 tabular-nums sm:table-cell">{run.experiments}</td>
                    <td className="py-3.5 pl-4">
                      <div className="flex items-center gap-2.5">
                        <span className="flex-1">
                          <span
                            aria-hidden
                            className={`block h-3 rounded-r ${run.validated ? "bg-mark-code" : "bg-mark-warn"}`}
                            style={{ width: `${(run.seconds / longest) * 100}%` }}
                          />
                        </span>
                        <span className="w-12 text-right tabular-nums">{run.seconds} s</span>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <div>
          <h2 className="text-2xl font-semibold">What these don&rsquo;t show</h2>
          <ul className="mt-4 space-y-4 text-[15px] text-soft">
            {limitations.map((text) => <li key={text} className="border-l border-line-strong pl-4">{text}</li>)}
          </ul>
          {source && (
            <a href={source} className={`mt-6 inline-block ${LINK}`}>
              Read the full evaluation
            </a>
          )}
        </div>
      </div>

      <div className="mt-20 grid gap-12 lg:grid-cols-[minmax(0,8fr)_minmax(0,4fr)]">
        <div>
          <h2 className="text-2xl font-semibold">Why two diagnoses were not validated</h2>
          <p className="mt-2 text-soft">In both, the agent named the right cause but couldn&rsquo;t back it, so its claim was refused. That counts as unsuccessful.</p>
          <dl className="mt-5">
            {unsuccessful.map(({ repo, why }) => (
              <div key={repo} className="grid gap-x-6 gap-y-1 border-t border-line py-4 sm:grid-cols-[8rem_1fr]">
                <dt className="font-mono text-[13px] leading-6">{repo}</dt>
                <dd className="text-[15px] text-soft">{why}</dd>
              </div>
            ))}
          </dl>
        </div>
        <div>
          <h2 className="text-2xl font-semibold">Limits of each run</h2>
          <dl className="mt-4 text-[15px]">
            {settings.map(([name, value]) => (
              <div key={name} className="flex justify-between gap-4 border-t border-line py-2.5">
                <dt className="text-soft">{name}</dt><dd className="text-right">{value}</dd>
              </div>
            ))}
          </dl>
        </div>
      </div>

      <div className="mt-20 grid gap-12 md:grid-cols-2 md:gap-16">
        <div>
          <h2 className="text-2xl font-semibold">Two containers instead of one</h2>
          <p className="mt-2 text-soft">
            Median of {speedup.trials} trials each, on one lightweight workload of {speedup.experiments} experiments.
          </p>
          <ul className="mt-6 space-y-4 text-[15px]">
            {([["One at a time", speedup.oneAtATime], ["Two at once", speedup.twoAtOnce]] as const).map(([name, seconds]) => (
              <li key={name}>
                <div className="flex justify-between gap-4"><span>{name}</span><span className="tabular-nums">{seconds.toFixed(2)} s</span></div>
                <div aria-hidden className="mt-1.5 h-3 rounded-r bg-mark-code" style={{ width: `${(seconds / speedup.oneAtATime) * 100}%` }} />
              </li>
            ))}
          </ul>
        </div>
        <div>
          <h2 className="text-2xl font-semibold">Newcomer&rsquo;s own tests</h2>
          <p className="mt-2 text-soft">All passed at the end of stage 4. None of them calls a model.</p>
          <dl className="mt-6 text-[15px]">
            {([["Unit tests", testSuite.unit], ["Tests with real containers", testSuite.docker]] as const).map(([name, count]) => (
              <div key={name} className="flex justify-between gap-4 border-t border-line py-2.5">
                <dt className="text-soft">{name}</dt><dd className="tabular-nums">{count}</dd>
              </div>
            ))}
          </dl>
        </div>
      </div>
    </div>
  );
}
