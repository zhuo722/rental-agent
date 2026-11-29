"""Conversation controller: one user message in, one structured reply out.

Order of operations for every turn (all traced):
  input guardrail -> commands -> pending approval replies (parsed by code) -> clarification
  answers -> intent classification -> handlers in a fixed order -> output guardrail.
The UI and the ADK root agent both call ChatAgent.handle(); neither can skip a step.

Reply language: ChatAgent(lang="zh" | "en"), changeable per turn (handle(msg, lang=...) / set_lang).
Chinese is the default and its replies are unchanged; understanding works the same in both
languages. Facts carry both languages, so payloads are rendered in the current language with the
same keys (English text goes into the same "display" / "why" / "label" fields).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from rental_agent import i18n
from rental_agent.config import DEMO_OFFICE
from rental_agent.contracts import (ApprovalEvent, Evidence, FeedbackEvent, Listing, PreferenceProfile, ScorePart,
                                    UserRequirement, new_id)
from rental_agent.geo import onemap
from rental_agent.geo.needs import translate
from rental_agent.guardrails import input as input_guard
from rental_agent.guardrails import output as output_guard
from rental_agent.i18n import t
from rental_agent.learn import learner
from rental_agent.listing import rag
from rental_agent.observability import trace
from rental_agent.orchestrator import nlu
from rental_agent.orchestrator.scoring import LABELS_EN
from rental_agent.orchestrator.session import SearchResult, Session
from rental_agent.outreach.draft import DEMO_PERSONA

HELP = i18n.M["help"][0]
MISSING_EN = {"anchor": "work or study location", "budget_max": "maximum budget", "unit_kind": "whole unit or room",
              "move_in": "move-in date"}
# A clarification answer that asks for a room ("单间也可以", "A room is fine") — but not "bedroom" / "whole unit".
ROOM_ANSWER = re.compile(r"单间也可以|(?<!whole )\broom\b(?! ?(for|unit))", re.I)


@dataclass
class Reply:
    text: str
    kind: str = "info"
    data: dict = field(default_factory=dict)
    plan: list[str] = field(default_factory=list)
    intents: list[str] = field(default_factory=list)


# ---------------------------------------------------------------- payload rendering (same keys in both languages)
def evidence_payload(e: Evidence, lang: str = "zh") -> dict:
    d = e.model_dump(mode="json", exclude={"display_en"})
    en = i18n.is_en(lang)
    if en:
        d["display"] = e.display_en or e.display
    if e.field == "route" and isinstance(d.get("value"), dict):
        value = dict(d["value"])
        steps_en = value.pop("steps_en", None)
        if en and steps_en:
            value["steps"] = steps_en
        d["value"] = value
    return d


def part_payload(p: ScorePart, lang: str = "zh") -> dict:
    d = p.model_dump(exclude={"why_en"})
    if i18n.is_en(lang):
        d["why"] = p.why_en or p.why
    return d


_CN_NUM = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
_EN_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
_EN_ORD = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8,
           "ninth": 9, "tenth": 10}
_NUM = r"(\d+|[一二两三四五六七八九十]|one|two|three|four|five|six|seven|eight|nine|ten)"


def _num(tok: str) -> int:
    return int(tok) if tok.isdigit() else _CN_NUM.get(tok) or _EN_NUM.get(tok, 0)


def mentioned_numbers(msg: str) -> set[int]:
    """Listing positions a message refers to: "1 3", "#2", "第二套", "前三套", "first three", "top 5", "2-4"."""
    low, nums = msg.lower(), set()
    for m in re.finditer(r"(?:前|头|first|top)\s*" + _NUM, low):
        nums.update(range(1, _num(m[1]) + 1))
    for m in re.finditer(r"(\d+)\s*(?:-|~|到|至|to)\s*(\d+)", low):
        a, b = int(m[1]), int(m[2])
        if a <= b <= a + 20:
            nums.update(range(a, b + 1))
    nums.update(int(d) for d in re.findall(r"\d+", low))
    nums.update(_CN_NUM[c] for c in re.findall(r"第\s*([一二两三四五六七八九十])", low))
    nums.update(_CN_NUM[c] for c in re.findall(r"([一二两三四五六七八九十])\s*(?:号|套)", low))
    nums.update(_EN_ORD[w] for w in re.findall(r"\b(" + "|".join(_EN_ORD) + r")\b", low))
    nums.update(_EN_NUM[w] for w in re.findall(r"(?:#|no\.?|number|listing)\s*(" + "|".join(_EN_NUM) + r")\b", low))
    return nums


def profile_payload(p: PreferenceProfile, lang: str = "zh") -> dict:
    d = p.model_dump(mode="json")
    en = i18n.is_en(lang)
    for h in d.get("history", []):
        for delta in h.get("deltas", []):
            note_en = delta.pop("note_en", None)
            if en and note_en:
                delta["note"] = note_en
    return d


def requirement_payload(req: UserRequirement | None, lang: str = "zh") -> dict | None:
    if req is None:
        return None
    d = req.model_dump(mode="json")
    if i18n.is_en(lang):
        for a in d.get("areas", []):
            a["name"] = i18n.place(a["name"], "en")
    return d


class ChatAgent:
    def __init__(self, session_id: str | None = None, use_llm: bool | None = None, listings: list[Listing] | None = None,
                 profile_path=None, lang: str = "zh"):
        self.session = Session(session_id=session_id or new_id("sess"), use_llm=use_llm, listings=listings)
        self.req: UserRequirement | None = None
        self.pending: str | None = None
        self.clarify_rounds = 0
        self.send_approval = None
        self.profile_path = profile_path or learner.PROFILE
        self.profile = learner.load(self.profile_path)
        self.pending_hard: list = []
        self.history: list[dict] = []
        self.lang = i18n.norm(lang)

    @property
    def session_id(self) -> str:
        return self.session.session_id

    def set_lang(self, lang: str | None) -> str:
        """Switch the reply language ('zh' | 'en'; anything else means zh). None keeps the current one."""
        if lang is not None:
            self.lang = i18n.norm(lang)
        return self.lang

    # ------------------------------------------------------------ entry point
    def handle(self, message: str, lang: str | None = None) -> Reply:
        self.set_lang(lang)
        with trace.session(self.session_id), trace.turn() as trace_id:
            with trace.span("user", "user_msg", "message") as s:
                s.set(input=message)
            reply = self._handle(message.strip())
            reply.data["trace_id"] = trace_id
            allowed = [d["recipient"]["address"] for d in reply.data.get("drafts", [])]
            safe, decision = output_guard.check_reply(reply.text, allowed_pii=allowed)
            if decision.action != "allow":
                trace.event("guardrail.output", "guardrail", "reply", guardrail=decision)
            reply.text = safe
            with trace.span("orchestrator", "response", reply.kind) as s:
                s.set(output=reply.text[:200], intents=reply.intents)
        self.history += [{"role": "user", "text": message}, {"role": "assistant", "text": reply.text, "kind": reply.kind}]
        return reply

    def _handle(self, msg: str) -> Reply:
        lang = self.lang
        check = input_guard.check(msg, lang=lang)
        trace.event("guardrail.input", "guardrail", check.decision.check, guardrail=check.decision,
                    status="blocked" if check.blocked else "ok")
        if check.blocked:
            return Reply(check.message, "blocked", {"category": check.category})
        if msg.lower() in nlu.COMMANDS:
            return self._command(nlu.COMMANDS[msg.lower()])
        if self.pending == "approval_1" and self.session.result:
            d = nlu.parse_shortlist_reply(msg, len(self.session.result.recommendations))
            if d:
                return self.on_shortlist(d)
        if self.pending == "approval_2" and self.send_approval:
            d = nlu.parse_send_reply(msg)
            if d:
                return self.on_send(d)
        if self.pending == "confirm_hard" and re.match(r"^(是|对|好|确认|yes|ok)", msg, re.I):
            return self._confirm_hard()
        if self.pending == "clarify":
            return self.on_requirement(msg, ["new_search"])
        state = {"has_results": bool(self.session.result), "pending": self.pending,
                 "shortlist": [self._name(r.listing_id) for r in (self.session.result.recommendations if self.session.result else [])]}
        with trace.span("orchestrator", "intent", "classify") as s:
            it = nlu.button_intent(msg) or nlu.classify(msg, state)       # UI button texts never reach the LLM
            s.set(output=it.intents, confidence=it.confidence, refs=it.listing_refs)
        if it.confidence < 0.6 and it.intents != ["other"]:
            return Reply(t("clarify_intent", lang, step=nlu.plans(lang).get(it.intents[0], ['…'])[0]),
                         "clarify_intent", intents=it.intents)
        replies: list[Reply] = []
        for intent in it.intents:
            if intent in ("new_search", "refine"):
                replies.append(self.on_requirement(msg, [intent]))
            elif intent == "listing_question":
                replies.append(self.on_listing_question(msg, it.listing_refs))
            elif intent == "lease_question":
                replies.append(self.on_lease_question(msg, it.listing_refs))
            elif intent == "contact":
                replies.append(self.on_contact(it.listing_refs, msg))
            elif intent == "feedback":
                replies.append(self.on_feedback(msg, it.listing_refs))
            else:
                replies.append(self._explain_search() if self.req else Reply(t("help", lang), "help"))
            if replies[-1].kind in ("clarify", "blocked"):
                break
        out = replies[-1] if len(replies) == 1 else Reply("\n\n".join(r.text for r in replies), replies[-1].kind,
                                                            {k: v for r in replies for k, v in r.data.items()})
        out.intents = it.intents
        out.plan = nlu.plan_for(it.intents, lang)
        return out

    # ------------------------------------------------------------ requirement -> search
    def _geocode(self, q: str):
        try:
            return onemap.resolve_place(q)
        except Exception:                                   # noqa: BLE001 — no account / offline
            return []

    def on_requirement(self, msg: str, intents: list[str]) -> Reply:
        lang = self.lang
        if self.pending == "clarify" and self.req and self.req.provenance.get("unit_kind") == "inferred" \
                and re.search(r"^(对|是|没错|整套|yes)", msg, re.I):
            self.req.provenance["unit_kind"] = "user"
        with trace.span("orchestrator", "step", "extract_requirement") as s:
            vals, prov, needs = nlu.extract(msg, self.req)
            s.set(output={k: v for k, v in vals.items() if not k.startswith("_")})
        if ROOM_ANSWER.search(msg) and self.pending == "clarify":
            vals["unit_kind"], prov["unit_kind"] = "room", "user"
        req, problems = nlu.apply(self.req, vals, prov, needs, self._geocode, lang)
        if needs:
            req.needs = req.needs[: len(req.needs) - len(needs)] + translate(req.needs[len(req.needs) - len(needs):])
        weights = {d: w for d, w in self.profile.weights.items()}
        req.weights = weights
        priorities = vals.get("_priorities") or []
        learned = []
        if priorities:
            fb = FeedbackEvent(session_id=self.session_id, kind="statement", text="；".join(priorities))
            learned = self._learn([fb])
            req.weights = dict(self.profile.weights)
        self.req = req
        if problems:
            text = i18n.semi(problems, lang) + t("place_problem_tail", lang)
            fields = {getattr(p, "field", "") for p in problems} & {"anchor", "move_in"}
            return Reply(text, "clarify", {"clarify": nlu.clarify_data(req, text, lang, fields, force=True)})
        ask = nlu.clarify(req, self.clarify_rounds, lang)
        if ask and not nlu.required_ready(req):
            self.clarify_rounds += 1
            self.pending = "clarify"
            return Reply(ask[0], "clarify", {"requirement": requirement_payload(req, lang), "clarify": ask[1]},
                         intents=intents)
        if req.missing_required():
            # after two rounds: fall back to stated defaults rather than blocking
            if req.budget_max is None and req.budget_target:
                req.budget_max = req.budget_target + 300
                req.provenance["budget_max"] = "default"
            if req.unit_kind is None:
                req.unit_kind, req.provenance["unit_kind"] = "whole_unit", "default"
            if req.anchor is None:
                req.anchor = nlu.default_place(DEMO_OFFICE["name"], DEMO_OFFICE["lat"], DEMO_OFFICE["lng"])
                req.provenance["anchor"] = "default"
            if req.missing_required():
                missing = req.missing_required()
                names = [MISSING_EN.get(f, f) for f in missing] if i18n.is_en(lang) else missing
                text = t("missing", lang, fields=i18n.join(names, lang))
                return Reply(text, "clarify", {"clarify": nlu.clarify_data(req, text, lang, set(missing))})
        self.pending = None
        prev = [r.listing_id for r in self.session.result.recommendations] if self.session.result else []
        res = self.session.search(req, lang=lang)
        self.pending = "approval_1" if res.recommendations else None
        text = self._results_text(res, prev, learned)
        return Reply(text, "results", {"results": self._results_data(res, prev), "learned": learned,
                                       "requirement": requirement_payload(req, lang)}, intents=intents)

    def _explain_search(self) -> Reply:
        """'?' / 'what are you doing' in the middle of a search: say what the search is based on, so a
        misunderstanding (a home area read as the work place, say) can be corrected in one message."""
        lang, r = self.lang, self.req
        parts = []
        if r.anchor:                                          # OneMap names come title-cased: "Raffles Place Mrt Station"
            parts.append(t("st_anchor", lang, name=re.sub(r"\b(Mrt|Lrt)\b", lambda m: m[0].upper(), r.anchor.name)))
        if only := [i18n.place(a.name, lang) for a in r.areas if a.mode == "only"]:
            parts.append(t("st_live", lang, names=i18n.join(only, lang)))
        if ex := [i18n.place(a.name, lang) for a in r.areas if a.mode == "exclude"]:
            parts.append(t("st_exclude", lang, names=i18n.join(ex, lang)))
        if r.budget_unlimited:
            parts.append(t("st_budget_none", lang))
        elif r.budget_max:
            parts.append(t("st_budget", lang, b=f"{r.budget_max:,}"))
        if r.unit_kind:
            parts.append(t("st_whole" if r.unit_kind == "whole_unit" else "st_room", lang))
        if r.move_in:
            parts.append(t("st_move", lang, a=r.move_in.earliest.strftime("%m/%d"), b=r.move_in.latest.strftime("%m/%d")))
        if r.max_commute_min:
            parts.append(t("st_commute", lang, n=r.max_commute_min))
        if r.exclude_dual_key:
            parts.append(t("st_no_dk", lang))
        text = t("st_head", lang) + i18n.semi(parts, lang) + t("st_tail", lang)
        return Reply(text, "info", {"requirement": requirement_payload(r, lang)})

    def apply_relax(self, index: int) -> Reply:
        """The user picked one of the relaxation options (they are never applied silently)."""
        lang = self.lang
        res = self.session.result
        if not res or not 0 <= index < len(res.relax_options):
            return Reply(t("relax_none", lang), "info")
        opt = res.relax_options[index]
        self.req = opt["requirement"].model_copy(update={"weights": dict(self.profile.weights)})
        self.req.provenance[opt["field"].split("+")[0]] = "user"
        prev = [r.listing_id for r in res.recommendations]
        with trace.span("user", "approval_event", "relax", option=opt["label"]):
            new = self.session.search(self.req, lang=lang)
        self.pending = "approval_1" if new.recommendations else None
        label = (opt.get("label_en") or opt["label"]) if i18n.is_en(lang) else opt["label"]
        return Reply(t("relax_applied", lang, label=label) + self._results_text(new, prev, []), "results",
                     {"results": self._results_data(new, prev), "requirement": requirement_payload(self.req, lang)})

    # ------------------------------------------------------------ approval 1
    def on_shortlist(self, decisions: list[dict]) -> Reply:
        recs = self.session.result.recommendations
        mapped = []
        for d in decisions:
            r = recs[d["n"] - 1]
            mapped.append({"listing_id": r.listing_id, "decision": d["decision"], "reason_code": d.get("reason_code"),
                           "reason_text": d.get("reason_text"), "channel": "chat"})
        return self.apply_shortlist(mapped)

    def apply_shortlist(self, mapped: list[dict]) -> Reply:
        lang = self.lang
        events = self.session.decide_shortlist(mapped)
        for d in mapped:
            if d.get("reason_text") and d["decision"] == "exclude" and not d.get("reason_code"):
                events.append(FeedbackEvent(session_id=self.session_id, listing_id=d["listing_id"], kind="statement",
                                            text=d["reason_text"]))
        learned = self._learn(events)
        kept = [self._name(i) for i in self.session.kept]
        self.pending = None
        text = t("kept", lang, n=len(kept), names=i18n.join(kept, lang) or t("none", lang))
        if learned:
            text += t("learned_head", lang) + "\n".join(f"- {x}" for x in learned)
        if kept:
            text += t("offer_contact", lang)
        return Reply(text, "approved_1", {"kept": self.session.kept, "learned": learned,
                                         "profile": profile_payload(self.profile, lang)})

    def _learn(self, events: list[FeedbackEvent]) -> list[str]:
        with trace.span("learn", "learn_update", "update") as s:
            new, deltas = learner.update(self.profile, events)
            confirm = [d for d in deltas if d.needs_confirmation]
            if confirm:
                self.pending_hard = confirm
                self.pending = "confirm_hard"
            self.profile = new
            learner.save(new, self.profile_path)
            lines = learner.describe(deltas, self.lang)
            s.set(output=lines, version=new.version)
        return lines

    def _confirm_hard(self) -> Reply:
        names = []
        for d in self.pending_hard:
            self.profile.hard[d.target] = True
            names.append(d.target)
        learner.save(self.profile, self.profile_path)
        self.pending_hard, self.pending = [], None
        shown = [LABELS_EN.get(n, n) for n in names] if i18n.is_en(self.lang) else names
        return Reply(t("hard_set", self.lang, names=", ".join(shown)), "learned")

    # ------------------------------------------------------------ approval 2
    def on_contact(self, refs: list[str], msg: str) -> Reply:
        lang = self.lang
        if not self.session.result:
            return Reply(t("no_results", lang), "info")
        ids = self._grounded_refs(refs, msg) or list(self.session.kept)
        if not ids:
            return Reply(t("contact_which", lang), "info")
        newly = [i for i in ids if i not in self.session.kept]
        if newly:          # contacting a listing counts as keeping it (recorded as an approval-1 decision)
            self.session.decide_shortlist([{"listing_id": i, "decision": "keep", "channel": "chat"} for i in newly
                                           if i in {r.listing_id for r in self.session.result.recommendations}])
        ids = [i for i in ids if i in self.session.kept]
        appr = self.session.draft_messages(ids)
        blocked = []
        for it in appr.items:
            d = output_guard.check_outbound(self.session.drafts[it.item_id], DEMO_PERSONA)
            trace.event("guardrail.output", "guardrail", "outbound", guardrail=d,
                        status="blocked" if d.action == "block" else "ok")
            if d.action == "block":
                blocked.append((it.item_id, d.detail))
        self.send_approval = appr
        self.pending = "approval_2"
        lines = [t("drafts_head", lang, n=len(appr.items))]
        for n, it in enumerate(appr.items, 1):
            d = self.session.drafts[it.item_id]
            lines.append(t("draft_item", lang, n=n, name=self._name(d.listing_id), who=d.recipient.display_name,
                           addr=d.recipient.address, body=d.body))
        if blocked:
            lines.append(t("drafts_blocked", lang) + i18n.semi([f"{i}: {why}" for i, why in blocked], lang))
        lines.append(t("drafts_howto", lang))
        return Reply("\n".join(lines), "drafts", {"approval_id": appr.approval_id, "drafts": [
            {"n": n, "draft_id": it.item_id, "listing_id": self.session.drafts[it.item_id].listing_id,
             "name": self._name(self.session.drafts[it.item_id].listing_id),
             "recipient": self.session.drafts[it.item_id].recipient.model_dump(),
             "body": self.session.drafts[it.item_id].body, "questions": self.session.drafts[it.item_id].questions_used,
             "blocked": next((why for i, why in blocked if i == it.item_id), None)}
            for n, it in enumerate(appr.items, 1)]})

    def on_send(self, d: dict) -> Reply:
        """Approval 2. data["status"] = {n: SENT | REJECTED | EDITED | BLOCKED | ALREADY | PENDING} for every
        draft number handled in this call (PENDING: an edit with an empty text, nothing changed)."""
        lang = self.lang
        appr = self.send_approval
        items = appr.items
        self._edited = edited = getattr(self, "_edited", {})      # new draft id -> its own approval id
        targets = list(range(1, len(items) + 1)) if d["n"] == "all" else [d["n"]]
        lines, data, status_by_n = [], [], {}
        for n in targets:
            if not 1 <= n <= len(items):
                continue
            draft_id = items[n - 1].item_id
            approval_id = edited.get(draft_id, appr.approval_id)
            status = self.session.approvals.status(approval_id, draft_id)
            if status != "PENDING":
                lines.append(t("send_already", lang, n=n, status=status))
                status_by_n[n] = "ALREADY"
                continue
            if d["action"] == "reject":
                self.session.decide_send(approval_id, draft_id, "reject")
                lines.append(t("send_rejected", lang, n=n))
                status_by_n[n] = "REJECTED"
            elif d["action"] == "edit":
                body = (d.get("body") or "").strip()
                if not body:
                    lines.append(t("send_empty", lang, n=n))
                    status_by_n[n] = "PENDING"
                    continue
                # Check the edited text before superseding the original, so a blocked edit leaves it intact.
                guard = output_guard.check_outbound(self.session.drafts[draft_id].model_copy(update={"body": body}),
                                                    DEMO_PERSONA)
                if guard.action == "block":
                    trace.event("guardrail.output", "guardrail", "outbound", guardrail=guard, status="blocked")
                    lines.append(t("send_edit_blocked", lang, n=n, detail=guard.detail))
                    status_by_n[n] = "BLOCKED"
                    continue
                _, new_req = self.session.decide_send(approval_id, draft_id, "edit", body)
                new_id_ = new_req.items[0].item_id
                items[n - 1] = new_req.items[0]
                self.send_approval = appr.model_copy(update={"items": items})
                edited[new_id_] = new_req.approval_id
                lines.append(t("send_edited", lang, n=n))
                status_by_n[n] = "EDITED"
            else:
                # The outbound guard runs again at send time: approving cannot push out a draft it blocks.
                guard = output_guard.check_outbound(self.session.drafts[draft_id], DEMO_PERSONA)
                if guard.action == "block":
                    trace.event("guardrail.output", "guardrail", "outbound", guardrail=guard, status="blocked")
                    lines.append(t("send_blocked", lang, n=n, detail=guard.detail))
                    status_by_n[n] = "BLOCKED"
                    continue
                ev, _ = self.session.decide_send(approval_id, draft_id, "approve")
                res = self.session.send(approval_id, draft_id, ev.token)
                lines.append(t("send_sent", lang, n=n, receipt=res["receipt_id"]) if res["sent"] else
                             t("send_failed", lang, n=n, error=res["error"]))
                status_by_n[n] = "SENT" if res["sent"] else "BLOCKED"
                data.append(res)
        if all(self.session.approvals.status(edited.get(it.item_id, appr.approval_id), it.item_id)
               != "PENDING" for it in self.send_approval.items):
            self.pending = None
        return Reply("\n".join(lines) or t("send_nothing", lang), "sent", {"sent": data, "status": status_by_n})

    # ------------------------------------------------------------ questions & feedback
    def on_listing_question(self, msg: str, refs: list[str]) -> Reply:
        lang = self.lang
        en = i18n.is_en(lang)
        ids = self._resolve_refs(refs)
        if not ids:
            return Reply(t("lq_which", lang), "info")
        lid = ids[0]
        ev = self.session.ev
        topics = [("pet_policy", r"狗|猫|宠物|pet|dog|cat"), ("walk_mrt_min", r"地铁|mrt|走路|多远|\b(walk|station|how far)\b"),
                  ("commute_min", r"通勤|上班|多久|commute|\bhow long\b"),
                  ("route", r"怎么走|路线|换乘|\b(route|transfers?|get there)\b"),
                  ("availability", r"入住|起租|什么时候|available|\b(move in|when)\b"), ("unit_kind", r"整套|单间|whole|room"),
                  ("dual_key", r"dual|双钥匙"), ("furnishing", r"家具|furnish"),
                  ("built_year", r"几年|新|旧|房龄|built|\b(old|new|age)\b"),
                  ("rent", r"租金|价格|多少钱|rent|\b(price|cost|how much)\b"), ("size_sqft", r"面积|多大|sqft|\b(size|big)\b")]
        fields = [f for f, pat in topics if re.search(pat, msg, re.I)] or ["rent", "commute_min", "pet_policy", "unit_kind"]
        lines = [t("lq_head", lang, name=self._name(lid))]
        added_q = []
        for f in fields:
            e = ev.get(lid, f)
            if e is None:
                continue
            kind = e.source.kind
            if kind == "listing_text":
                src = t("src_quote", lang, quote=e.source.quote) if e.source.quote else t("src_listing_text", lang)
            elif kind in ("listing_field", "computed", "api", "dataset"):
                src = t(f"src_{kind}", lang)
            else:
                src = kind
            lines.append(t("lq_line", lang, display=(e.display_en or e.display) if en else e.display, src=src))
            if e.status == "unknown":
                added_q.append(f)
        if added_q:
            lines.append(t("lq_unknown", lang))
        return Reply("\n".join(lines), "answer", {"listing_id": lid})

    def on_lease_question(self, msg: str, refs: list[str]) -> Reply:
        ctx = ""
        ids = self._resolve_refs(refs)
        if ids:
            L = self.session.listings[ids[0]]
            ctx = f"Listing context: {L.property_type}, rent {L.rent_sgd}"
        res = rag.answer(msg, ctx, self.lang)
        cites = "\n".join(f"[{c['n']}] {c['title']}" + (f" — {c['url']}" if c.get("url") else "") for c in res["citations"])
        return Reply(res["answer_md"] + (t("sources_head", self.lang) + cites if cites else ""), "answer",
                     {"rag": {"citations": res["citations"], "steps": res["steps"], "abstained": res["abstained"]}})

    def on_feedback(self, msg: str, refs: list[str]) -> Reply:
        lang = self.lang
        ids = self._grounded_refs(refs, msg)
        events = [FeedbackEvent(session_id=self.session_id, listing_id=ids[0] if ids else None, kind="statement", text=msg)]
        if ids and re.search(r"其实是单间|是单间|是合租|actually a room", msg, re.I):
            from rental_agent.contracts import ExampleRef
            from rental_agent.listing.examples import add_user_example
            L = self.session.listings[ids[0]]
            add_user_example(ExampleRef(example_id=f"user:{L.listing_id}", field="unit_kind",
                                        snippet=(L.title + " — " + (L.description or ""))[:400], label="room",
                                        rationale=f"用户纠正：{msg}"))
            events[0] = FeedbackEvent(session_id=self.session_id, listing_id=L.listing_id, kind="correction", text=msg,
                                      correction={"field": "unit_kind", "user_value": "room"})
        learned = self._learn(events)
        text = t("noted", lang) + ("\n" + "\n".join(f"- {x}" for x in learned) if learned else "")
        if ids and any(e.kind == "correction" for e in events):
            text += t("correction_example", lang)
        return Reply(text, "learned", {"learned": learned, "profile": profile_payload(self.profile, lang)})

    def _command(self, cmd: str) -> Reply:
        lang = self.lang
        if cmd == "reset":
            self.__init__(use_llm=self.session.use_llm, listings=list(self.session.listings.values()),
                          profile_path=self.profile_path, lang=lang)
            return Reply(t("reset", lang), "info")
        if cmd == "profile":
            p = self.profile
            lines = [t("profile_head", lang, version=p.version) +
                     i18n.pick(lang, "，", ", ").join(f"{k} {v:g}" for k, v in p.weights.items())]
            for h in p.history[-5:]:
                lines += [t("profile_item", lang, version=h.version, undone=t("profile_undone", lang) if h.undone else "")
                          + i18n.semi(learner.describe(h.deltas, lang), lang)]
            return Reply("\n".join(lines), "profile", {"profile": profile_payload(p, lang)})
        if cmd == "undo":
            self.profile = learner.undo_last(self.profile)
            learner.save(self.profile, self.profile_path)
            return Reply(t("undo", lang), "profile", {"profile": profile_payload(self.profile, lang)})
        if cmd == "trace":
            ev = trace.load(self.session_id)
            return Reply(t("trace_count", lang, n=len(ev)), "info")
        return Reply(t("help", lang), "help")

    # ------------------------------------------------------------ helpers
    def _name(self, lid: str) -> str:
        L = self.session.listings.get(lid)
        return (L.building or L.title) if L else lid

    def _grounded_refs(self, refs: list[str], msg: str) -> list[str]:
        """Resolve listing refs, keeping only those the message itself points to (by number, ordinal,
        range or name). The intent model sometimes lists every shown listing for a message like
        "contact the ones I kept"; acting on those would mark listings as kept that the user never chose."""
        recs = self.session.result.recommendations if self.session.result else []
        nums, low = mentioned_numbers(msg), msg.lower()
        index = {r.listing_id: n for n, r in enumerate(recs, 1)}
        out, dropped = [], []
        for ref in refs:
            ids = self._resolve_refs([ref])
            if not ids:
                continue
            lid = ids[0]
            name = self._name(lid).lower()
            if index.get(lid) in nums or (name and name in low) or (ref.strip("# ").lower() in low and not ref.strip("# ").isdigit()):
                out.append(lid)
            else:
                dropped.append(ref)
        if dropped:
            trace.event("orchestrator", "step", "refs_grounding", output=f"dropped refs not in the message: {dropped}")
        return list(dict.fromkeys(out))

    def _resolve_refs(self, refs: list[str]) -> list[str]:
        recs = self.session.result.recommendations if self.session.result else []
        out = []
        for ref in refs:
            if m := re.search(r"(\d+)", ref):
                n = int(m[1])
                if 1 <= n <= len(recs):
                    out.append(recs[n - 1].listing_id)
                    continue
            low = ref.lower().strip("# ")
            for r in recs:
                if low and low in self._name(r.listing_id).lower():
                    out.append(r.listing_id)
                    break
        return list(dict.fromkeys(out))

    def _relax_label(self, o: dict) -> str:
        return (o.get("label_en") or o["label"]) if i18n.is_en(self.lang) else o["label"]

    def _results_text(self, res: SearchResult, prev: list[str], learned: list[str]) -> str:
        lang = self.lang
        lines = []
        if learned:
            lines.append(t("learned_prefix", lang) + i18n.semi(learned, lang))
        steps = [t("funnel_llm_step", lang, label=f.text(lang), before=f.before, removed=f.removed) if f.stage == "C"
                 else f"{f.text(lang)} {f.after}" for f in res.funnel if f.removed > 0 or f.stage == "C"]
        lines.append(t("funnel_prefix", lang) + " → ".join(steps))
        if res.relax_options:
            lines.append(t("relax_offer", lang, n=res.candidates) +
                         i18n.semi([t("relax_item", lang, label=self._relax_label(o), added=o["added"])
                                    for o in res.relax_options], lang))
        lines.append(t("recs_head", lang, n=res.candidates, k=len(res.recommendations)))
        for r in res.recommendations:
            L = self.session.listings[r.listing_id]
            tag = t("rec_new", lang) if prev and r.listing_id not in prev else ""
            lines.append(t("rec_line", lang, rank=r.rank, name=self._name(r.listing_id), tag=tag, rent=L.rent_sgd or '?',
                           score=r.score.total))
            lines += [f"  + {x.text}" for x in r.reasons]
            lines += [f"  ! {x.text}" for x in r.caveats]
        lines.append(t("recs_footer", lang))
        return "\n".join(lines)

    def _results_data(self, res: SearchResult, prev: list[str]) -> dict:
        lang = self.lang
        ev = self.session.ev
        cards = []
        for r in res.recommendations:
            L = self.session.listings[r.listing_id]
            route = ev.value(r.listing_id, "route") or {}
            steps = (route.get("steps_en") or route.get("steps", [])) if i18n.is_en(lang) else route.get("steps", [])
            cards.append({"rank": r.rank, "listing_id": r.listing_id, "name": self._name(r.listing_id), "url": L.url,
                          "rent": L.rent_sgd, "size": L.size_sqft, "built": L.built_year, "type": L.property_type,
                          "lat": L.latlng.lat if L.latlng else None, "lng": L.latlng.lng if L.latlng else None,
                          "score": r.score.total,
                          "source": L.source, "address": L.address, "district": L.district,
                          "furnishing": L.furnishing_text, "available": L.available_text,
                          "walk": ev.value(r.listing_id, "walk_mrt_min"),
                          "mrt": (ev.value(r.listing_id, "nearest_mrt") or {}).get("name"),
                          "pet": ev.value(r.listing_id, "pet_policy"), "unit_kind": ev.value(r.listing_id, "unit_kind"),
                          "fare": route.get("fare"), "transfers": route.get("transfers"),
                          "parts": [part_payload(p, lang) for p in r.score.parts],
                          "reasons": [x.model_dump() for x in r.reasons], "caveats": [x.model_dump() for x in r.caveats],
                          "flags": r.flags, "questions": r.open_questions, "grounding": r.grounding,
                          "commute": ev.value(r.listing_id, "commute_min"), "route_steps": steps,
                          "route_method": route.get("method"), "new": bool(prev) and r.listing_id not in prev,
                          "evidence": [evidence_payload(e, lang) for e in ev.by_listing.get(r.listing_id, {}).values()]})
        return {"cards": cards, "candidates": res.candidates, "degraded": res.degraded,
                "funnel": [{"stage": f.stage, "label": f.text(lang), "before": f.before, "after": f.after}
                           for f in res.funnel],
                "relax": [{k: (self._relax_label(o) if k == "label" else v) for k, v in o.items()
                           if k not in ("requirement", "label_en")} for o in res.relax_options],
                "approval_id": res.approval.approval_id if res.approval else None,
                "anchor": self.req.anchor.model_dump() if self.req and self.req.anchor else None,
                "llm": getattr(self.session, "llm_stats", {})}
