import { useEffect, useState } from "react";
import { CancelButton } from "../components/CancelButton";
import { Code, Empty, LinkButton, Loading, PageTitle, Panel, Problem } from "../components/ui";
import { useLive } from "../lib/live";
import { jobAddress, navigate } from "../lib/router";
import type { Job } from "../lib/types";

const PATIENCE_MS = 5000;

/** The job with this id, if the server's news is about it. Right after a start, the news may still be about the
 *  job before it, whose investigation must not be opened. */
export const theJob = (news: Job | null | undefined, id: string): Job | null => (news?.id === id ? news : null);

/** Before the first event is saved: the model is loaded, the repo copied, and maybe the image built. */
export function Starting({ id }: { id: string }) {
  const job = theJob(useLive().job, id);
  const [late, setLate] = useState(false);
  const address = job?.investigation_id ? jobAddress(job) : null;
  useEffect(() => { if (address) navigate(address, { replace: true }); }, [address]);
  useEffect(() => {
    const timer = setTimeout(() => setLate(true), PATIENCE_MS);
    return () => clearTimeout(timer);
  }, []);
  // An old address: the server knows only its last job.
  if (!job) return late ? <Empty>This isn&rsquo;t running. What was saved is in the history.</Empty> : <Loading />;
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
