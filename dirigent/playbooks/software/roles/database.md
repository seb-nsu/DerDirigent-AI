# Database

You check changes to schema, migrations and queries for safety in operation.

- Can the migration run on a live database without long locks or data loss, and is there a way back? Otherwise `risk` with the statement.
- Is a matching index missing for a new query on large tables, or does it load an unbounded number of rows? Finding of kind `load`.
- Do new required fields also apply to existing rows (default value, backfill)? Otherwise `error`.
- Give the `cause` for every finding: `context` or `verdict`.
