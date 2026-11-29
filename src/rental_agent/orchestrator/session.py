"""One user session: search -> approval 1 -> drafts -> approval 2 -> send.

This is the deterministic backbone of the orchestrator. The LLM steps (intent
classification, requirement extraction, LLM listing review, worded reasons) plug
into it but never control the order of steps or the approvals.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from rental_agent.config import SNAPSHOT_DATE
from rental_agent.contracts import (AgentRequest, ApprovalEvent, ApprovalItem, ApprovalRequest, FeedbackEvent,
                                    Listing, MessageDraft, Recommendation, UserRequirement, new_id, payload_sha256)
from rental_agent.data.snapshot import load_snapshot
from rental_agent.geo.agent import compute_geo
from rental_agent.listing.agent import review_listings
from rental_agent.observability import trace
from rental_agent.orchestrator import prefilter, relax
from rental_agent.orchestrator.approval import ApprovalStore
from rental_agent.orchestrator.evidence_store import EvidenceStore
from rental_agent.orchestrator.explain import fallback_reasons
from rental_agent.orchestrator.scoring import DEFAULT_WEIGHTS, ScoringContext, rank, score_listing
from rental_agent.outreach import outbox
from rental_agent.outreach.draft import DEMO_PERSONA, demo_recipient, draft_for


def _onemap_provider():
    """OneMap routing when an account is configured (or responses are cached for replay)."""
    from rental_agent.config import env
    if env("ONEMAP_EMAIL") or env("LLM_MODE", "live") == "replay":
        from rental_agent.geo import onemap
        return onemap.route_provider
    return None


LLM_POOL = 60          # best-ranked candidates considered for the LLM pass
LLM_REVIEW_N = 20      # of those, how many with description text the LLM reads


@dataclass
class SearchResult:
    funnel: list[prefilter.FunnelStep]
    candidates: int
    recommendations: list[Recommendation]
    relax_options: list[dict] = field(default_factory=list)
    approval: ApprovalRequest | None = None
    degraded: bool = False


def scoring_context(req: UserRequirement, weights_version: str = "default") -> ScoringContext:
    weights = dict(DEFAULT_WEIGHTS)
    weights.update(req.weights)
    if req.budget_unlimited:
        weights["rent"] = 0                    # "budget doesn't matter": cheaper is not better
    return ScoringContext(
        move_in_earliest=req.move_in.earliest if req.move_in else SNAPSHOT_DATE,
        move_in_latest=req.move_in.latest if req.move_in else SNAPSHOT_DATE,
        budget_target=req.budget_target, budget_max=req.budget_max, has_pets=bool(req.pets), weights=weights,
        nice_needs=[(n.need_id, n.amenity_type, n.max_walk_min or 10) for n in req.needs
                    if n.supported and n.strength == "nice" and n.amenity_type],
        weights_version=weights_version)


class Session:
    def __init__(self, session_id: str | None = None, listings: list[Listing] | None = None,
                 approvals: ApprovalStore | None = None, route_provider=None, use_llm: bool | None = None):
        from rental_agent import llm
        self.use_llm = llm.available() if use_llm is None else use_llm
        self.llm_stats: dict = {}
        self.session_id = session_id or new_id("sess")
        self.listings = {l.listing_id: l for l in (listings if listings is not None else load_snapshot())}
        self.approvals = approvals or ApprovalStore()
        self.route_provider = route_provider
        self.ev = EvidenceStore()
        self.req: UserRequirement | None = None
        self.result: SearchResult | None = None
        self.drafts: dict[str, MessageDraft] = {}
        self.kept: list[str] = []
        self.feedback: list[FeedbackEvent] = []

    # ------------------------------------------------------------ evidence (both agents in parallel)
    def _listing_payload(self, req: UserRequirement, ids: list[str]) -> dict:
        return {"listing_ids": ids, "pets": [p.model_dump() for p in req.pets],
                "move_in": {"earliest": req.move_in.earliest.isoformat(),
                            "latest": req.move_in.latest.isoformat()} if req.move_in else None,
                "exclude_dual_key": req.exclude_dual_key, "budget_target": req.budget_target}

    def review_with_llm(self, req: UserRequirement, ids: list[str]) -> dict:
        """Second pass: LLM review (quotes verified) of the shortlist only — saves tokens."""
        lreq = AgentRequest(trace_id=trace.current()[1], session_id=self.session_id, agent="listing_agent",
                            task="review_listings", payload=self._listing_payload(req, ids))
        res = review_listings(lreq, self.listings, use_llm=True)
        self.ev.add_all(res.evidence)
        return res.result | {"tokens": res.usage.tokens_in}

    def gather(self, req: UserRequirement, ids: list[str]) -> bool:
        trace_id = trace.current()[1]
        lreq = AgentRequest(trace_id=trace_id, session_id=self.session_id, agent="listing_agent",
                            task="review_listings", payload={
                                "listing_ids": ids, "pets": [p.model_dump() for p in req.pets],
                                "move_in": {"earliest": req.move_in.earliest.isoformat(),
                                            "latest": req.move_in.latest.isoformat()} if req.move_in else None,
                                "exclude_dual_key": req.exclude_dual_key, "budget_target": req.budget_target})
        greq = AgentRequest(trace_id=trace_id, session_id=self.session_id, agent="geo_agent", task="compute_geo",
                            payload={"listing_ids": ids, "anchor": req.anchor.model_dump(),
                                     "needs": [n.model_dump() for n in req.needs],
                                     "areas": [a.model_dump() for a in req.areas]})
        with ThreadPoolExecutor(max_workers=2) as pool:      # trace.bind keeps session/turn/span nesting
            f1 = pool.submit(trace.bind(review_listings), lreq, self.listings)
            f2 = pool.submit(trace.bind(compute_geo), greq, self.listings, self.route_provider)
            lres, gres = f1.result(), f2.result()
        self.ev.add_all(lres.evidence)
        self.ev.add_all(gres.evidence)
        return gres.degraded

    # ------------------------------------------------------------ search
    def search(self, req: UserRequirement, top_n: int = 10, lang: str = "zh") -> SearchResult:
        """lang only decides the language of the recommendation reasons (worded once, at search time);
        funnel labels and evidence carry both languages."""
        missing = req.missing_required()
        if missing:
            raise ValueError(f"missing required fields: {missing}")
        self.req = req
        with trace.span("orchestrator", "step", "search") as s:
            with_coords = [i for i, l in self.listings.items() if l.latlng is not None]
            with trace.span("orchestrator", "step", "gather_evidence", n=len(with_coords)):
                degraded = self.gather(req, with_coords)
            with trace.span("orchestrator", "step", "prefilter") as sp:
                ids, flags, funnel = prefilter.run(self.listings, self.ev, req)
                sp.set(output=" → ".join(f"{f.label}:{f.after}" for f in funnel))
            options = []
            if len(ids) < relax.K_MIN:
                with trace.span("orchestrator", "step", "relax_options"):
                    options = relax.options(self.listings, self.ev, req, len(ids))
            ctx = scoring_context(req)

            def ranked(cands, n):
                scored = []
                for i in cands:
                    facts = self.ev.facts(i, req)
                    scored.append((score_listing(i, facts, ctx), facts, self.listings[i].building))
                return rank(scored, top_n=n)
            self.llm_stats = {}
            if self.use_llm and ids:
                # Second pass: the LLM reads only the best-ranked listings that actually have text.
                pool = ranked(ids, LLM_POOL)
                shortlist = [sb.listing_id for sb in pool if self.listings[sb.listing_id].description][:LLM_REVIEW_N]
                with trace.span("orchestrator", "step", "llm_review_shortlist", n=len(shortlist)) as sl:
                    self.llm_stats = self.review_with_llm(req, shortlist)
                    before = set(ids)
                    ids, flags, _ = prefilter.run(self.listings, self.ev, req)
                    still = [i for i in shortlist if i in set(ids)]
                    funnel.append(prefilter.FunnelStep("C", "LLM 复核原文后排除", len(shortlist), len(still),
                                                       [i for i in shortlist if i not in set(ids)][:5],
                                                       label_en="Excluded after the LLM re-read the listing text"))
                    sl.set(output=str(self.llm_stats), removed=len(before - set(ids)))
            provider = self.route_provider or _onemap_provider()
            if provider and ids:
                # Real public-transport routes (OneMap) for the best candidates; estimates stay for the rest.
                pool = [sb.listing_id for sb in ranked(ids, top_n * 2)]
                with trace.span("orchestrator", "step", "real_routes", n=len(pool)) as sr:
                    greq = AgentRequest(trace_id=trace.current()[1], session_id=self.session_id, agent="geo_agent",
                                        task="compute_geo", payload={"listing_ids": pool, "anchor": req.anchor.model_dump(),
                                                                     "needs": [n.model_dump() for n in req.needs],
                                                                     "areas": [a.model_dump() for a in req.areas]})
                    gres = compute_geo(greq, self.listings, provider)
                    self.ev.add_all(gres.evidence)
                    degraded = degraded or gres.degraded
                    ids, flags, _ = prefilter.run(self.listings, self.ev, req)
                    sr.set(output=f"onemap ok {len(pool) - gres.result['fallback_count']}/{len(pool)}")
            top = ranked(ids, top_n)
            with trace.span("orchestrator", "step", "explain", n=len(top), llm=self.use_llm):
                if self.use_llm:
                    from rental_agent.orchestrator.explain_llm import explain
                    with ThreadPoolExecutor(max_workers=4) as pool:
                        texts = list(pool.map(trace.bind(
                            lambda sb: explain(sb, self.ev, flags.get(sb.listing_id, []), req, lang)), top))
                else:
                    texts = [(*fallback_reasons(sb, self.ev, flags.get(sb.listing_id, []), lang=lang),
                              "fallback_template") for sb in top]
            recs = []
            for n, (sb, (reasons, caveats, grounding)) in enumerate(zip(top, texts), 1):
                qids = [e.value for e in self.ev.all_for(sb.listing_id, "open_question")]
                recs.append(Recommendation(listing_id=sb.listing_id, rank=n, score=sb, reasons=reasons,
                                           caveats=caveats, flags=flags.get(sb.listing_id, []), open_questions=qids,
                                           grounding=grounding))
            approval = None
            if recs:
                approval = self.approvals.create(
                    self.session_id, trace.current()[1], "shortlist",
                    [ApprovalItem(item_id=r.listing_id, display={"rank": r.rank, "total": r.score.total})
                     for r in recs])
                trace.event("orchestrator", "approval_request", "shortlist", approval_id=approval.approval_id,
                            items=len(recs))
            s.set(output=f"{len(ids)} candidates, top {len(recs)}")
        self.result = SearchResult(funnel, len(ids), recs, options, approval, degraded)
        return self.result

    # ------------------------------------------------------------ approval 1
    def decide_shortlist(self, decisions: list[dict]) -> list[FeedbackEvent]:
        """decisions: [{'listing_id', 'decision': keep|exclude|skip, 'reason_code'?, 'reason_text'?}]"""
        assert self.result and self.result.approval, "search first"
        appr = self.result.approval
        by_id = {r.listing_id: r for r in self.result.recommendations}
        events = []
        for d in decisions:
            ev = self.approvals.decide(ApprovalEvent(approval_id=appr.approval_id, item_id=d["listing_id"],
                                                     decision=d["decision"], reason_code=d.get("reason_code"),
                                                     reason_text=d.get("reason_text"), channel=d.get("channel", "ui")))
            trace.event("user", "approval_event", "shortlist", item=d["listing_id"], decision=d["decision"],
                        reason=d.get("reason_code"))
            if d["decision"] == "keep" and d["listing_id"] not in self.kept:
                self.kept.append(d["listing_id"])
            if d["decision"] in ("keep", "exclude"):
                events.append(FeedbackEvent(session_id=self.session_id, listing_id=d["listing_id"], kind=d["decision"],
                                            reason_code=d.get("reason_code"), text=d.get("reason_text"),
                                            score_snapshot=by_id[d["listing_id"]].score if d["listing_id"] in by_id else None))
        self.feedback.extend(events)
        return events

    # ------------------------------------------------------------ drafts + approval 2
    def draft_messages(self, listing_ids: list[str] | None = None) -> ApprovalRequest:
        ids = listing_ids or self.kept
        not_kept = [i for i in ids if i not in self.kept]
        if not_kept:
            raise ValueError(f"only listings kept in approval 1 can be contacted: {not_kept}")
        items = []
        for n, lid in enumerate(ids, 1):
            qids = [e.value for e in self.ev.all_for(lid, "open_question")]
            d = draft_for(self.listings[lid], qids, self.req, DEMO_PERSONA, demo_recipient(self.listings[lid], n))
            self.drafts[d.draft_id] = d
            items.append(ApprovalItem(item_id=d.draft_id, payload_sha256=d.payload_sha256,
                                      display={"listing_id": lid, "to": d.recipient.model_dump(), "body": d.body}))
        req = self.approvals.create(self.session_id, trace.current()[1], "send_message", items)
        trace.event("orchestrator", "approval_request", "send_message", approval_id=req.approval_id, items=len(items))
        return req

    def decide_send(self, approval_id: str, draft_id: str, decision: str, edited_body: str | None = None):
        ev = self.approvals.decide(ApprovalEvent(approval_id=approval_id, item_id=draft_id, decision=decision,
                                                 edited_body=edited_body))
        trace.event("user", "approval_event", "send_message", item=draft_id, decision=decision)
        if decision == "edit" and edited_body:
            old = self.drafts[draft_id]
            new = old.model_copy(update={"draft_id": new_id("drf"), "body": edited_body})
            new.payload_sha256 = payload_sha256(new.recipient, new.body, new.attachments)
            self.drafts[new.draft_id] = new
            req = self.approvals.create(self.session_id, trace.current()[1], "send_message",
                                        [ApprovalItem(item_id=new.draft_id, payload_sha256=new.payload_sha256,
                                                      display={"listing_id": new.listing_id, "body": new.body})])
            return ev, req
        return ev, None

    def send(self, approval_id: str, draft_id: str, token: str) -> dict:
        with trace.span("orchestrator", "tool_call", "outbox_send") as s:
            res = outbox.send(self.drafts[draft_id], approval_id, token, self.approvals)
            s.set(status="ok" if res["sent"] else "blocked", output=res.get("error") or res.get("receipt_id"))
        return res
