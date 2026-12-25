/** From the public website. */
export interface DiffLine {
  kind: "file" | "hunk" | "added" | "removed" | "context";
  text: string;
  before?: number;
  after?: number;
}

/** Splits a unified diff into lines with their numbers. */
export function parseDiff(patch: string): DiffLine[] {
  let before = 0;
  let after = 0;
  let inHunk = false;
  return patch.replace(/\n$/, "").split("\n").map((line): DiffLine => {
    const hunk = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/.exec(line);
    if (hunk) {
      before = Number(hunk[1]);
      after = Number(hunk[2]);
      inHunk = true;
      return { kind: "hunk", text: line };
    }
    if (line.startsWith("diff ")) inHunk = false;
    if (!inHunk || line.startsWith("\\")) return { kind: "file", text: line };
    if (line.startsWith("+")) return { kind: "added", text: line.slice(1), after: after++ };
    if (line.startsWith("-")) return { kind: "removed", text: line.slice(1), before: before++ };
    return { kind: "context", text: line.slice(1), before: before++, after: after++ };
  });
}
