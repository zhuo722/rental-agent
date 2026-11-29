"""Our own MCP server ("sg-rental-tools"): the tools OneMap's official MCP does not have.

    python -m rental_agent.mcp_server.server          # stdio transport (used by ADK's MCPToolset)

Read-only tools: commute_estimate, nearby_amenities, area_check, geocode, outbox_list.
Side-effecting tool: outbox_send — annotated destructive + open-world, so the tool
guardrail requires an approval token for it; the tool also re-verifies the token
itself (hash + HMAC + expiry + one-time use) before writing to the mock outbox.
The same server can be opened in MCP Inspector or Claude Desktop (interoperability).
"""
from __future__ import annotations

import json

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from rental_agent.config import OUTBOX_DIR
from rental_agent.contracts import AreaRule, MessageDraft
from rental_agent.geo import amenities as am
from rental_agent.geo.areas import GEYLANG, area_flag
from rental_agent.geo.transit import load_graph

server = MCPServer(name="sg-rental-tools", version="0.2.0",
                   instructions="Singapore rental helper tools: commute estimates, nearby amenities, area rules, "
                                "and an approval-gated outbox. All coordinates are WGS84.")

READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)


@server.tool(annotations=READ_ONLY)
def commute_estimate(lat: float, lng: float, dest_lat: float, dest_lng: float, dest_name: str = "destination") -> dict:
    """Door-to-door MRT commute estimate (Dijkstra on the MRT network). Use when OneMap routing is unavailable."""
    r = load_graph().route(lat, lng, dest_lat, dest_lng, dest_name)
    if r is None:
        return {"minutes": None, "reason": "no MRT station within 3 km"}
    return {"minutes": r.minutes, "method": r.method, "transfers": r.transfers, "steps": r.steps,
            "lines": [leg.line for leg in r.legs]}


@server.tool(annotations=READ_ONLY)
def nearby_amenities(lat: float, lng: float, types: list[str], radius_m: int = 2000) -> dict:
    """Nearest amenities of the given types (mrt, hawker, supermarket, park, dog_run) within radius_m."""
    out, unsupported = {}, []
    for t in types:
        if t not in am.DATASETS or not am.load(t)[1]:
            unsupported.append(t)
            continue
        out[t] = am.nearby(lat, lng, t, radius_m=radius_m, k=3)
    return {"results": out, "unsupported": unsupported}


@server.tool(annotations=READ_ONLY)
def area_check(lat: float, lng: float, name: str = "", address: str = "", district: int | None = None,
               rules: list[dict] | None = None) -> dict:
    """Whether a location falls in an area the user wants to exclude or down-rank (default rule: Geylang)."""
    parsed = [AreaRule.model_validate(r) for r in rules] if rules else [GEYLANG]
    return area_flag(lat, lng, name, address, district, parsed)


@server.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=True))
def geocode(query: str) -> list[dict]:
    """Search a building, road or postal code on OneMap (cached). Returns up to 5 places."""
    from rental_agent.geo import onemap
    return [p.model_dump() for p in onemap.search(query)]


@server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False,
                                         open_world_hint=True))
def outbox_send(draft: dict, approval_id: str, token: str) -> dict:
    """Send an approved viewing request. Requires the token issued when the user approved this exact message."""
    from rental_agent.orchestrator.approval import ApprovalStore
    from rental_agent.outreach import outbox
    return outbox.send(MessageDraft.model_validate(draft), approval_id, token, ApprovalStore())


@server.tool(annotations=READ_ONLY)
def outbox_list(limit: int = 20) -> list[dict]:
    """Messages already sent to the mock outbox (most recent last)."""
    path = OUTBOX_DIR / "sent.jsonl"
    if not path.exists():
        return []
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    return rows[-limit:]


def main() -> None:
    server.run()          # stdio


if __name__ == "__main__":
    main()
