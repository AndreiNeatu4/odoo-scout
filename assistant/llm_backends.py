"""LLM back ends. All of them use the native tool calling of the provider.

ollama, openai, gemini -> OpenAICompatibleBackend (only the base url / key differ)
anthropic              -> AnthropicBackend
scripted               -> ScriptedBackend, fake model used in the tests

Each backend keeps the chat history in its own format, the agent only uses
new_state / add_user / complete / add_tool_results.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Any, Callable

from .config import LLMSettings


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class Turn:
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)


class LLMBackend:
    provider = "base"

    def __init__(self, settings: LLMSettings):
        self.settings = settings
        self.model = settings.resolved_model()

    def new_state(self, system_prompt: str) -> dict:
        raise NotImplementedError

    def add_user(self, state: dict, text: str) -> None:
        raise NotImplementedError

    def complete(self, state: dict, tools: list[dict]) -> Turn:
        """Ask the model for the next turn and add it to the history."""
        raise NotImplementedError

    def add_tool_results(self, state: dict, results: list[tuple[ToolCall, str]]) -> None:
        raise NotImplementedError


# --- OpenAI compatible (also Ollama, Gemini)
class OpenAICompatibleBackend(LLMBackend):
    KEY_ENV = {"openai": "OPENAI_API_KEY", "gemini": "GEMINI_API_KEY", "ollama": None}

    def __init__(self, settings: LLMSettings, api_key: str | None = None):
        super().__init__(settings)
        from openai import OpenAI

        self.provider = settings.provider
        env = self.KEY_ENV.get(self.provider)
        key = api_key or (os.getenv(env) if env else None) or "ollama"  # ollama doesn't check it
        self.client = OpenAI(api_key=key, base_url=settings.resolved_base_url(), timeout=120)

    def new_state(self, system_prompt):
        return {"messages": [{"role": "system", "content": system_prompt}]}

    def add_user(self, state, text):
        state["messages"].append({"role": "user", "content": text})

    def complete(self, state, tools):
        resp = self.client.chat.completions.create(
            model=self.model, messages=state["messages"], temperature=self.settings.temperature,
            tools=[{"type": "function", "function": t} for t in tools], tool_choice="auto")
        msg = resp.choices[0].message
        if msg.content:  # qwen3 / deepseek-r1 put <think> blocks in the text
            msg.content = re.sub(r"<think>.*?</think>", "", msg.content, flags=re.S).strip()
        calls = []
        for tc in msg.tool_calls or []:
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {"__invalid_json__": tc.function.arguments}
            calls.append(ToolCall(tc.id, tc.function.name, args))
        entry: dict[str, Any] = {"role": "assistant", "content": msg.content or ""}
        if msg.tool_calls:
            entry["tool_calls"] = [{"id": tc.id, "type": "function",
                                    "function": {"name": tc.function.name,
                                                 "arguments": tc.function.arguments}}
                                   for tc in msg.tool_calls]
        state["messages"].append(entry)
        usage = {}
        if resp.usage:
            usage = {"input": resp.usage.prompt_tokens, "output": resp.usage.completion_tokens}
        return Turn(msg.content or "", calls, usage)

    def add_tool_results(self, state, results):
        for call, content in results:
            state["messages"].append({"role": "tool", "tool_call_id": call.id, "content": content})


# --- Anthropic
class AnthropicBackend(LLMBackend):
    provider = "anthropic"

    def __init__(self, settings: LLMSettings, api_key: str | None = None):
        super().__init__(settings)
        import anthropic

        self.client = anthropic.Anthropic(api_key=api_key or os.getenv("ANTHROPIC_API_KEY"))

    def new_state(self, system_prompt):
        return {"system": system_prompt, "messages": []}

    def add_user(self, state, text):
        state["messages"].append({"role": "user", "content": text})

    def complete(self, state, tools):
        resp = self.client.messages.create(
            model=self.model, max_tokens=1500, system=state["system"],
            temperature=self.settings.temperature, messages=state["messages"],
            tools=[{"name": t["name"], "description": t["description"],
                    "input_schema": t["parameters"]} for t in tools])
        blocks, text, calls = [], [], []
        for b in resp.content:
            if b.type == "text":
                text.append(b.text)
                blocks.append({"type": "text", "text": b.text})
            elif b.type == "tool_use":
                calls.append(ToolCall(b.id, b.name, dict(b.input)))
                blocks.append({"type": "tool_use", "id": b.id, "name": b.name, "input": b.input})
        state["messages"].append({"role": "assistant", "content": blocks})
        return Turn("\n".join(text), calls,
                    {"input": resp.usage.input_tokens, "output": resp.usage.output_tokens})

    def add_tool_results(self, state, results):
        state["messages"].append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": c.id, "content": content} for c, content in results]})


# --- fake model for tests
class ScriptedBackend(LLMBackend):
    """Returns turns from a list (or a function), no network."""
    provider = "scripted"

    def __init__(self, plan: list[Turn] | Callable[[dict], Turn], settings: LLMSettings | None = None):
        super().__init__(settings or LLMSettings(provider="scripted", model="scripted"))
        self.model = "scripted"
        self.plan = plan

    def new_state(self, system_prompt):
        return {"messages": [{"role": "system", "content": system_prompt}]}

    def add_user(self, state, text):
        state["messages"].append({"role": "user", "content": text})

    def complete(self, state, tools):
        turn = self.plan(state) if callable(self.plan) else self.plan.pop(0)
        state["messages"].append({"role": "assistant", "content": turn.text,
                                  "tool_calls": [c.__dict__ for c in turn.tool_calls]})
        return turn

    def add_tool_results(self, state, results):
        for call, content in results:
            state["messages"].append({"role": "tool", "tool_call_id": call.id, "content": content})


def make_backend(settings: LLMSettings | None = None, api_key: str | None = None) -> LLMBackend:
    s = settings or LLMSettings()
    if s.provider in ("ollama", "openai", "gemini"):
        return OpenAICompatibleBackend(s, api_key)
    if s.provider == "anthropic":
        return AnthropicBackend(s, api_key)
    raise ValueError(f"unknown LLM_PROVIDER '{s.provider}' (use ollama|openai|anthropic|gemini)")
