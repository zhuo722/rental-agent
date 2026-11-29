"""Google ADK wiring.

root_agent (RentalOrchestrator, a custom BaseAgent)
    Deterministic orchestration: every user turn goes through ChatAgent.handle()
    (guardrails -> intents -> plan -> sub-agents -> approvals). Custom agents are ADK's
    recommended pattern when the control flow must not be left to an LLM.
  sub_agents:
    geo_assistant (LlmAgent)   — answers open questions about a location using MCP tools:
                                 our own server (stdio) + OneMap's official MCP (HTTP), behind
                                 an allow-list and the tool guardrail callback.
    lease_agent (LlmAgent)     — ADK tool-calling version of the lease agentic RAG
                                 (lookup_rules / search_corpus / calculators).
Both sub-agents are also callable from code through run_subagent().
Run the dev UI with:  adk web src/rental_agent/adk_app   (agent folder: rental)
"""
from __future__ import annotations

import asyncio
import os
import sys
from typing import AsyncGenerator

from google.adk.agents import BaseAgent, LlmAgent
from google.adk.agents.invocation_context import InvocationContext
from google.adk.events import Event
from google.adk.tools.mcp_tool.mcp_session_manager import StdioConnectionParams, StreamableHTTPConnectionParams
from google.adk.tools.mcp_tool.mcp_toolset import McpToolset
from google.genai import types
from mcp.client.stdio import StdioServerParameters
from pydantic import PrivateAttr

from rental_agent.config import ROOT, env
from rental_agent.guardrails.tool import ALLOW, adk_before_tool
from rental_agent.listing import lease_rules, rag

MODEL = env("GEMINI_MODEL", "gemini-3.5-flash-lite")
ONEMAP_ALLOWED = sorted(t for t in ALLOW["geo_agent"] if "___" in t)


# ---------------------------------------------------------------- MCP toolsets
def own_mcp_toolset() -> McpToolset:
    params = StdioServerParameters(command=sys.executable, args=["-m", "rental_agent.mcp_server.server"],
                                   env={**os.environ, "PYTHONPATH": str(ROOT / "src")}, cwd=str(ROOT))
    return McpToolset(connection_params=StdioConnectionParams(server_params=params, timeout=20),
                      tool_filter=["commute_estimate", "nearby_amenities", "area_check", "geocode"])


def onemap_mcp_toolset() -> McpToolset | None:
    from rental_agent.geo import onemap
    try:
        token = onemap.mcp_access_token()
    except Exception:            # noqa: BLE001 — no account configured: run without it
        return None
    return McpToolset(connection_params=StreamableHTTPConnectionParams(
                          url=onemap.MCP_URL, timeout=20, headers={"Authorization": f"Bearer {token}"}),
                      tool_filter=ONEMAP_ALLOWED,          # 36 tools offered; only these are visible
                      header_provider=lambda ctx: {"Authorization": f"Bearer {onemap.mcp_access_token()}"})


# ---------------------------------------------------------------- lease tools (FunctionTools)
def lookup_rules(question: str) -> dict:
    """Look up the deterministic Singapore tenancy rules that match a question."""
    return {"rules": [{"id": r.rule_id, "topic": r.topic, "statement": r.statement, "source_doc": r.doc_id}
                      for r in lease_rules.match(question)]}


def search_corpus(query: str) -> dict:
    """Search the tenancy knowledge base (English, official sources). Returns passages with ids and URLs."""
    return {"passages": [{"id": c.chunk_id, "title": f"{c.title} — {c.heading}", "text": c.text[:800],
                          "url": c.source_url} for c in rag.search(query)]}


def calc_stamp_duty(monthly_rent: float, months: int) -> dict:
    """Stamp duty for a Singapore residential lease of up to 4 years."""
    return lease_rules.calc_stamp_duty(monthly_rent, months)


def calc_deposit(monthly_rent: float, lease_months: int) -> dict:
    """Typical security deposit (one month per year of lease)."""
    return lease_rules.calc_deposit(monthly_rent, lease_months)


def build_geo_assistant() -> LlmAgent:
    tools = [own_mcp_toolset()]
    om = onemap_mcp_toolset()
    if om is not None:
        tools.append(om)
    return LlmAgent(
        name="geo_assistant", model=MODEL,
        description="Answers questions about a Singapore location: transport, nearby amenities, routes.",
        instruction=("You answer questions about the surroundings of a rental listing in Singapore, in Chinese. "
                     "Use the tools; never guess distances or times. Say which tool each fact came from. "
                     "Never use or mention population statistics by race, religion or nationality."),
        tools=tools, before_tool_callback=adk_before_tool("geo_agent"))


def build_lease_agent() -> LlmAgent:
    return LlmAgent(
        name="lease_agent", model=MODEL,
        description="Answers Singapore tenancy questions with citations (agentic RAG).",
        instruction=("Answer the tenancy question in Chinese. First call lookup_rules. If the rules do not fully answer "
                     "it, call search_corpus with 1-3 English queries, read the passages, and search again with a better "
                     "query if something is missing. Use calc_stamp_duty / calc_deposit for any money. Every sentence "
                     "must end with its source id in brackets (rule id or passage id). If nothing answers it, say so "
                     "and suggest whom to ask. End with: 不构成法律意见。"),
        tools=[lookup_rules, search_corpus, calc_stamp_duty, calc_deposit],
        before_tool_callback=adk_before_tool("lease_agent"))


# ---------------------------------------------------------------- root agent
class RentalOrchestrator(BaseAgent):
    """Custom orchestrator: code owns the flow; LLM steps happen inside ChatAgent."""
    _chats: dict = PrivateAttr(default_factory=dict)

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        from rental_agent.orchestrator.chat import ChatAgent
        text = "".join(p.text or "" for p in (ctx.user_content.parts if ctx.user_content else []))
        chat = self._chats.get(ctx.session.id)
        if chat is None:
            chat = self._chats[ctx.session.id] = ChatAgent(session_id=f"adk-{ctx.session.id[:8]}")
        reply = await asyncio.to_thread(chat.handle, text)
        yield Event(author=self.name, invocation_id=ctx.invocation_id,
                    content=types.Content(role="model", parts=[types.Part(text=reply.text)]))


def build_root() -> RentalOrchestrator:
    return RentalOrchestrator(name="rental_orchestrator",
                              description="Singapore rental assistant (search, review, commute, approvals, learning).",
                              sub_agents=[build_geo_assistant(), build_lease_agent()])


# ---------------------------------------------------------------- run a sub-agent from code
def run_subagent(agent: LlmAgent, text: str) -> str:
    """Run an ADK agent for one message and return its final text (used by the chat controller)."""
    from google.adk.runners import InMemoryRunner

    async def go() -> str:
        runner = InMemoryRunner(agent=agent, app_name="rental")
        session = await runner.session_service.create_session(app_name="rental", user_id="u")
        final = ""
        async for ev in runner.run_async(user_id="u", session_id=session.id,
                                         new_message=types.Content(role="user", parts=[types.Part(text=text)])):
            if ev.content and ev.content.parts and ev.author == agent.name:
                t = "".join(p.text or "" for p in ev.content.parts)
                if t.strip():
                    final = t
        return final
    return asyncio.run(go())
