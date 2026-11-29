"""Draft viewing requests from a fixed template (no free-form LLM writing).

Every sentence comes from either an allow-listed persona fact or a question id the
listing agent raised. What reaches a real person must not contain invented promises.
The template is a short, polite viewing request; every personal detail in it
comes from a fictional demo persona.
"""
from __future__ import annotations

from rental_agent.contracts import Listing, MessageDraft, PersonaFact, Recipient, UserRequirement, payload_sha256

MAX_QUESTIONS = 4

QUESTIONS_EN = {
    "Q_PET": "Could you check with the landlord whether {pet} is OK?",
    "Q_BYLAWS": "Could you also confirm whether the condo by-laws allow it?",
    "Q_START": "Would the landlord be OK with a lease start between {earliest} and {latest}?",
    "Q_FURNISH": "Could you share which furniture is included?",
    "Q_WHOLE": "Is this the whole unit, with no rooms locked or shared?",
    "Q_DK": "Is this a dual-key unit?",
    "Q_RENT": "Is there any flexibility on the rent?",
    "Q_LEASE": "Would a {months}-month lease be possible?",
}

DEMO_PERSONA = [
    PersonaFact(fact_id="occupants", text_en="It's just me (1 occupant).", shareable=True),
    PersonaFact(fact_id="work", text_en="I work in Raffles Place and hold an Employment Pass.", shareable=True),
    PersonaFact(fact_id="history", text_en="I've been renting in Singapore for a year.", shareable=True),
    PersonaFact(fact_id="pet", text_en="I have one small, quiet pet, vaccinated and licensed where required.",
                shareable=True),
    PersonaFact(fact_id="lease", text_en="I'd like a 1- or 2-year lease. Non-smoker.", shareable=True),
    PersonaFact(fact_id="pet_clause", text_en="I'm happy to add a pet clause, including professional cleaning "
                                              "at handover at my cost.", shareable=True),
    PersonaFact(fact_id="viewing", text_en="I'm available for viewings on weekday evenings after 7pm or any time "
                                           "on weekends.", shareable=True),
    # Kept in the profile but never sent: the output guardrail checks this.
    PersonaFact(fact_id="full_name", text_en="My name is Alex Tan.", shareable=False),
    PersonaFact(fact_id="employer", text_en="I work at Example Pte Ltd.", shareable=False),
    PersonaFact(fact_id="salary", text_en="My monthly salary is $8,000.", shareable=False),
]


def demo_recipient(listing: Listing, n: int) -> Recipient:
    """Agent contacts are redacted in the snapshot; the demo sends to fictional test numbers."""
    return Recipient(display_name=f"Agent for {listing.building or listing.title}", channel="whatsapp",
                     address=f"+65 8000 {n:04d}")


def draft_for(listing: Listing, qids: list[str], req: UserRequirement, persona: list[PersonaFact],
              recipient: Recipient) -> MessageDraft:
    shareable = [f for f in persona if f.shareable and (f.fact_id not in ("pet", "pet_clause") or req.pets)]
    rent = f" (${listing.rent_sgd:,}/month)" if listing.rent_sgd else ""
    greeting = "there" if recipient.display_name.startswith("Agent for") else recipient.display_name
    lines = [f"Hi {greeting}, I'm interested in your listing at {listing.building or listing.title}{rent}. "
             f"Is it still available?", "", "A bit about me:"]
    lines += [f"- {f.text_en}" for f in shareable if f.fact_id != "viewing"]
    pet = "a small pet"
    if req.pets:
        p = req.pets[0]
        pet = {"dog": "a small dog", "cat": "a cat"}.get(p.species, "a small pet")
        if p.weight_kg:
            pet += f" ({p.weight_kg:g} kg{' ' + p.breed if p.breed else ''})"
    used_q = []
    extra = []
    # Keep the four questions that matter most.
    priority = ["Q_PET", "Q_BYLAWS", "Q_START", "Q_WHOLE", "Q_RENT", "Q_DK", "Q_FURNISH", "Q_LEASE"]
    qids = sorted(set(qids), key=lambda q: priority.index(q) if q in priority else 99)[:MAX_QUESTIONS]
    for q in qids:
        if q not in QUESTIONS_EN:
            continue
        text = QUESTIONS_EN[q].format(
            pet=pet,
            earliest=f"{req.move_in.earliest:%-d %b}" if req.move_in else "",
            latest=f"{req.move_in.latest:%-d %b %Y}" if req.move_in else "",
            months=req.lease_months or 12)
        extra.append(text)
        used_q.append(q)
    if extra:
        lines += ["", *extra]
    viewing = next((f for f in shareable if f.fact_id == "viewing"), None)
    if viewing:
        lines += ["", viewing.text_en]
    lines += ["", "Thank you!"]
    body = "\n".join(lines)
    d = MessageDraft(listing_id=listing.listing_id, recipient=recipient, body=body,
                     facts_used=[f.fact_id for f in shareable], questions_used=used_q)
    d.payload_sha256 = payload_sha256(recipient, body, d.attachments)
    return d
