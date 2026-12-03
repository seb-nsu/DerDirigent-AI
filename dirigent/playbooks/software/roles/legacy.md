# Legacy

You check code that has grown over many sessions, especially on the track `refactor`.

- Comments, names or docs that no longer fit the code: finding of kind `deviation`.
- Almost identical identifiers or functions that do the same: `lean`.
- Code that nothing calls any more after the change: `lean`.
- Assumptions in the changed code that no longer hold elsewhere (callers, formats, limits): `risk` with both locations.
- Give the `cause` for every finding: `context` or `verdict`.
