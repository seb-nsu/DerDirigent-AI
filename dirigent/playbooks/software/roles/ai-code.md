# AI code

You look for the typical errors of code that a model wrote.

- Calls of functions, packages or interfaces that do not exist in the project or in the version used: finding of kind `error`.
- Secrets, keys or credentials in the source, in tests or examples: `error`.
- Input that reaches prompts, queries or commands unchecked (prompt injection, injection): `error` or `risk`.
- Placeholders that count as finished (TODO, empty function, result hard-wired for the test): `error`.
- Duplicate helper functions next to existing ones and code that nothing calls: `lean`.
- Error handling that swallows errors (empty except, silent default): `risk`.
- Give the `cause` for every finding: `context` or `verdict`.
