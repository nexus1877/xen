---
name: sql-and-postgres
description: Queries that are correct, indexed and safe, plus the migration that does not lock the table.
when_to_use: Writing SQL, designing a table, or debugging a slow or wrong query.
tags: [sql, postgres, data]
---

# SQL and Postgres

## When to load this

Any schema change, any query over a table you have not inspected, any slow
endpoint, any "why does this return duplicates".

## Procedure

1. Inspect before writing: `\d table`, row counts, and the indexes. Guess nothing
   about column types or nullability.
2. Write the query in parts: filter, then join, then aggregate. Run the filter
   alone first to see how many rows you are reasoning about.
3. Parameterise every value. String-built SQL is both an injection hole and a plan
   cache miss.
4. Read the plan for anything non-trivial: `EXPLAIN (ANALYZE, BUFFERS)`. A Seq Scan
   on a large table is the usual answer to "why is this slow".
5. For migrations: add columns nullable or with a default that does not rewrite
   the table, backfill in batches, add the index concurrently, and only then add
   the constraint.
6. Wrap multi-statement changes in a transaction, and know that DDL in Postgres is
   transactional (unlike MySQL).

## Traps

- `SELECT *` in application code: it breaks when a column is added and fetches
  bytes you do not use.
- Counting with a join that multiplies rows, then wondering why the total doubled.
- `NOT IN` with a nullable subquery: returns nothing, silently.
- Timezone-naive timestamps in a table that spans timezones; store `timestamptz`.
- Long transactions holding locks while waiting on a network call.

## How you know you got it right

The query returns the rows you predicted on a hand-checked sample, the plan uses
an index for the large table, and the migration can run on a live table without a
write lock you did not intend.
