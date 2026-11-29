"""Entry point for `adk web` / `adk run`: exposes root_agent."""
from rental_agent.adk_app.agents import build_root

root_agent = build_root()
