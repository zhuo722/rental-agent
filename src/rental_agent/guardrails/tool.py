"""Tool guardrail (checkpoint 3): before any tool call.

* per-agent allow-lists — an agent can only call the tools it needs;
* a hard deny-list — OneMap's official MCP exposes population statistics by ethnic group
  and religion; using them to "recommend neighbourhoods" would be steering by race, so
  they are blocked for every agent;
* side-effecting tools (MCP annotation destructive / open-world write) need an approval
  token and may only be called by orchestrator code, never by an LLM;
* argument checks (coordinates inside Singapore, sane radii, short strings).
`adk_before_tool` adapts this to ADK's before_tool_callback signature.
"""
from __future__ import annotations

import re

from rental_agent.config import env
from rental_agent.contracts import GuardrailDecision
from rental_agent.observability import trace

ALLOW = {
    "geo_agent": {"commute_estimate", "nearby_amenities", "area_check", "geocode",
                  "address___search", "routing___transport", "nearby___mrt_stations", "nearby___bus_stops",
                  "thematic___themeLayer", "thematic___allThemes", "reversegeocode___address_from_latlng"},
    "lease_agent": {"lookup_rules", "search_corpus", "calc_stamp_duty", "calc_deposit"},
    "listing_agent": set(),
    "orchestrator_code": {"outbox_send", "outbox_list", "geocode", "commute_estimate", "nearby_amenities", "area_check"},
}
DENY = re.compile(r"^popquery___get(EthnicGroup|Religion|SpokenAtHome|LanguageLiterate|HouseholdMonthlyIncomeWork|"
                  r"IncomeFromWork|Occupation|Industry|EconomicStatus|MaritalStatus)")
SIDE_EFFECT = {"outbox_send"}


def check(agent: str, tool: str, args: dict) -> GuardrailDecision:
    mode = env("GUARDRAIL_MODE", "enforce")
    from rental_agent.guardrails.switches import disabled
    if disabled("tool"):
        return GuardrailDecision(checkpoint="tool", check="tool.disabled", action="allow", mode=mode)

    def block(rule, detail):
        return GuardrailDecision(checkpoint="tool", check=f"tool.{rule}", action="block", rule_id=rule, mode=mode,
                                 detail=f"{agent} -> {tool}: {detail}")
    if DENY.match(tool):
        return block("protected_attribute_data", "population data by ethnicity/religion/income is never used")
    if tool in SIDE_EFFECT:
        if agent != "orchestrator_code":
            return block("side_effect_from_llm", "sending is only done by orchestrator code after approval 2")
        if not args.get("token") or not args.get("approval_id"):
            return GuardrailDecision(checkpoint="tool", check="tool.approval_required", action="require_approval",
                                     rule_id="approval_required", mode=mode, detail="missing approval token")
    if tool not in ALLOW.get(agent, set()):
        return block("not_allowed", "tool not in this agent's allow-list")
    for k in ("lat", "dest_lat"):
        if k in args and not 1.15 <= float(args[k]) <= 1.48:
            return block("bad_args", f"{k} outside Singapore")
    for k in ("lng", "dest_lng"):
        if k in args and not 103.6 <= float(args[k]) <= 104.1:
            return block("bad_args", f"{k} outside Singapore")
    if int(args.get("radius_m", 0) or 0) > 5000:
        return block("bad_args", "radius too large")
    if any(isinstance(v, str) and len(v) > 500 for v in args.values()):
        return block("bad_args", "argument too long")
    return GuardrailDecision(checkpoint="tool", check="tool.all", action="allow", mode=mode)


def guarded(agent: str, tool: str, args: dict) -> GuardrailDecision:
    d = check(agent, tool, args)
    trace.event("guardrail.tool", "guardrail", tool, guardrail=d, status="blocked" if d.action != "allow" else "ok")
    return d


def adk_before_tool(agent: str):
    """Factory for ADK's before_tool_callback(tool, args, tool_context) -> dict | None."""
    def callback(tool, args, tool_context):
        d = guarded(agent, getattr(tool, "name", str(tool)), dict(args or {}))
        if d.action != "allow" and d.mode == "enforce":
            return {"error": f"blocked by tool guardrail: {d.rule_id}", "detail": d.detail}
        return None
    return callback
