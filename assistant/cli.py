"""Chat in the terminal.

    python -m assistant.cli --provider ollama --model qwen2.5:7b -v
"""
from __future__ import annotations

import argparse
import json

from .agent import build_assistant


def main():
    ap = argparse.ArgumentParser(description="T25 - LLM assistant for Odoo (read-only)")
    ap.add_argument("--provider", choices=["ollama", "openai", "anthropic", "gemini"])
    ap.add_argument("--model")
    ap.add_argument("-v", "--verbose", action="store_true", help="show tool calls")
    a = ap.parse_args()
    bot = build_assistant(a.provider, a.model)
    print(f"[{bot.backend.provider} / {bot.backend.model}]  type 'exit' to quit, 'reset' to clear history")
    while True:
        try:
            q = input("\nYou > ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not q:
            continue
        if q.lower() in ("exit", "quit"):
            break
        if q.lower() == "reset":
            bot.reset()
            continue
        r = bot.ask(q)
        if a.verbose:
            for c in r.tool_calls:
                print("  tool:", c["tool"], json.dumps(c["args"], ensure_ascii=False),
                      "OK" if c["ok"] else "ERROR " + c.get("error", ""))
        print(f"\nAssistant > {r.display()}\n  ({r.latency_s}s, {len(r.tool_calls)} tool calls)")


if __name__ == "__main__":
    main()
