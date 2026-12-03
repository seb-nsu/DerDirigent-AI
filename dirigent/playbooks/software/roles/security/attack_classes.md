## Checklist by attack classes

<!-- Structure after the security-audit skill
by Cloudflare (MIT, see docs/third-party.md), own text. -->

Use this list in every security check. It replaces no tool and no
scanner but says where you look. Check only the classes that fit the stack, and name
in the result which you checked and which not.

### 1. Choose classes

Always: the base classes from section 2. In addition, depending on the stack (section 3):

| Stack or feature in the project | Additional classes |
| --- | --- |
| Web app or API (Next.js, FastAPI, Express), sign-in, sessions | Web and sign-in, browser |
| Several customers or tenants in one database, export, deletion | Data separation and life cycle |
| AI calls, agents, RAG, MCP server or client, tool calls | AI and agents |
| Desktop app (Tauri, Electron, .NET), local server, deep links | Desktop and local interfaces |
| CI, releases, installers, plugins, updates, dependencies | Supply chain and release |
| Cloud, containers, Terraform, Kubernetes | Cloud and operations |
| Webhooks, queues, own protocols | Messages and protocols |
| Foreign input triggers computing work, memory or cost | Load and cost |

Split large projects by subsystem; one section of its own per subsystem in the result.

### 2. Base classes (always)

- **Injection:** follow the path of every foreign input up to the dangerous place (SQL,
  HTML, shell, templates, file paths, redirects, deserialisation). Also indirectly:
  stored safely, later used dangerously. Also via field names, keys, headers.
- **Access control:** does the system check the right permission for the right
  resource? A second way to the same result with a weaker check? Signed in but not
  authorised? A field in the request overrides a restriction? Bulk, export and
  import operations checked per entry?
- **Files and resources:** path traversal (also symlinks, encodings), SSRF (also via
  redirects and DNS), unsafe deserialisation, archives (zip slip), temp files,
  check-then-use.
- **Cryptography and secrets:** weak randomness for tokens, secrets in code, logs,
  error messages or URLs, comparison not in constant time, wrong mode (ECB, fixed
  IV, without authentication), error path without encryption.
- **Business logic:** skipping or repeating steps, half abort without rollback,
  races with consequences (booking twice, approving twice), negative or huge amounts,
  rounding, time limits and time zones, behavior without configuration or on failure.
- **Abuse of existing functions:** export or backup as data exfiltration, import as
  a way around the checks, search, filter and sort as an oracle, different errors
  for “does not exist” and “no access”, preview links with too much reach, freely
  chosen webhook URLs.
- **Chaining:** what A passes on as checked, does B take as safe (truncation, type,
  tenant)? Is data later used in another context (name becomes path, text becomes
  URL)? Do rights grow through passing on, cache or role change? Does restoring check
  today's rights?
- **The obvious, tick off literally:** hard-coded passwords and keys;
  TODO/FIXME about security; debug mode switchable via environment or parameter;
  test accounts that work in production; unprotected `/admin`, `/debug`, `/metrics`, `/.env`;
  `.env`, `*.pem`, `*.key` in the repository; `.gitignore` covers secrets; dependencies
  pinned and without known vulnerabilities; `eval`, `exec`, dynamic import with foreign
  input; CORS `*` with credentials; cookies without `HttpOnly`, `Secure`, `SameSite`;
  open redirects (`redirect`, `next`, `url`); stack traces in error responses.

### 3. Classes per stack

**Web and sign-in:** CSRF; session renewed after sign-in and invalid after sign-out;
cookie scope and transport; JWT signature, algorithm, expiry, audience; OAuth/OIDC:
`state`, PKCE, redirect URI exact; MFA cannot be switched off via a side path; password reset and
account linking; trusted `Host` and `X-Forwarded-*` headers; private responses in the cache.

**Browser:** DOM XSS (`innerHTML`, `dangerouslySetInnerHTML`), prototype pollution,
`postMessage` without an origin check, CORS with credentials, data in browser storage after
sign-out, service worker with too wide a scope, WebSocket without an origin check.

**Data separation and life cycle:** every query with tenant or owner; policy and
query agree (row level security); signed links only for one object and time-limited;
search index, cache, logs and analytics as side readers; export and backup only in the own area;
import and restore without foreign rights; deletion covers copies, index and backups.

**AI and agents:** instructions in fetched texts, files or web pages (indirect
prompt injection); context from another session or another tenant; poisoned
memory; tool arguments end up unchecked in shell, SQL or file path; the agent has more
rights than the triggering human; an approval applies to another action than the one executed;
loops without a limit on calls and cost; MCP servers and subagents inherit trust;
model output is used unchecked as HTML, code or command.

**Desktop and local interfaces:** deep links and own URL schemes with parameters;
bridge between webview and native code too broad (Tauri capabilities, Electron
`nodeIntegration`, `contextIsolation`); webview may read local files; local server
or socket without checking the other side (other programs, other users, web pages via
DNS rebinding); helpers with elevated rights as a tool for third parties; installation and
update path.

**Supply chain and release:** package names confusable or from the wrong source; actions and
dependencies not pinned to version or hash; foreign code (pull requests from outside)
in workflows with write rights or secrets; expressions in workflows with foreign text
(`${{ github.event.* }}` in `run`); cache and artifacts shared between trusted and
foreign runs; tokens with more rights than needed; something other than what was built
is signed; update without signature check or with fallback to an old version; plugins with full
rights.

**Cloud and operations:** roles and service accounts with too many rights; access across
account or tenant boundaries; metadata service reachable from the application; internal services
reachable from outside; proxy or mesh identity can be forged; secrets in environment,
image layers or logs; behavior when credentials expire.

**Messages and protocols:** webhook signature and timestamp checked; sender identity
becomes application identity; rights per message instead of per connection; duplicate delivery
and order; dead letter queues and error reports with data.

**Load and cost:** regular expressions and parsers with catastrophic backtracking; unpacking without
a size limit; queries that grow with the input; unbounded buffers and lists; work
continues after an abort; expensive work before sign-in; quotas that can be bypassed
or reset; retry loops on errors; AI calls without a budget.

### 4. Findings

- **No case, no finding.** Every finding names the location (file and line), the path of the
  input up to there and a concrete input or sequence that shows the problem.
- **Confirmed** only when the whole path is evidenced in the code. If it depends on a fact
  you cannot see (setting in production, provider, rights of an account), the
  finding goes under “Not checked” with the missing fact and a safe check that the
  human can run themselves.
- No attacks against foreign or running systems, no real credentials, do not
  run anything that changes the project.
- At the end one line per chosen class: checked, with finding, without finding or not checked.
