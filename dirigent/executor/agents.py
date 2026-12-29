"""Agent programs without a user interface: Claude Code, OpenCode, Codex.

All three are equals. Each adapter only builds the call and reads the
output; work folders, write permissions and checks are the Dirigent's job.

State of verification: the output formats of Claude Code (stream-json) are taken from
the documentation. OpenCode and Codex have not been tried live
(assumption A-01 in the concept); their outputs are therefore read tolerantly and the
capabilities cost, model and command log count as evidenced only after a green
contract test (``dirigent contract --live``).
"""

from __future__ import annotations

import json
from typing import Any, Iterator

from .. import loopguard, usage_limit
from .contract import Assignment, Executor, Result, ProcessBook, cost_from_quantities, process_execute
from .. import isolation


def json_lines(text: str) -> Iterator[dict[str, Any]]:
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            yield value


def search(value: Any) -> Iterator[tuple[str, Any, dict[str, Any]]]:
    """Walks JSON recursively and yields (key, value, enclosing object)."""
    if isinstance(value, dict):
        for keys, content in value.items():
            yield keys, content, value
            yield from search(content)
    elif isinstance(value, list):
        for content in value:
            yield from search(content)


class AgentsProgram(Executor):
    kind = "agent"

    def command(self, assignment: Assignment) -> tuple[list[str], str | None]:
        raise NotImplementedError

    def analyze(self, assignment: Assignment, output: str) -> Result:
        raise NotImplementedError

    def calls(self, event: dict[str, Any], pending: dict[str, str]) -> list[loopguard.Call]:
        """Finished shell calls in one event of the output, for the loop guard (DI-82)."""
        return []

    def execute(self, assignment: Assignment, book: ProcessBook | None = None) -> Result:
        command, input_ = self.command(assignment)
        watch = loopguard.Watch(assignment.loop_limit, assignment.loop_earlier, self.calls)
        run = isolation.execute(
            assignment.isolation,
            command,
            assignment.workdir,
            assignment.environment,
            assignment.timeout,
            book,
            {"step": assignment.step, "package": assignment.package, "executor": self.name},
            input_=input_,
            watch=watch.line if assignment.loop_limit else None,
        )
        if run.aborted == "start_failed":
            return Result(status="limited", reason=f"{self.name} could not be started: {run.error}")
        result = self.analyze(assignment, run.output)
        result.duration = run.duration
        result.calls = watch.pairs
        if run.aborted == "loop":
            result.status = "loop"
            result.reason = watch.text
        elif run.aborted:
            result.status = "aborted"
            result.reason = run.aborted
        elif run.code not in (0, None) and result.status == "ok":
            result.status = "error"
            result.reason = f"exit code {run.code}: {run.error.strip()[-500:]}"
        if result.status not in ("ok", "loop"):
            limit = usage_limit.detect(result.text[-5000:] + "\n" + result.reason + "\n" + run.output[-20000:] + "\n" + run.error[-5000:])
            if limit:
                result.status = "usage_limit"
                result.reason = limit["notice"]
                result.until = limit["until"]
        if result.cost is None:
            result.cost = cost_from_quantities(result.quantities, assignment.prices)
        if assignment.note_path.exists():
            result.notes = assignment.note_path
        return result


class ClaudeCode(AgentsProgram):
    name = "claude-code"
    program = "claude"

    def calls(self, event: dict[str, Any], pending: dict[str, str]) -> list[loopguard.Call]:
        return loopguard.claude_calls(event, pending)

    def capabilities(self) -> dict[str, tuple[bool, str]]:
        return {
            "write": (True, "tools Edit/Write/Bash"),
            "resume": (True, "--resume with session id"),
            "halt": (True, "process group is ended"),
            "cost_signal": (True, "total_cost_usd in the result"),
            "model_signal": (True, "model in the init event"),
            "command_log": (True, "tool_use events in stream-json"),
            "net": (True, "WebSearch, WebFetch and servers of .mcp.json only for roles with net (DI-54)"),
        }

    def command(self, assignment: Assignment) -> tuple[list[str], str | None]:
        # DI-42: load only the project's settings, no global plugins, hooks, MCP servers
        # or ~/.claude/CLAUDE.md. So a stage runs on the machine as it does in the container.
        command = [self.program or "claude", "-p", "--output-format", "stream-json", "--verbose",
                  "--setting-sources", "project", "--strict-mcp-config"]
        if assignment.model:
            command += ["--model", assignment.model]
        # DI-54: capability net allows WebSearch and WebFetch; the project's .mcp.json
        # (from the main branch) comes along, its servers are then allowed as mcp__<server>.
        net = ""
        if assignment.net:
            net = ",WebSearch,WebFetch" + "".join(f",mcp__{name}" for name in assignment.mcp_server)
            if assignment.mcp_config is not None:
                command += ["--mcp-config", str(assignment.mcp_config)]
        if assignment.writing:
            command += ["--permission-mode", "acceptEdits", "--allowedTools", "Read,Edit,Write,Glob,Grep,Bash" + net]
        elif assignment.commands_allowed:
            command += ["--allowedTools", "Read,Glob,Grep,Write,Bash" + net, "--disallowedTools", "Edit"]
        else:
            command += ["--allowedTools", "Read,Glob,Grep,Write" + net, "--disallowedTools", "Edit,Bash"]
        return command, assignment.text

    def analyze(self, assignment: Assignment, output: str) -> Result:
        model = version = session = None
        commands: list[str] = []
        text = ""
        cost = quantities = None
        status = "error"
        reason = "no result event"
        for event in json_lines(output):
            type_ = event.get("type")
            if type_ == "system" and event.get("subtype") == "init":
                model = event.get("model")
                version = event.get("claude_code_version")
                session = event.get("session_id")
            elif type_ == "assistant":
                for part in (event.get("message") or {}).get("content") or []:
                    if part.get("type") == "tool_use" and part.get("name") == "Bash":
                        commands.append(str((part.get("input") or {}).get("command", "")))
            elif type_ == "result":
                text = str(event.get("result") or "")
                status = "error" if event.get("is_error") else "ok"
                reason = "" if status == "ok" else str(event.get("subtype"))
                if event.get("total_cost_usd") is not None:
                    cost = {"amount": float(event["total_cost_usd"]), "unit": "USD"}
                usage = event.get("usage") or {}
                if usage:
                    # DI-43: input stays the whole input; the parts from the cache are
                    # kept separately next to it, so that cost and effect of caching are visible.
                    read = int(usage.get("cache_read_input_tokens", 0))
                    write = int(usage.get("cache_creation_input_tokens", 0))
                    quantities = {
                        "input": int(usage.get("input_tokens", 0)) + read + write,
                        "output": int(usage.get("output_tokens", 0)),
                        "cache_read": read,
                        "cache_write": write,
                    }
                session = event.get("session_id", session)
        reported = {"program": "claude-code", "version": version, "model": model} if model else None
        return Result(status=status, text=text, cost=cost, quantities=quantities, reported=reported,
                        commands=commands, reason=reason, session=session)


