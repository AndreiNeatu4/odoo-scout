"""Web chat (streamlit run app.py)"""
from __future__ import annotations

import json
import os

import streamlit as st

from assistant.agent import build_assistant
from assistant.config import DEFAULT_MODELS

st.set_page_config(page_title="TehnoMed ERP Assistant", page_icon="📦", layout="wide")

KEY_ENV = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY", "gemini": "GEMINI_API_KEY"}

with st.sidebar:
    st.header("LLM back-end")
    provider = st.selectbox("Provider", ["ollama", "openai", "anthropic", "gemini"],
                            index=["ollama", "openai", "anthropic", "gemini"].index(
                                os.getenv("LLM_PROVIDER", "ollama")))
    model = st.text_input("Model", value=os.getenv("LLM_MODEL") if os.getenv("LLM_PROVIDER") == provider
                          and os.getenv("LLM_MODEL") else DEFAULT_MODELS[provider])
    api_key = None
    if provider in KEY_ENV and not os.getenv(KEY_ENV[provider]):
        api_key = st.text_input(f"{KEY_ENV[provider]}", type="password")
    show_tools = st.toggle("Show tool calls", value=True)
    st.caption("Odoo access: dedicated API user, read-only group, whitelisted read methods.")
    if st.button("New conversation"):
        st.session_state.pop("bot", None)
        st.session_state.pop("chat", None)

    st.subheader("Example questions")
    examples = ["Which invoices are overdue?",
                "Which customer owes us the most money?",
                "Which products are below minimum stock?",
                "Which deliveries are still pending?",
                "What were our sales this year, excluding VAT?",
                "In which month did we have the highest sales?",
                "Who was our best customer last month?",
                "Cancel the latest sales order."]
    for ex in examples:
        if st.button(ex, use_container_width=True):
            st.session_state["pending"] = ex

cfg = (provider, model, bool(api_key))
if st.session_state.get("cfg") != cfg:
    st.session_state.pop("bot", None)
    st.session_state["cfg"] = cfg
if "bot" not in st.session_state:
    try:
        st.session_state["bot"] = build_assistant(provider, model, api_key)
        st.session_state.setdefault("chat", [])
    except Exception as e:  # no API key, Odoo not reachable etc.
        st.error(f"Cannot start the assistant: {e}")
        st.stop()

st.title("TehnoMed ERP Assistant")
st.caption(f"Read-only questions about stock, orders and invoices in Odoo 18 · "
           f"{provider} / {model}")

for m in st.session_state["chat"]:
    with st.chat_message(m["role"]):
        st.markdown(m["content"])
        if show_tools and m.get("tools"):
            with st.expander(f"{len(m['tools'])} tool call(s) · {m.get('latency', '')} s"):
                for c in m["tools"]:
                    st.code(f"{c['tool']}({json.dumps(c['args'], ensure_ascii=False)})"
                            + ("" if c["ok"] else f"  -> ERROR: {c.get('error')}"), language="python")

question = st.chat_input("Ask about stock, orders or invoices...") or st.session_state.pop("pending", None)
if question:
    st.session_state["chat"].append({"role": "user", "content": question})
    with st.spinner("Querying Odoo…"):
        r = st.session_state["bot"].ask(question)
    st.session_state["chat"].append({"role": "assistant", "content": r.display().replace("\n- ", "\n\n- "),
                                     "tools": r.tool_calls, "latency": r.latency_s})
    st.rerun()
