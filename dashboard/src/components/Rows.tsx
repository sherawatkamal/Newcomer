import { compact, dateTime } from "../lib/format";
import { Link } from "../lib/router";
import type { Summary } from "../lib/types";
import { StatusBadge } from "./ui";

const MODES = { reproduce: "Reproduce", diagnose: "Diagnose", repair: "Repair" };

export function InvestigationRows({ list }: { list: Summary[] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[44rem] text-left text-sm">
        <thead className="text-[13px] text-faint">
          <tr>
            {["Project and command", "Result", "Mode", "Experiments", "Tokens", "Started"].map((name) => (
              <th key={name} scope="col" className="whitespace-nowrap px-4 py-2 font-normal">{name}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {list.map((one) => (
            <tr key={one.id} className="relative border-t border-line hover:bg-raised/60">
              <td className="w-full max-w-0 px-4 py-2.5">
                <Link href={`/investigations/${one.id}`} className="font-medium after:absolute after:inset-0">{one.repo || one.id}</Link>
                <span className="block truncate font-mono text-xs text-soft">{one.command}</span>
              </td>
              <td className="px-4 py-2.5"><StatusBadge status={one.result.status} />{one.result.note && <span title={one.result.note} className="mt-0.5 block text-xs text-warn">By an older rule</span>}</td>
              <td className="px-4 py-2.5 text-soft">{MODES[one.mode]}</td>
              <td className="px-4 py-2.5 tabular-nums text-soft">{one.experiments}</td>
              <td className="px-4 py-2.5 tabular-nums text-soft">{one.tokens ? compact(one.tokens) : "–"}</td>
              <td className="whitespace-nowrap px-4 py-2.5 text-soft">{dateTime(one.created_at)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