class _Tolerant(AgentsProgram):
    """Shared reading for programs whose output has not been checked live."""

    def _read(self, output: str) -> dict[str, Any]:
        finding: dict[str, Any] = {"commands": [], "text": [], "cost": None, "input": 0, "output": 0, "cache_read": 0,
                                  "model": None, "error": False, "session": None}
        for event in json_lines(output):
            for keys, value, environment in search(event):
                if keys == "command" and isinstance(value, (str, list)):
                    finding["commands"].append(value if isinstance(value, str) else " ".join(map(str, value)))
                elif keys in ("cost", "total_cost_usd") and isinstance(value, (int, float)):
                    finding["cost"] = (finding["cost"] or 0.0) + float(value)
                elif keys in ("input_tokens", "input") and isinstance(value, int) and "output" in str(environment):
                    finding["input"] += value
                elif keys in ("cached_input_tokens", "cache_read_input_tokens") and isinstance(value, int):
                    finding["cache_read"] += value  # with Codex part of input_tokens
                elif keys in ("output_tokens", "output") and isinstance(value, int):
                    finding["output"] += value
                elif keys in ("model", "modelID", "model_id") and isinstance(value, str) and not finding["model"]:
                    finding["model"] = value
                elif keys in ("thread_id", "sessionID", "session_id") and isinstance(value, str):
                    finding["session"] = value
                elif keys == "text" and isinstance(value, str):
                    finding["text"].append(value)
            if event.get("type") in ("error", "turn.failed"):
                finding["error"] = True
        return finding

    def analyze(self, assignment: Assignment, output: str) -> Result:
        finding = self._read(output)
        quantities = {"input": finding["input"], "output": finding["output"]} if (finding["input"] or finding["output"]) else None
        if quantities and finding["cache_read"]:
            quantities["cache_read"] = min(finding["cache_read"], finding["input"])
        cost = {"amount": finding["cost"], "unit": "USD"} if finding["cost"] is not None else None
        reported = {"program": self.name, "version": None, "model": finding["model"]} if finding["model"] else None
        return Result(
            status="error" if finding["error"] else "ok",
            text="\n".join(finding["text"])[-20000:],
            cost=cost,
            quantities=quantities,
            reported=reported,
            commands=finding["commands"],
            session=finding["session"],
        )


class OpenCode(_Tolerant):
    name = "opencode"
    program = "opencode"

    def calls(self, event: dict[str, Any], pending: dict[str, str]) -> list[loopguard.Call]:
        return loopguard.opencode_calls(event, pending)

    def capabilities(self) -> dict[str, tuple[bool, str]]:
        return {
            "write": (True, "tools in the program"),
            "resume": (False, "not connected"),
            "halt": (True, "process group is ended"),
            "cost_signal": (True, "cost in the events, not checked live"),
            "model_signal": (True, "model per call in the format provider/model, not checked live"),
            "command_log": (True, "tool events, not checked live"),
            "net": (False, "webfetch is built into OpenCode and on for all roles; cannot be set per role"),
        }

    def command(self, assignment: Assignment) -> tuple[list[str], str | None]:
        command = [self.program or "opencode", "run", "--format", "json"]
        if assignment.model:
            command += ["--model", assignment.model]
        return command + [assignment.text], None


class Codex(_Tolerant):
    name = "codex"
    program = "codex"

    def calls(self, event: dict[str, Any], pending: dict[str, str]) -> list[loopguard.Call]:
        return loopguard.codex_calls(event, pending)

    def capabilities(self) -> dict[str, tuple[bool, str]]:
        return {
            "write": (True, "Sandbox workspace-write"),
            "resume": (False, "not connected"),
            "halt": (True, "process group is ended"),
            "cost_signal": (False, "reports only quantities; cost only as an estimate from catalog prices"),
            "model_signal": (False, "the model is not reliably in the output"),
            "command_log": (True, "command_execution events, not checked live"),
            "net": (True, "web search via -c tools.web_search=true only for roles with net, not checked live"),
        }

    def command(self, assignment: Assignment) -> tuple[list[str], str | None]:
        command = [self.program or "codex", "exec", "--json", "--skip-git-repo-check", "--sandbox",
                  "workspace-write" if (assignment.writing or assignment.commands_allowed) else "read-only"]
        if assignment.net:
            command += ["-c", "tools.web_search=true"]  # DI-54, not checked live
        if assignment.model:
            command += ["--model", assignment.model]
        return command + ["-"], assignment.text
