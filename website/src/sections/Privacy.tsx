import { WIDTH } from "../components/ui";

const GROUPS = [
  {
    title: "What Newcomer keeps local",
    items: [
      "The model. Newcomer only talks to a model server on your own computer.",
      "The contents of your repository, command output and traces. There is no account and no hosted service.",
      "Your files, unchanged. A patch is saved for you to read and apply.",
    ],
  },
  {
    title: "Kept out of the containers",
    items: [
      "Host folders, environment variables, API keys and the Docker socket.",
      "Files that Git doesn't track.",
      "Your computer's own services and your local network, blocked by a firewall.",
    ],
  },
  {
    title: "Risks to know about",
    items: [
      "Containers have internet access to install packages. The project's code and its dependencies could use it to transmit data, including the files copied into the container.",
      "Ollama also offers cloud models, which it runs on its own servers. Newcomer refuses those that Ollama reports as such, but it can't check what a model server does with what it gets.",
      "Containers aren't a perfect boundary. Don't run code you believe is hostile.",
      "Reports hide what looks like a secret, but can miss some. Patches are saved unredacted.",
    ],
  },
];

const SAVED: [path: string, what: string][] = [
  ["~/.newcomer/investigations.db", "Investigations: events, command output and decisions. What looks like a secret is hidden first."],
  ["~/.newcomer/patches/", "Patches, exactly as they were tested and readable only by you."],
];

export function Privacy() {
  return (
    <div className={`${WIDTH} pb-20 md:pb-28`}>
      <div className="grid gap-10 md:grid-cols-3">
        {GROUPS.map((group, index) => (
          <section key={group.title} className={`border-t-2 pt-5 ${index === 2 ? "border-mark-warn" : "border-mark-code"}`}>
            <h2 className="text-xl font-semibold">{group.title}</h2>
            <ul className="mt-4 space-y-4 text-[15px] text-soft">
              {group.items.map((item) => <li key={item}>{item}</li>)}
            </ul>
          </section>
        ))}
      </div>
      <div className="mt-20 grid gap-12 md:grid-cols-2 md:gap-16">
        <section>
          <h2 className="text-xl font-semibold">What is saved, and where</h2>
          <dl className="mt-4">
            {SAVED.map(([path, what]) => (
              <div key={path} className="border-t border-line py-4">
                <dt className="font-mono text-[13px] [overflow-wrap:anywhere]">{path}</dt>
                <dd className="mt-1 text-[15px] text-soft">{what}</dd>
              </div>
            ))}
          </dl>
        </section>
        <section>
          <h2 className="text-xl font-semibold">This website</h2>
          <p className="mt-4 text-[15px] text-soft">
            It sets no cookies, has no analytics and loads nothing from other servers. Its host, GitHub
            Pages, may keep access logs.
          </p>
        </section>
      </div>
    </div>
  );
}
