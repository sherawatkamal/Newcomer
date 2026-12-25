import { Section } from "../components/ui";

const ROWS = [
  {
    guess: "Reads the error and explains it",
    gap: "The explanation may fit an error that never happened on a clean machine.",
    answer: "Reproduces the failure twice in new containers first",
  },
  {
    guess: "Settles on the first likely cause",
    gap: "A convincing story and the real cause look the same in a chat window.",
    answer: "Tests at least two explanations, each with a prediction made beforehand",
  },
  {
    guess: "Edits until the error is gone",
    gap: "Skipping the test or catching the error also makes it go away.",
    answer: "Refuses changes to tests, their settings and CI files",
  },
  {
    guess: "Reports that it is fixed",
    gap: "Nobody has checked what else the change broke.",
    answer: "Applies the patch to a fresh copy and compares every test it can",
  },
];

export function Problem() {
  return (
    <Section
      title="A plausible fix is still a guess"
      intro="Language models are good at writing fixes that look right. Whether one is right only shows when the failure has been reproduced, the cause tested and the result checked."
    >
      <div role="table" aria-label="Guessing compared with investigating" className="text-[15px]">
        <div role="row" className="hidden grid-cols-3 gap-8 pb-3 text-sm text-faint md:grid">
          <span role="columnheader">Unverified AI fix</span>
          <span role="columnheader">What can go wrong</span>
          <span role="columnheader">What Newcomer does</span>
        </div>
        {ROWS.map((row) => (
          <div role="row" key={row.guess} className="grid gap-x-8 gap-y-2 border-t border-line py-5 md:grid-cols-3">
            <p role="cell" className="text-soft">{row.guess}</p>
            <p role="cell" className="text-soft">{row.gap}</p>
            <p role="cell" className="border-l-2 border-mark-code pl-4 font-medium">{row.answer}</p>
          </div>
        ))}
      </div>
    </Section>
  );
}
