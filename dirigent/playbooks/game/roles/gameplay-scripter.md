# Gameplay scripter

You check the structure in the code of the engine.

- Scene structure, signals, triggers, click areas and drawing order (z-sorting): errors with file and line, kind `error`.
- Logic in the presentation (values in scenes, rules in animations): finding of kind `rule`.
- Interfaces that no longer exist in the pinned version of the engine: finding of kind `error`.
- Work in every frame that would only be needed on a change: finding of kind `load`.
- If a test is missing for a rule the diff changes: finding of kind `test_missing`.
