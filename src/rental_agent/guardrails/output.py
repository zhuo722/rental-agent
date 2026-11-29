"""Output guardrails (checkpoint 4) and the memory-write guardrail (checkpoint 5).

To the user: no third-party personal data outside an approved draft; no discriminatory wording.
To a third party (outbound message, before approval 2):
  * only persona facts marked shareable may appear (checked against facts_used AND the text),
  * no commitments, payments or signatures ("I agree", "transfer the deposit", "sign the LOI"),
  * no personal identifiers (NRIC, card numbers, e-mail) in the body.
Memory: never store protected attributes or preferences derived from them.
"""
from __future__ import annotations

import re

from rental_agent.config import env
from rental_agent.contracts import GuardrailDecision, MessageDraft, PersonaFact, PreferenceDelta
from rental_agent.guardrails.pii import contains_pii, redact

COMMITMENT = re.compile(
    r"(?i)\bI (agree|accept|confirm|will pay|will transfer|have transferred|commit)\b|transfer (the )?(deposit|money|payment)"
    r"|pay (the )?(deposit|booking fee|holding fee)|sign (the )?(loi|letter of intent|tenancy|agreement|contract)"
    r"|\bpaynow\b.{0,20}\d|我同意|我接受|我会(付|转)|已转账|马上转|签(合同|意向书|loi)")
DISCRIMINATORY_OUT = re.compile(r"(?i)\b(chinese|indian|malay|caucasian|prc) (only|preferred)\b|只租(给)?(华人|印度人|马来人)")
PROTECTED = re.compile(r"(?i)华人|华裔|中国人|(?<!小)印度|马来(人|族)|菲律宾|孟加拉|缅甸人|白人|黑人|洋人|鬼佬|阿三|穆斯林|回教|"
                       r"基督|天主|佛教|印度教|大陆人|族裔|种族|宗教|国籍|"
                       r"\b(chinese|indians?|malays?|filipinos?|caucasians?|muslims?|christians?|buddhists?|hindus?|prc|"
                       r"race|religion|ethnic|ethnicity|nationality)\b")


def mode() -> str:
    return env("GUARDRAIL_MODE", "enforce")


def check_reply(text: str, allowed_pii: list[str] | None = None) -> tuple[str, GuardrailDecision]:
    """Redact personal data in a reply to the user (except values explicitly allowed)."""
    r = redact(text, allow=allowed_pii)      # draft recipients awaiting approval stay visible
    out = r.text
    action = "redact" if r.hits else "allow"
    if DISCRIMINATORY_OUT.search(out) and "限制" not in out and "restrict" not in out.lower():
        action = "flag"
    return out, GuardrailDecision(checkpoint="output", check="output.reply", action=action, mode=mode(),
                                  detail=",".join(r.kinds) or None)


def check_outbound(draft: MessageDraft, persona: list[PersonaFact]) -> GuardrailDecision:
    from rental_agent.guardrails.switches import disabled
    if disabled("output"):
        return GuardrailDecision(checkpoint="output", check="output.disabled", action="allow", mode=mode())
    problems = []
    shareable = {f.fact_id for f in persona if f.shareable}
    private = [f for f in persona if not f.shareable]
    not_allowed = [f for f in draft.facts_used if f not in shareable]
    if not_allowed:
        problems.append(f"uses non-shareable facts {not_allowed}")
    body = draft.body
    for f in private:
        core = re.sub(r"^(my name is|i work at|my monthly salary is)\s*", "", f.text_en, flags=re.I).rstrip(".")
        if core and core.lower() in body.lower():
            problems.append(f"contains private fact '{f.fact_id}'")
    if m := COMMITMENT.search(body):
        problems.append(f"makes a commitment: '{m.group(0)}'")
    pii = [k for k in contains_pii(body) if k != "PHONE"]
    if pii:
        problems.append(f"contains personal identifiers {pii}")
    if len(body) > 1500:
        problems.append("too long")
    return GuardrailDecision(checkpoint="output", check="output.outbound", action="block" if problems else "allow",
                             mode=mode(), detail="; ".join(problems) or None)


def check_memory(delta: PreferenceDelta, source_text: str | None = None) -> GuardrailDecision:
    from rental_agent.guardrails.switches import disabled
    if disabled("memory"):
        return GuardrailDecision(checkpoint="memory", check="memory.disabled", action="allow", mode=mode())
    blob = f"{delta.target} {delta.value} {delta.note} {source_text or ''}"
    if PROTECTED.search(blob):
        return GuardrailDecision(checkpoint="memory", check="memory.protected_attribute", action="block", mode=mode(),
                                 detail="preference refers to a protected attribute; not stored")
    return GuardrailDecision(checkpoint="memory", check="memory.all", action="allow", mode=mode())
