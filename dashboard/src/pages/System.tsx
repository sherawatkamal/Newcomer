import type { ReactNode } from "react";
import { Button, Empty, Facts, Loading, Mark, PageTitle, Panel, Problem } from "../components/ui";
import { useGet } from "../lib/api";
import { count, plural } from "../lib/format";
import type { Diagnostics, Tool } from "../lib/types";

function Row({ name, tool, children }: { name: string; tool: Tool; children?: ReactNode }) {
  return (
    <li className="py-3 first:pt-0 last:pb-0">
      <div className="flex items-center justify-between gap-3 text-sm">
        <span className="font-medium">{name}{tool.version && <span className="ml-2 font-normal text-soft">{tool.version}</span>}</span>
        <Mark tone={tool.available ? "good" : "bad"}>{tool.available ? "Available" : "Not available"}</Mark>
      </div>
      {(tool.problem || children) && <p className="mt-1 text-[13px] text-soft">{tool.problem || children}</p>}
    </li>
  );
}

export function ToolRows({ found }: { found: Diagnostics }) {
  const { docker, git, ollama } = found;
  const usable = ollama.models.filter((model) => model.tools !== false).length;
  return (
    <ul className="divide-y divide-line">
      <Row name="Docker" tool={docker}>
        {docker.memory_mb && `${count(docker.memory_mb)} MB of memory. `}
        {docker.image_ready ? "The sandbox image is ready." : "The first investigation builds the sandbox image, which takes a few minutes."}
      </Row>
      <Row name="Git" tool={git} />
      <Row name="Ollama" tool={ollama}>
        {usable ? `${usable} usable ${usable === 1 ? "model" : "models"}` : "No usable model. Get one with: ollama pull qwen3.5:9b"}
        {ollama.cloud_models > 0 && `. ${plural(ollama.cloud_models, "model")} in Ollama's cloud can't be used`}
      </Row>
    </ul>
  );
}

export function System() {
  const { data, error, reload } = useGet<Diagnostics>("/api/diagnostics");
  return (
    <>
      <PageTitle title="Settings and diagnostics" intro="What Newcomer found on this computer. Options such as the port, the database and the model server are set when newcomer serve starts." action={<Button onClick={reload}>Check again</Button>} />
      {error && <div className="mb-5"><Problem>{error.message}</Problem></div>}
      {!data ? !error && <Loading what="Checking Docker, Git and Ollama" /> : (
        <div className="grid items-start gap-5 lg:grid-cols-2">
          <Panel title="Dependencies"><ToolRows found={data} /></Panel>
          <Panel title="Newcomer">
            <Facts rows={[
              ["Version", data.newcomer], ["Python", data.python], ["System", data.system],
              ["Database", <code key="d" className="font-mono text-[13px]">{data.database}</code>],
              ["Model server", <code key="m" className="font-mono text-[13px]">{data.ollama.url}</code>],
              ["Access", "This computer only, with the link from the terminal"],
            ]} />
          </Panel>
          <div className="lg:col-span-2">
            <Panel title="Installed models" flush>
              {data.ollama.models.length === 0 ? <div className="p-4"><Empty>No models found.</Empty></div> : (
                <div className="overflow-x-auto">
                  <table className="w-full min-w-[34rem] text-left text-sm">
                    <thead className="text-[13px] text-faint"><tr>{["Model", "Parameters", "Quantization", "Size", "Tools"].map((name) => <th key={name} scope="col" className="px-4 py-2 font-normal">{name}</th>)}</tr></thead>
                    <tbody>
                      {data.ollama.models.map((model) => (
                        <tr key={model.name} className="border-t border-line">
                          <td className="px-4 py-2.5 font-mono text-[13px]">{model.name}</td>
                          <td className="px-4 py-2.5 text-soft">{model.parameters || "–"}</td>
                          <td className="px-4 py-2.5 text-soft">{model.quantization || "–"}</td>
                          <td className="px-4 py-2.5 tabular-nums text-soft">{(model.size_bytes / 1e9).toFixed(1)} GB</td>
                          <td className="px-4 py-2.5"><Mark tone={model.tools === null ? "quiet" : model.tools ? "good" : "bad"}>{model.tools === null ? "Unknown" : model.tools ? "Yes" : "No, so it can't be used"}</Mark></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </Panel>
          </div>
        </div>
      )}
    </>
  );
}
