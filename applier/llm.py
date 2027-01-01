"""One function for every AI step: give it instructions, get back JSON that matches a schema."""
import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path


class AIError(Exception):
    pass


def untrusted(name, text):
    """Wrap text from the internet so it can't pass itself off as instructions."""
    return f"<{name}>\n{text.replace('</' + name, '< /' + name)}\n</{name}>"


class API:
    """Claude API. Reads ANTHROPIC_API_KEY or an `ant auth login` sign-in."""

    def __init__(self, model, effort):
        import anthropic
        self.client, self.model, self.effort = anthropic.Anthropic(), model, effort

    def ask(self, system, user, schema):
        reply = self.client.beta.messages.create(
            model=self.model, max_tokens=16000, system=system,
            messages=[{"role": "user", "content": user}],
            output_config={"effort": self.effort, "format": {"type": "json_schema", "schema": schema}},
            betas=["server-side-fallback-2026-07-01"], fallbacks="default")
        if reply.stop_reason != "end_turn":
            raise AIError(f"stopped early: {reply.stop_reason}")
        text = "".join(block.text for block in reply.content if block.type == "text")
        return json.loads(text), reply.usage.input_tokens, reply.usage.output_tokens


class ClaudeCommand:
    """The signed-in `claude` command, with every tool turned off. Handy when there's no API key."""

    def __init__(self, model, effort):
        self.model, self.effort = model, effort

    def ask(self, system, user, schema):
        command = ["claude", "-p", "--model", self.model, "--effort", self.effort, "--tools", "", "--strict-mcp-config",
                   "--setting-sources", "", "--no-session-persistence", "--output-format", "json",
                   "--system-prompt", system, "--json-schema", json.dumps(schema)]
        with tempfile.TemporaryDirectory() as empty:
            done = subprocess.run(command, input=user, capture_output=True, text=True, timeout=240, cwd=empty)
        try:
            reply = json.loads(done.stdout)
        except json.JSONDecodeError:
            raise AIError((done.stderr or done.stdout or "no reply")[:300])
        if reply.get("is_error") or reply.get("structured_output") is None:
            raise AIError(str(reply.get("result"))[:300])
        usage = reply["usage"]
        tokens = usage["input_tokens"] + usage.get("cache_creation_input_tokens", 0) + usage.get("cache_read_input_tokens", 0)
        return reply["structured_output"], tokens, usage["output_tokens"]


def pick_backend(settings):
    choice = settings["backend"]
    if choice == "auto":
        config = Path(os.environ.get("ANTHROPIC_CONFIG_DIR", Path.home() / ".config/anthropic"))
        signed_in = any(os.environ.get(v) for v in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE")) \
            or (config / "credentials").exists()
        choice = "api" if signed_in or not shutil.which("claude") else "claude"
    return {"api": API, "claude": ClaudeCommand}[choice](settings["model"], settings["effort"])


class AI:
    def __init__(self, backend, store=None):
        self.backend, self.store = backend, store

    def ask(self, step, system, user, schema):
        started, tokens, ok = time.time(), (0, 0), False
        try:
            answer, *tokens = self.backend.ask(system, user, schema)
            ok = True
            return answer
        except (AIError, subprocess.TimeoutExpired, json.JSONDecodeError) as error:
            raise AIError(f"{step}: {error}") from error
        finally:
            if self.store:
                self.store.log_ai(step, getattr(self.backend, "model", "test"), *tokens, round(time.time() - started, 1), ok)
