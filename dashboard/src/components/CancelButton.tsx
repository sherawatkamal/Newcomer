import { useState } from "react";
import { ApiError, post } from "../lib/api";
import type { Job } from "../lib/types";
import { Button } from "./ui";

export function CancelButton({ job }: { job: Job }) {
  const [asked, setAsked] = useState(false);
  const [problem, setProblem] = useState("");
  if (job.state === "cancelling") return <p role="status" className="text-sm text-soft">Stopping, and removing the containers</p>;
  if (!asked) return <Button look="danger" onClick={() => setAsked(true)}>Cancel investigation</Button>;
  const cancel = () => {
    post(`/api/jobs/${job.id}/cancel`, {}).catch((error: unknown) => setProblem(error instanceof ApiError ? error.message : String(error)));
  };
  return (
    <div className="flex flex-wrap items-center gap-3 text-sm">
      <span className={problem ? "text-fail" : "text-soft"}>{problem || "Stop it? It can't be continued later."}</span>
      <Button look="danger" onClick={cancel}>Stop it</Button>
      <Button onClick={() => setAsked(false)}>Keep running</Button>
    </div>
  );
}
