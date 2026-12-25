import { ActorKey, MaturityTag, Section } from "../components/ui";
import { features } from "../config/features";

export function Features() {
  return (
    <Section
      id="features"
      tone="panel"
      title="Every feature, and how far along it is"
      intro="Implemented parts work and are tested. Experimental parts run, but often don't succeed."
    >
      <ActorKey />
      <ul className="mt-8 border-b border-line">
        {features.map(({ title, icon: Icon, maturity, actor, body, flag }) => (
          <li
            key={title}
            className="grid gap-x-8 gap-y-2 border-t border-line py-6 md:grid-cols-[minmax(0,4fr)_minmax(0,6fr)_minmax(0,2fr)]"
          >
            <h3 className="flex items-start gap-3 text-lg font-semibold">
              <Icon aria-hidden className={`mt-1 size-5 shrink-0 ${actor === "model" ? "text-model" : "text-code"}`} />
              {title}
            </h3>
            <div>
              <p className="text-soft">{body}</p>
              {flag && <code className="mt-2 inline-block font-mono text-[13px] text-faint">{flag}</code>}
            </div>
            <div className="md:text-right"><MaturityTag level={maturity} /></div>
          </li>
        ))}
      </ul>
    </Section>
  );
}
