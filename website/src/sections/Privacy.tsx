import { Section } from "../components/ui";

const GROUPS = [
  {
    title: "Stays on your computer",
    items: [
      "The model. Only models on your own computer are supported so far.",
      "Your code, command output and traces. No account and no hosted service.",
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
      "Containers have internet access to install packages. Code in the project could use it to send data out.",
      "Containers aren't a perfect boundary. Don't run code you believe is hostile.",
      "Reports hide what looks like a secret, but can miss some. Patches are saved unredacted.",
    ],
  },
];

export function Privacy() {
  return (
    <Section
      id="privacy"
      title="Your code stays with you"
      intro="Model, containers and records all run or live on your own computer. The parts that aren't airtight are listed too."
    >
      <div className="grid gap-10 md:grid-cols-3">
        {GROUPS.map((group, index) => (
          <div key={group.title} className={`border-t-2 pt-5 ${index === 2 ? "border-mark-warn" : "border-mark-code"}`}>
            <h3 className="text-lg font-semibold">{group.title}</h3>
            <ul className="mt-4 space-y-4 text-[15px] text-soft">
              {group.items.map((item) => <li key={item}>{item}</li>)}
            </ul>
          </div>
        ))}
      </div>
    </Section>
  );
}
