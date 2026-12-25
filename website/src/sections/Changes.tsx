import { MaturityTag, WIDTH } from "../components/ui";
import { changelog } from "../config/changelog";

export function Changes() {
  return (
    <ol className={`${WIDTH} pb-20 md:pb-28`}>
      {changelog.map(({ title, date, maturity, points }) => (
        <li key={title} className="grid gap-x-10 gap-y-3 border-t border-line py-8 md:grid-cols-[10rem_minmax(0,44rem)]">
          <p className="text-[15px] tabular-nums text-soft">{date ? <time dateTime={date}>{date}</time> : "In progress"}</p>
          <div>
            <div className="flex flex-wrap items-center gap-3">
              <h2 className="text-xl font-semibold">{title}</h2>
              <MaturityTag level={maturity} />
            </div>
            <ul className="mt-3 space-y-2 text-soft">{points.map((point) => <li key={point}>{point}</li>)}</ul>
          </div>
        </li>
      ))}
    </ol>
  );
}
