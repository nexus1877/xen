---
name: data-and-csv
description: Read, clean and write tabular data without silently corrupting it.
when_to_use: CSV, TSV, JSON lines, spreadsheets, or any "analyse this file" task.
tags: [data, csv, python]
---

# Data and CSV

## When to load this

Any file of rows, any aggregation, any export, any "how many" question about a
dataset.

## Procedure

1. Look before parsing: file size, first five lines, delimiter, encoding, whether
   there is a header, and whether quoted fields contain newlines.
2. Read with a real parser (`csv.DictReader`, `pandas.read_csv` with explicit
   `dtype=str` for ids). Never split on commas.
3. Profile the columns: row count, null count, distinct count, min and max for
   numbers, length range for strings. The anomalies are the task.
4. Keep ids as strings. Leading zeros, long integers and phone numbers are not
   numbers.
5. Normalise deliberately: trim, lowercase where it is a key, parse dates with an
   explicit format and timezone, and record every row you drop and why.
6. Write with the same care: quote fields that need it, use UTF-8, and keep the
   header stable.

## Traps

- Excel opening a CSV and turning `00123` into `123`; export as text or use TSV.
- Assuming one delimiter or one encoding across files.
- Silently dropping rows that fail to parse, then reporting a total that is wrong.
- Summing floats for money; use integers of cents or `Decimal`.
- Aggregating before deduplicating, then wondering why counts are inflated.

## How you know you got it right

The row counts reconcile: rows in = rows out + rows dropped, with a reason for
each drop, and a hand-checked sample row appears unchanged in the output.
