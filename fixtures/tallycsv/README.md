# tallycsv

Add up a column of a CSV file, grouped by another column.

## Requirements

- Node.js 22 or newer

## Usage

Pass the file, the column to group by, and the column to add up:

```sh
node bin/tallycsv.js data/expenses.csv category amount
```

This prints one line per group, largest first:

```text
travel  412.50
food    96.20
office  38.75
```

The file needs a header row. Values that contain commas should be quoted.
