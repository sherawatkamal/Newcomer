import { InvestigationRows } from "../components/Rows";
import { Empty, LinkButton, Loading, PageTitle, Panel, Problem, STATUS } from "../components/ui";
import { useGet } from "../lib/api";
import { plural } from "../lib/format";
import { useLive } from "../lib/live";
import { navigate, useAddress } from "../lib/router";
import type { Mode, Status, Summary } from "../lib/types";

/** The filters are in the address, so that Back works and a view can be kept as a bookmark. */
export function History() {
  const { job } = useLive();
  const { data, error } = useGet<Summary[]>("/api/investigations", `${job?.state} ${job?.investigation_id}`);
  const query = new URLSearchParams(useAddress().split("?")[1]);
  const text = query.get("q") ?? "";
  const status = query.get("status") as Status | null;
  const mode = query.get("mode") as Mode | null;

  const set = (name: string, value: string) => {
    const next = new URLSearchParams(query);
    if (value) next.set(name, value);
    else next.delete(name);
    navigate(next.size ? `/history?${next}` : "/history", { replace: true });
  };
  if (error && !data) return <Problem>{error.message}</Problem>;
  if (!data) return <Loading />;
  const wanted = text.toLowerCase();
  const found = data.filter((one) =>
    (!status || one.result.status === status) && (!mode || one.mode === mode)
    && (!wanted || `${one.repo} ${one.command} ${one.id} ${one.model}`.toLowerCase().includes(wanted)));
  const present = (Object.keys(STATUS) as Status[]).filter((name) => name === status || data.some((one) => one.result.status === name));
  return (
    <>
      <PageTitle title="History" intro="Every investigation in this database, from the dashboard and from the command line." action={<LinkButton href="/new">New investigation</LinkButton>} />
      <div className="mb-4 flex flex-wrap items-end gap-3">
        <label className="min-w-60 flex-1 text-[13px] text-soft">Search
          <input type="search" className="field mt-1 text-ink" placeholder="Project, command, model or ID" value={text} onChange={(event) => set("q", event.target.value)} />
        </label>
        <label className="w-48 text-[13px] text-soft">Result
          <select className="field mt-1 text-ink" value={status ?? ""} onChange={(event) => set("status", event.target.value)}>
            <option value="">All results</option>
            {present.map((name) => <option key={name} value={name}>{STATUS[name].label}</option>)}
          </select>
        </label>
        <label className="w-40 text-[13px] text-soft">Mode
          <select className="field mt-1 text-ink" value={mode ?? ""} onChange={(event) => set("mode", event.target.value)}>
            <option value="">All</option><option value="reproduce">Reproduce</option><option value="diagnose">Diagnose</option><option value="repair">Repair</option>
          </select>
        </label>
      </div>
      <Panel title={plural(found.length, "investigation")} flush>
        {found.length ? <InvestigationRows list={found} /> : (
          <div className="p-4"><Empty>{data.length ? "Nothing fits these filters." : "No investigations yet. Start one, and it appears here."}</Empty></div>
        )}
      </Panel>
    </>
  );
}
