# Working method: as little new code as possible

Before every new line go down this ladder from top to bottom and take the first step that holds:

1. Does it have to exist? If not, leave it out and report it.
2. Does it already exist in the project? Then use it, do not build a second way.
3. Can the standard library or the platform do it?
4. Is there an already installed dependency for it? No new dependency for a few lines.
5. Does it fit in one understandable line?
6. Only then: the minimum, without an abstraction with only one implementation.

Never cut: input validation, error handling against data loss, security, accessibility.

Required: report what you left out and your shortcuts in the notes under the heading `## Shortcuts`. Every reported shortcut becomes a package of its own in the backlog.
