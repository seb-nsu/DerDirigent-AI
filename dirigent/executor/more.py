"""More executors: model via API (read-only), script, tool and human."""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from typing import Any

from .. import usage_limit
from .contract import Assignment, Executor, Result, ProcessBook, cost_from_quantities, process_execute
from .. import isolation


class ModelApi(Executor):
    """A plain model via API. It cannot change files or start
    commands; the Dirigent provides the files in the assignment. Speaks the
    Anthropic Messages API or an OpenAI-compatible chat interface."""

    name = "model-api"
    kind = "model"

    def capabilities(self) -> dict[str, tuple[bool, str]]:
        return {
            "write": (False, "plain model without tools"),
            "resume": (False, "every call stands on its own"),
            "halt": (True, "timeout of the request"),
            "cost_signal": (True, "quantities from the answer, cost estimated from catalog prices"),
            "model_signal": (True, "model in the answer"),
            "command_log": (True, "runs no commands, the log is empty"),
        }

    def available(self) -> tuple[bool, str]:
        if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("OPENAI_API_KEY"):
            return True, ""
        return False, "no ANTHROPIC_API_KEY or OPENAI_API_KEY set"

    def version(self) -> str | None:
        return "http-1"

    def execute(self, assignment: Assignment, book: ProcessBook | None = None) -> Result:
        if assignment.writing:
            return Result(status="limited", reason="model via API cannot write")
        provider = (assignment.provider or "anthropic").lower()
        files = "\n\n".join(f"--- {path} ---\n{content}" for path, content in assignment.files.items())
        content = assignment.text + ("\n\n" + files if files else "")
        begin = time.monotonic()
        try:
            if provider == "anthropic":
                answer = self._anthropic(assignment, content)
            else:
                answer = self._openai(assignment, content)
        except urllib.error.HTTPError as error:
            text = f"HTTP {error.code} {error.reason}"
            wait_time = error.headers.get("retry-after") if error.headers else None
            if wait_time:
                text += f", retry-after: {wait_time}"
            if error.code == 429:
                limit = usage_limit.detect(text) or {"until": None, "notice": text}
                return Result(status="usage_limit", reason=limit["notice"], until=limit["until"], commands=[],
                                duration=time.monotonic() - begin)
            return Result(status="error", reason=f"request failed: {text}", commands=[], duration=time.monotonic() - begin)
        except (urllib.error.URLError, TimeoutError, OSError, ValueError, KeyError) as error:
            return Result(status="error", reason=f"request failed: {error}", commands=[], duration=time.monotonic() - begin)
        text, model, quantities = answer
        assignment.note_path.parent.mkdir(parents=True, exist_ok=True)
        assignment.note_path.write_text(text, encoding="utf-8")
        return Result(
            status="ok",
            text=text,
            notes=assignment.note_path,
            cost=cost_from_quantities(quantities, assignment.prices),
            quantities=quantities,
            reported={"program": "model-api", "version": "http-1", "model": model},
            commands=[],
            duration=time.monotonic() - begin,
        )

    def _request(self, url: str, head: dict[str, str], data: dict[str, Any], timeout: int) -> dict[str, Any]:
        request = urllib.request.Request(url, data=json.dumps(data).encode(), headers=head, method="POST")
        with urllib.request.urlopen(request, timeout=timeout) as answer:  # noqa: S310 - fixed https address
            return json.loads(answer.read().decode())

    def _anthropic(self, assignment: Assignment, content: str) -> tuple[str, str | None, dict[str, int]]:
        keys = assignment.environment.get("ANTHROPIC_API_KEY") or ""
        base = assignment.environment.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com")
        data = {"model": assignment.model, "max_tokens": 8000, "messages": [{"role": "user", "content": content}]}
        answer = self._request(
            f"{base}/v1/messages",
            {"x-api-key": keys, "anthropic-version": "2023-06-01", "content-type": "application/json"},
            data,
            assignment.timeout,
        )
        text = "".join(t.get("text", "") for t in answer.get("content", []) if t.get("type") == "text")
        usage = answer.get("usage", {})
        return text, answer.get("model"), {"input": int(usage.get("input_tokens", 0)), "output": int(usage.get("output_tokens", 0))}

    def _openai(self, assignment: Assignment, content: str) -> tuple[str, str | None, dict[str, int]]:
        keys = assignment.environment.get("OPENAI_API_KEY") or ""
        base = assignment.environment.get("OPENAI_BASE_URL", "https://api.openai.com/v1")
        data = {"model": assignment.model, "messages": [{"role": "user", "content": content}]}
        answer = self._request(
            f"{base}/chat/completions",
            {"authorization": f"Bearer {keys}", "content-type": "application/json"},
            data,
            assignment.timeout,
        )
        text = answer["choices"][0]["message"]["content"]
        usage = answer.get("usage", {})
        return text, answer.get("model"), {"input": int(usage.get("prompt_tokens", 0)), "output": int(usage.get("completion_tokens", 0))}


class Script(Executor):
    """Runs a fixed argument list from the stage, without a shell."""

    name = "script"
    kind = "script"

    def __init__(self, command: list[str] | None = None):
        self.command = command

    def capabilities(self) -> dict[str, tuple[bool, str]]:
        return {
            "write": (True, "the script itself"),
            "resume": (False, "not needed"),
            "halt": (True, "process group is ended"),
            "cost_signal": (True, "costs nothing"),
            "model_signal": (False, "no model"),
            "command_log": (True, "exactly the one command"),
        }

    def available(self) -> tuple[bool, str]:
        return True, ""

    def version(self) -> str | None:
        return "script-1"

    def execute(self, assignment: Assignment, book: ProcessBook | None = None) -> Result:
        if not self.command:
            return Result(status="limited", reason="stage names no command")
        run = isolation.execute(assignment.isolation, self.command, assignment.workdir, assignment.environment,
                                      assignment.timeout, book,
                                  {"step": assignment.step, "package": assignment.package, "executor": self.name})
        status = "ok" if run.code == 0 and not run.aborted else "error"
        return Result(status=status, text=(run.output + run.error)[-20000:],
                        cost={"amount": 0.0, "unit": "USD"}, commands=[" ".join(self.command)],
                        reason=run.aborted or ("" if status == "ok" else f"exit code {run.code}"),
                        duration=run.duration)


class Tool(Script):
    """Paid or external tool (image, sound, 3D). The Dirigent halts before
    the call and names the cost; the agent never gets the key."""

    name = "tool"
    kind = "tool"


class Human(Executor):
    """You as executor: the Dirigent halts and waits for your decision."""

    name = "human"
    kind = "human"

    def capabilities(self) -> dict[str, tuple[bool, str]]:
        return {
            "write": (True, "you yourself"),
            "resume": (True, "Hold"),
            "halt": (True, "you"),
            "cost_signal": (True, "costs nothing"),
            "model_signal": (False, "no model"),
            "command_log": (False, "not recorded"),
        }

    def available(self) -> tuple[bool, str]:
        return True, ""

    def version(self) -> str | None:
        return "human"

    def execute(self, assignment: Assignment, book: ProcessBook | None = None) -> Result:
        return Result(status="waits", reason="waits for you", cost={"amount": 0.0, "unit": "USD"})
