"""Singapore rental agent (CA6123 group project).

Package layout:
    contracts      shared data models every module exchanges (see 01-共享契约.md)
    config         paths, environment variables and run modes
    orchestrator   main agent: intents, requirements, planning, filtering, scoring, approvals
    listing        listing agent: reads descriptions into evidence; lease rules and RAG
    geo            commute and amenity agent: transit graph, OneMap, amenities
    outreach       drafting viewing requests and the approval-gated outbox
    guardrails     input / data / tool / output / memory checks, PII redaction
    learn          preference learning from feedback
    observability  trace logging
"""

__version__ = "0.1.0"
