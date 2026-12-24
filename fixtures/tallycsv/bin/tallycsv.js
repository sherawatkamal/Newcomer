#!/usr/bin/env node
import { readFileSync } from "node:fs";
import { parse } from "csv-parse/sync";

const [file, groupBy, sumOf] = process.argv.slice(2);
if (!sumOf) {
  console.error("Usage: tallycsv <file> <group column> <sum column>");
  process.exit(1);
}

const totals = new Map();
for (const row of parse(readFileSync(file), { columns: true })) {
  totals.set(row[groupBy], (totals.get(row[groupBy]) ?? 0) + Number(row[sumOf]));
}

const width = Math.max(...[...totals.keys()].map((key) => key.length));
for (const [key, total] of [...totals].sort((a, b) => b[1] - a[1])) {
  console.log(`${key.padEnd(width)}  ${total.toFixed(2)}`);
}
