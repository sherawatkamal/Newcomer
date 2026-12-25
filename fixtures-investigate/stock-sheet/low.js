const { readFileSync } = require("node:fs");
const parse = require("csv-parse/lib/sync");

const rows = parse(readFileSync(process.argv[2]), { columns: true });
for (const row of rows.filter((item) => Number(item.count) < 10)) {
  console.log(`${row.item}: ${row.count} left`);
}
