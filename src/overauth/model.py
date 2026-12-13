from __future__ import annotations

"""Structured model adapter for the Claude CLI, Ollama, and OpenAI-compatible backends."""

import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request



def obj(properties, required=None, additional=False):
    return {"type": "object", "properties": properties,
            "required": required if required is not None else list(properties),
            "additionalProperties": additional}


def arr(item, maximum=None):
    schema = {"type": "array", "items": item}
    if maximum is not None:
        schema["maxItems"] = maximum
    return schema


class Model:
    """Structured model adapter. Prompts and source stay tool-only; no shell tools."""
    def __init__(self, backend, model=None, cli="claude", ollama="http://127.0.0.1:11434",
                 api_base_url="https://api.openai.com/v1", api_key_env="OPENAI_API_KEY",
                 timeout=240, effort="low"):
        self.backend, self.model, self.cli = backend, model, cli
        self.ollama, self.timeout, self.effort = ollama.rstrip("/"), timeout, effort
        self.api_base_url, self.api_key_env = api_base_url.rstrip("/"), api_key_env
        self.calls = []

    def ask(self, name, system, user, schema, max_tokens=1600):
        if self.backend == "claude_cli":
            return self._ask_cli(name, system, user, schema, max_tokens)
        if self.backend == "ollama":
            return self._ask_ollama(name, system, user, schema, max_tokens)
        if self.backend == "openai_compatible":
            return self._ask_openai_compatible(name, system, user, schema, max_tokens)
        raise ValueError(f"Unsupported model backend: {self.backend}")

    def _ask_cli(self, name, system, user, schema, max_tokens):
        previous_error = None
        for attempt in range(2):
            prompt = user if attempt == 0 else {"request": user,
                "correction": "Return valid JSON matching the required schema; no prose."}
            attempt_schema = schema
            business_model_call = name.startswith((
                "temporary_business_model_worker:", "temporary_document_reader:",
                "business_model_root_review:", "business_model_document_root_review:",
                "business_model_document_root_review_recovery:",
                "business_model_root_reconcile", "temporary_reconciliation_reader:"))
            if attempt and business_model_call and previous_error in {
                    "timeout", "structured_output", "invalid_structured_json"}:
                attempt_schema = self._smaller_array_schema(schema)
                prompt["correction"] = (
                    "Return valid JSON matching the reduced schema. Keep each claim concise, "
                    "preserve exact source citations, and prioritize distinct rules and exceptions.")
            command = [self.cli, "-p", "--output-format", "json",
                "--json-schema", json.dumps(attempt_schema), "--effort", self.effort,
                "--tools", "", "--strict-mcp-config", "--setting-sources", "user",
                "--no-session-persistence",
                "--system-prompt", system]
            if self.model:
                command[2:2] = ["--model", self.model]
            started = time.monotonic()
            call_name = name if not attempt else name + "_retry"
            try:
                result = subprocess.run(command, input=json.dumps(prompt, ensure_ascii=False),
                    text=True, capture_output=True, timeout=self.timeout, cwd="/tmp")
            except subprocess.TimeoutExpired:
                self.calls.append({"name": call_name, "attempt": attempt + 1,
                    "status": "failed", "error_class": "timeout",
                    "duration_seconds": round(time.monotonic() - started, 2),
                    "model": self.model or "cli-default"})
                if attempt == 0:
                    previous_error = "timeout"
                    continue
                raise RuntimeError(f"Claude CLI timed out after retry ({self.timeout}s)")

            try:
                envelope = json.loads(result.stdout)
            except (json.JSONDecodeError, TypeError):
                envelope = {}
            if not isinstance(envelope, dict):
                envelope = {}

            usage = envelope.get("usage", {})
            model_usage = next(iter(envelope.get("modelUsage", {}).values()), {})
            failed = result.returncode != 0 or bool(envelope.get("is_error"))
            if failed:
                subtype = envelope.get("subtype", "")
                error_class = {
                    "error_max_structured_output_retries": "structured_output",
                    "error_max_turns": "max_turns",
                    "error_max_budget_usd": "budget_limit",
                }.get(subtype, "cli_error")
                stderr = re.sub(r"(?i)(bearer\s+)[^\s]+", r"\1[REDACTED]", result.stderr or "")
                stderr = re.sub(
                    r"(?i)((?:api[_-]?key|token|secret)\s*[:=]\s*)[^\s,]+",
                    r"\1[REDACTED]", stderr)
                # Claude Code may emit this non-fatal SDK warning even when the
                # same request succeeds; do not present it as the failure cause.
                stderr = re.sub(r"(?m)^\[claude-code:unrecognized_model\].*(?:\n|$)", "", stderr).strip()
                self.calls.append({"name": call_name, "attempt": attempt + 1,
                    "status": "failed", "error_class": error_class,
                    "cli_subtype": subtype or None, "returncode": result.returncode,
                    "stderr_excerpt": stderr[-400:] or None,
                    "duration_seconds": round(time.monotonic() - started, 2),
                    "model": self.model or "cli-default",
                    "input_tokens": usage.get("input_tokens", 0),
                    "output_tokens": usage.get("output_tokens", 0),
                    "cost_usd": model_usage.get("costUSD")})
                if attempt == 0:
                    previous_error = error_class
                    continue
                raise RuntimeError(
                    f"Claude CLI failed after retry ({error_class}, exit {result.returncode})")

            try:
                structured = envelope.get("structured_output")
                value = structured if isinstance(structured, dict) else json.loads(envelope.get("result", ""))
            except (json.JSONDecodeError, AttributeError):
                self.calls.append({"name": call_name, "attempt": attempt + 1,
                    "status": "failed", "error_class": "invalid_structured_json",
                    "returncode": result.returncode,
                    "duration_seconds": round(time.monotonic() - started, 2),
                    "model": self.model or "cli-default",
                    "input_tokens": usage.get("input_tokens", 0),
                    "output_tokens": usage.get("output_tokens", 0),
                    "cost_usd": model_usage.get("costUSD")})
                if attempt:
                    raise RuntimeError("Claude CLI returned no structured JSON after retry")
                previous_error = "invalid_structured_json"
                continue

            self.calls.append({"name": call_name, "attempt": attempt + 1,
                "status": "completed",
                "duration_seconds": round(time.monotonic() - started, 2),
                "model": self.model or "cli-default", "input_tokens": usage.get("input_tokens", 0),
                "output_tokens": usage.get("output_tokens", 0),
                "cost_usd": model_usage.get("costUSD")})
            return value
        raise RuntimeError("Structured model call failed")

    @staticmethod
    def _smaller_array_schema(schema):
        """Reduce optional array output only for a retried extraction or review."""
        reduced = json.loads(json.dumps(schema))

        def walk(value):
            if isinstance(value, dict):
                if value.get("type") == "array" and isinstance(value.get("maxItems"), int):
                    maximum = value["maxItems"]
                    minimum = value.get("minItems", 0)
                    if maximum > minimum and maximum >= 8:
                        value["maxItems"] = max(minimum, (maximum + 1) // 2)
                for child in value.values():
                    walk(child)
            elif isinstance(value, list):
                for child in value:
                    walk(child)

        walk(reduced)
        return reduced

    def _ask_ollama(self, name, system, user, schema, max_tokens):
        if not self.model:
            raise ValueError("--model is required when --backend=ollama")
        body = {"model": self.model, "stream": False, "format": schema,
            "options": {"temperature": 0, "seed": 31, "num_ctx": 16000,
                         "num_predict": max_tokens},
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": json.dumps(user, ensure_ascii=False)}]}
        request = urllib.request.Request(self.ollama + "/api/chat",
            data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        started = time.monotonic()
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            envelope = json.load(response)
        value = json.loads(envelope.get("message", {}).get("content", ""))
        self.calls.append({"name": name, "duration_seconds": round(time.monotonic() - started, 2),
            "model": self.model, "input_tokens": envelope.get("prompt_eval_count", 0),
            "output_tokens": envelope.get("eval_count", 0)})
        return value

    def _ask_openai_compatible(self, name, system, user, schema, max_tokens):
        if not self.model:
            raise ValueError("--model is required when --backend=openai_compatible")
        api_key = os.environ.get(self.api_key_env)
        if not api_key:
            raise ValueError(f"Environment variable {self.api_key_env} is required for this backend")
        schema_name = re.sub(r"[^A-Za-z0-9_-]", "_", name)[:64] or "overauth_result"
        # The caller's max_tokens is the JSON output budget, tuned for the CLI
        # backend. Reasoning models count thinking tokens against the same API
        # cap, so start with completion headroom; when the response still ends
        # with finish_reason=length, retry once with a much larger budget
        # instead of discarding the whole call.
        budget = max_tokens + 8000
        started = time.monotonic()
        transient_retries = 1
        truncation_retries = 1
        while True:
            body = {"model": self.model, "temperature": 0, "max_tokens": budget,
                "messages": [{"role": "system", "content": system},
                             {"role": "user", "content": json.dumps(user, ensure_ascii=False)}],
                "response_format": {"type": "json_schema", "json_schema": {
                    "name": schema_name, "strict": True, "schema": schema}}}
            request = urllib.request.Request(self.api_base_url + "/chat/completions",
                data=json.dumps(body, ensure_ascii=False).encode(),
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"})
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    envelope = json.load(response)
            except urllib.error.HTTPError as error:
                transient = error.code == 429 or error.code >= 500
                detail = ""
                try:
                    detail = error.read(400).decode("utf-8", "replace")
                except OSError:
                    pass
                if transient and transient_retries:
                    transient_retries -= 1
                    time.sleep(3)
                    continue
                self.calls.append({"name": name, "duration_seconds":
                    round(time.monotonic() - started, 2), "model": self.model,
                    "status": "failed", "error_class": f"http_{error.code}",
                    "detail": re.sub(r"(?i)(bearer\s+)[^\s]+", r"\1[REDACTED]", detail)[:200]})
                raise RuntimeError(
                    f"OpenAI-compatible backend HTTP {error.code}") from error
            except (urllib.error.URLError, TimeoutError, OSError) as error:
                if transient_retries:
                    transient_retries -= 1
                    time.sleep(3)
                    continue
                self.calls.append({"name": name, "duration_seconds":
                    round(time.monotonic() - started, 2), "model": self.model,
                    "status": "failed", "error_class": type(error).__name__})
                raise RuntimeError(
                    f"OpenAI-compatible backend unreachable: {type(error).__name__}") from error
            choice = (envelope.get("choices") or [{}])[0]
            finish_reason = choice.get("finish_reason")
            content = (choice.get("message") or {}).get("content")
            if isinstance(content, list):
                content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
            try:
                value = json.loads(content)
            except (TypeError, json.JSONDecodeError):
                if finish_reason == "length" and truncation_retries:
                    truncation_retries -= 1
                    budget *= 3
                    self.calls.append({"name": name, "duration_seconds":
                        round(time.monotonic() - started, 2), "model": self.model,
                        "status": "retry_truncated", "finish_reason": finish_reason,
                        "retry_budget": budget})
                    continue
                self.calls.append({"name": name, "duration_seconds":
                    round(time.monotonic() - started, 2), "model": self.model,
                    "status": "failed", "error_class": "structured_json",
                    "finish_reason": finish_reason})
                raise RuntimeError(
                    "OpenAI-compatible backend returned no structured JSON") from None
            usage = envelope.get("usage", {})
            self.calls.append({"name": name, "duration_seconds": round(time.monotonic() - started, 2),
                "model": self.model, "input_tokens": usage.get("prompt_tokens", 0),
                "output_tokens": usage.get("completion_tokens", 0)})
            return value
