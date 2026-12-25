import { useEffect } from "react";
import { CancelButton } from "../components/CancelButton";
import { Code, Empty, LinkButton, Loading, PageTitle, Panel, Problem } from "../components/ui";
import { useLive } from "../lib/live";
import { navigate } from "../lib/router";

/** Before the first event is saved: the model is loaded, the repo copied, and maybe the image built. */
export function Starting() {
  const { job } = useLive();
  const id = job?.investigation_id;
  useEffect(() => { if (id) navigate(`/investigations/${id}`, { replace: true }); }, [id]);
  if (job === undefined) return <Loading />;
  if (!job) return <Empty>Nothing is running.</Empty>;
  return (
    <>
      <PageTitle title={job.active ? "Getting ready" : job.state === "cancelled" ? "Cancelled" : "It could not start"} intro={<>{job.repo}: <Code>{job.command}</Code></>} action={job.active ? <CancelButton job={job} /> : <LinkButton href="/new">New investigation</LinkButton>} />
      {job.message && <div className="mb-5"><Problem>{job.message}</Problem></div>}
      <Panel title="Progress">
        {job.lines.length > 0 && <ol className="space-y-1 font-mono text-[13px] text-soft">{job.lines.map((line, index) => <li key={index}>{line}</li>)}</ol>}
        {job.active ? <Loading what={job.state === "cancelling" ? "Stopping" : "Preparing the investigation"} /> : !job.lines.length && <p className="text-sm text-soft">Nothing ran.</p>}
      </Panel>
    </>
  );
}
