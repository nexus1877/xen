# Knowledge base

Drop `.md` files here and Xen indexes them on startup into SQLite FTS5; the
agent reaches them with `kb_search`. Chunks are split on blank lines and capped
at about 1800 characters, so headings and short paragraphs retrieve better than
one giant file.

Good things to put here:

- notes about a project the agent should not have to rediscover
- error messages you have already solved
- API quirks, model names, deployment steps
- glossary: what "nova", "Strix", "Luau" mean in this workspace

The index is rebuilt only when the database is empty, so after adding files
either delete `XEN_DATA_DIR/kb.sqlite` or call `kb_add`. A file that is already
indexed under the same source and title is skipped, so restarting does not
duplicate it.
