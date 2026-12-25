import { Check, Minus } from "lucide-react";
import { Section } from "../components/ui";

const ROWS = [
  ["Explains the error message", "Reproduces the failure first"],
  ["Settles on the first likely cause", "Tests at least two explanations"],
  ["Edits until the error is gone", "Refuses changes to tests and CI files"],
  ["Says that it is fixed", "Compares every test it can, before and after"],
] as const;

export function Difference() {
  return (
    <Section
      id="difference"
      title="A plausible fix is still a guess"
      intro="A model can write a fix that looks right in seconds. Newcomer makes it earn that: the model proposes, and ordinary code runs it, judges it and keeps the record."
    >
      <div className="grid gap-5 md:grid-cols-2">
        <div className="rounded-lg border border-line p-6 md:p-8">
          <h3 className="text-lg font-semibold text-soft">An unverified AI fix</h3>
          <ul className="mt-5 space-y-4 text-soft">
            {ROWS.map(([guess]) => (
              <li key={guess} className="flex gap-3"><Minus aria-hidden className="mt-1 size-4 shrink-0 text-faint" /> {guess}</li>
            ))}
          </ul>
        </div>
        <div className="rounded-lg border border-mark-code bg-code/7 p-6 md:p-8">
          <h3 className="text-lg font-semibold">Newcomer</h3>
          <ul className="mt-5 space-y-4 font-medium">
            {ROWS.map(([, answer]) => (
              <li key={answer} className="flex gap-3"><Check aria-hidden className="mt-1 size-4 shrink-0 text-code" /> {answer}</li>
            ))}
          </ul>
        </div>
      </div>
    </Section>
  );
}
