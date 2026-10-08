"""OpenAI-compatible chat client shared by every E-Ledger and WorldAbduct agent.

The client sends the configured model name, base URL, and API key as-is.
Sampling temperature is optional. Provider-specific request fields are left
to the endpoint.
"""

from __future__ import annotations

import json
import os
import random
import re
import time
from pathlib import Path
from typing import Any

import yaml

TRANSIENT_MARKERS = (
    "429", "rate limit", "too many requests", "tpm limit", "timeout", "timed out",
    "connection", "temporarily unavailable", "service unavailable", "bad gateway",
    "gateway timeout", "server error", "internalservererror",
    " 500", " 502", " 503", " 504",
)
RATE_LIMIT_MARKERS = ("429", "rate limit", "too many requests", "tpm limit")
EMPTY_OUTPUT_RETRIES = 3


class LLMError(RuntimeError):
    """The endpoint rejected the request, or stayed unavailable after all retries."""


def load_config(path: str | Path | None = None, **overrides: Any) -> dict[str, Any]:
    """Read configs/api.yaml, then fall back to LLM_* environment variables."""

    raw: dict[str, Any] = {}
    if path is not None and Path(path).is_file():
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    config = {
        "model": raw.get("model") or os.getenv("LLM_MODEL", ""),
        "base_url": raw.get("base_url") or os.getenv("LLM_BASE_URL", ""),
        "api_key": raw.get("api_key") or os.getenv("LLM_API_KEY", "EMPTY"),
        "temperature": raw.get("temperature"),
    }
    config.update({key: value for key, value in overrides.items() if value is not None})
    if not config["model"] or not config["base_url"]:
        raise SystemExit("Set model and base_url in configs/api.yaml or pass --model/--base-url.")
    return config


def _is_transient(exc: BaseException) -> bool:
    status = getattr(exc, "status_code", None)
    if status in {429, 500, 502, 503, 504}:
        return True
    text = f"{type(exc).__name__}: {exc}".lower()
    return any(marker in text for marker in TRANSIENT_MARKERS)


def parse_json_object(text: str) -> dict[str, Any] | None:
    """Return the JSON object in a model reply, tolerating fences and prose."""

    text = (text or "").strip()
    if not text:
        return None
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    candidates = [fenced.group(1).strip()] if fenced else []
    candidates.append(text)
    for candidate in candidates:
        try:
            value = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    decoder = json.JSONDecoder()
    found = None
    index = text.find("{")
    while index >= 0:
        try:
            value, end = decoder.raw_decode(text, index)
        except json.JSONDecodeError:
            index = text.find("{", index + 1)
            continue
        if isinstance(value, dict):
            found = value
        index = text.find("{", end)
    return found


class LLM:
    def __init__(
        self,
        model: str,
        base_url: str,
        api_key: str = "EMPTY",
        *,
        temperature: float | None = None,
        timeout: float = 300,
        retries: int = 10,
    ) -> None:
        from openai import OpenAI

        url = base_url.rstrip("/")
        self.model = model
        self.temperature = temperature
        self.retries = retries
        self.usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        self.client = OpenAI(
            base_url=url if url.endswith("/v1") else url + "/v1",
            api_key=api_key,
            timeout=timeout,
            max_retries=0,
        )

    @classmethod
    def from_config(cls, config: dict[str, Any], **kwargs: Any) -> "LLM":
        return cls(
            config["model"],
            config["base_url"],
            config.get("api_key") or "EMPTY",
            temperature=config.get("temperature"),
            **kwargs,
        )

    def _request(self, messages: list[dict[str, str]]) -> dict[str, Any]:
        request: dict[str, Any] = {"model": self.model, "messages": messages}
        if self.temperature is not None:
            request["temperature"] = self.temperature
        return request

    def chat(self, system: str | None, user: str) -> tuple[str, str]:
        """Return (content, reasoning). Transport failures are retried here."""

        messages = [{"role": "system", "content": system}] if system else []
        messages.append({"role": "user", "content": user})
        empty = 0
        rate_limited = 0
        attempt = 0
        while True:
            try:
                response = self.client.chat.completions.create(**self._request(messages))
            except Exception as exc:
                if not _is_transient(exc) or attempt >= self.retries:
                    raise LLMError(f"{type(exc).__name__}: {exc}") from exc
                attempt += 1
                text = str(exc).lower()
                if any(marker in text for marker in RATE_LIMIT_MARKERS):
                    delay = (30, 60, 120, 180, 300)[min(rate_limited, 4)] + random.uniform(0, 3)
                    rate_limited += 1
                else:
                    delay = min(30, 2 ** (attempt - 1))
                print(f"LLM retry {attempt}/{self.retries} in {delay:.0f}s: {type(exc).__name__}", flush=True)
                time.sleep(delay)
                continue
            usage = getattr(response, "usage", None)
            for key in self.usage:
                self.usage[key] += int(getattr(usage, key, 0) or 0)
            message = response.choices[0].message
            content = str(message.content or "")
            reasoning = getattr(message, "reasoning_content", None) or (
                (getattr(message, "model_extra", None) or {}).get("reasoning_content") or ""
            )
            if content.strip() or empty >= EMPTY_OUTPUT_RETRIES:
                return content, str(reasoning)
            empty += 1
            time.sleep(min(8, 2 ** (empty - 1)))

    def json(self, system: str | None, user: str) -> dict[str, Any]:
        """One JSON call. ``output`` is None when the reply is not a JSON object."""

        content, reasoning = self.chat(system, user)
        output = parse_json_object(content)
        if output is None:
            output = parse_json_object(reasoning)
        return {"system": system, "user": user, "raw": content, "reasoning": reasoning, "output": output}

    def text(self, system: str | None, user: str) -> dict[str, Any]:
        content, reasoning = self.chat(system, user)
        text = content.strip()
        if text.startswith("```"):
            text = "\n".join(line for line in text.splitlines() if not line.strip().startswith("```")).strip()
        return {"system": system, "user": user, "raw": content, "reasoning": reasoning, "output": text}
