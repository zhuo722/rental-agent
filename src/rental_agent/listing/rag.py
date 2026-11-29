"""Agentic RAG for lease questions.

The loop (bounded, every step traced):
  1. rules first: if the deterministic rule table covers the question, use it;
  2. plan: the LLM writes 1–3 English search queries (the corpus is English);
  3. retrieve: BM25 over heading-sized chunks;
  4. grade: the LLM marks which chunks actually answer the question;
  5. if not enough, rewrite the queries once and retrieve again;
  6. answer with [n] citations to rules / chunks, or abstain ("not found") with who to ask.
Money is computed by the calculators in lease_rules, never by the LLM.
An ADK LlmAgent version that calls the same functions as tools lives in rental_agent.adk_app.
lang="en" answers in English: English rule statements and calculator text, an English answer prompt
and English abstain / disclaimer text. Planning, retrieval and grading are language-agnostic and
shared (same prompts, same cache entries) by both languages.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

from pydantic import BaseModel, Field
from rank_bm25 import BM25Okapi

from rental_agent import llm
from rental_agent.config import CORPUS_DIR
from rental_agent.listing import lease_rules
from rental_agent.observability import trace

DISCLAIMER = "（以上不构成法律意见，以官方页面和你的租约为准。）"
DISCLAIMER_EN = " (This is not legal advice; the official pages and your tenancy agreement prevail.)"


@dataclass
class Chunk:
    chunk_id: str
    doc_id: str
    title: str
    heading: str
    text: str
    source_url: str
    keywords: str


def _tok(s: str) -> list[str]:
    return re.findall(r"[a-z0-9]+|[一-鿿]", s.lower())


@lru_cache(maxsize=1)
def load_chunks() -> tuple[list[Chunk], BM25Okapi | None]:
    chunks: list[Chunk] = []
    for path in sorted(CORPUS_DIR.glob("*.md")):
        raw = path.read_text(encoding="utf-8")
        meta, body = {}, raw
        if raw.startswith("---"):
            head, body = raw[3:].split("---", 1)
            for line in head.strip().splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    meta[k.strip()] = v.strip()
        doc_id = meta.get("id", path.stem)
        sections = re.split(r"(?m)^## ", body)
        for i, sec in enumerate(s for s in sections if s.strip()):
            heading, _, text = sec.partition("\n")
            chunks.append(Chunk(f"{doc_id}#{i + 1}", doc_id, meta.get("title", doc_id), heading.strip(),
                                text.strip(), meta.get("source_url", ""),
                                meta.get("keywords_zh", "") + " " + meta.get("summary_zh", "")))
    if not chunks:
        return [], None
    bm = BM25Okapi([_tok(f"{c.title} {c.heading} {c.text} {c.keywords}") for c in chunks])
    return chunks, bm


def doc_meta(doc_id: str) -> tuple[str, str]:
    """(title, source_url) of a corpus document, for citing rules and calculators that come from it."""
    for c in load_chunks()[0]:
        if c.doc_id == doc_id:
            return c.title, c.source_url
    return doc_id, ""


def search(query: str, k: int = 4) -> list[Chunk]:
    chunks, bm = load_chunks()
    if not bm:
        return []
    scores = bm.get_scores(_tok(query))
    ranked = sorted(zip(scores, chunks), key=lambda t: -t[0])
    return [c for s, c in ranked[:k] if s > 0]


class Plan(BaseModel):
    queries: list[str] = Field(default_factory=list)


class Grade(BaseModel):
    relevant_ids: list[str] = Field(default_factory=list)
    enough: bool = False
    missing: str = ""


class Cited(BaseModel):
    text: str
    cite: list[int] = Field(default_factory=list)


class Answer(BaseModel):
    sentences: list[Cited] = Field(default_factory=list)
    abstain: bool = False
    ask_who: str = ""


PLAN_SYS = "Write 1-3 short English search queries for a Singapore tenancy knowledge base. JSON only."
GRADE_SYS = ("You check retrieved passages for a tenancy question. relevant_ids = passages that state facts needed "
             "for the answer. enough = true only if those passages fully answer it. JSON only.")
ANSWER_SYS = """Answer a Singapore tenancy question in Chinese using ONLY the numbered sources.
Every sentence lists the source numbers it relies on in "cite". Do not add facts that are not in the sources.
Do not compute money yourself — if a "calculation" source is given, use its numbers.
If the sources do not answer the question, set abstain=true and say in ask_who whom to ask (中介 / HDB / CEA / IRAS / 律师)."""
ANSWER_SYS_EN = """Answer a Singapore tenancy question in English using ONLY the numbered sources.
Every sentence lists the source numbers it relies on in "cite". Do not add facts that are not in the sources.
Do not compute money yourself — if a "calculation" source is given, use its numbers.
If the sources do not answer the question, set abstain=true and say in ask_who whom to ask (the agent / HDB / CEA /
IRAS / a lawyer). Write every sentence and ask_who in English."""


def answer(question: str, listing_context: str = "", lang: str = "zh") -> dict:
    """{'answer_md', 'citations', 'rule_hits', 'abstained', 'steps'}"""
    en = lang == "en"
    disclaimer = DISCLAIMER_EN if en else DISCLAIMER
    steps = []
    with trace.span("listing_agent", "agent_call", "answer_lease_question") as span:
        rules = lease_rules.match(question)
        steps.append({"step": "rules", "hits": [r.rule_id for r in rules]})
        sources: list[dict] = [{"kind": "rule", "ref": f"rule:{r.rule_id}", "text": r.text(lang), "doc": r.doc_id,
                                "title": (f"{doc_meta(r.doc_id)[0]} (rule {r.rule_id})" if en else
                                          f"{doc_meta(r.doc_id)[0]}（规则 {r.rule_id}）"), "url": doc_meta(r.doc_id)[1]}
                               for r in rules]
        rent, months = lease_rules.extract_money_question(question)
        if rent and months and re.search(r"印花税|stamp", question, re.I):
            calc = lease_rules.calc_stamp_duty(rent, months)
            title, url = doc_meta("iras-stamp-duty-lease")
            sources.append({"kind": "calculation", "ref": "calc:stamp_duty", "text": lease_rules.describe(calc, lang),
                            "doc": "iras-stamp-duty-lease",
                            "title": f"Stamp duty calculator (per {title})" if en else f"印花税计算器（按 {title}）",
                            "url": url})
            steps.append({"step": "calculator", "result": calc if not en else
                          dict(calc, note=lease_rules.NOTE_EN.get(calc.get("note", ""), calc.get("note", "")))})
        elif rent and months and re.search(r"押金|deposit", question, re.I):
            calc = lease_rules.calc_deposit(rent, months)
            title, url = doc_meta("ta-security-deposit")
            sources.append({"kind": "calculation", "ref": "calc:deposit", "text": lease_rules.describe(calc, lang),
                            "doc": "ta-security-deposit",
                            "title": f"Deposit calculator (per {title})" if en else f"押金计算器（按 {title}）",
                            "url": url})
            steps.append({"step": "calculator", "result": calc if not en else
                          dict(calc, note=lease_rules.NOTE_EN.get(calc.get("note", ""), calc.get("note", "")))})
        try:
            queries = llm.generate("rag_plan:v1", PLAN_SYS, f"Question: {question}\n{listing_context}", Plan).parsed.queries[:3]
        except llm.LLMUnavailable:
            queries = [question]
        retrieved: dict[str, Chunk] = {}
        for attempt in range(2):
            for q in queries:
                for c in search(q):
                    retrieved.setdefault(c.chunk_id, c)
            steps.append({"step": f"retrieve#{attempt + 1}", "queries": queries, "chunks": list(retrieved)})
            if not retrieved:
                break
            listing = "\n".join(f"[{cid}] ({c.title} / {c.heading}) {c.text[:700]}" for cid, c in retrieved.items())
            try:
                g = llm.generate("rag_grade:v1", GRADE_SYS, f"Question: {question}\n\nPassages:\n{listing}", Grade).parsed
            except llm.LLMUnavailable:
                g = Grade(relevant_ids=list(retrieved)[:3], enough=True)
            keep = [cid for cid in g.relevant_ids if cid in retrieved]
            steps.append({"step": f"grade#{attempt + 1}", "relevant": keep, "enough": g.enough, "missing": g.missing})
            if g.enough or attempt == 1:
                retrieved = {cid: retrieved[cid] for cid in keep} or retrieved
                break
            try:          # rewrite once, using what the grader said was missing
                queries = llm.generate("rag_rewrite:v1", PLAN_SYS,
                                       f"Question: {question}\nStill missing: {g.missing}\nPrevious queries: {queries}",
                                       Plan).parsed.queries[:3]
            except llm.LLMUnavailable:
                break
        for c in retrieved.values():
            sources.append({"kind": "corpus", "ref": f"doc:{c.chunk_id}", "text": c.text[:900], "doc": c.doc_id,
                            "url": c.source_url, "title": f"{c.title} — {c.heading}"})
        numbered = "\n".join(f"[{i}] ({s['kind']}) {s['text']}" for i, s in enumerate(sources, 1))
        if not sources:
            span.set(output="abstain: no sources")
            nothing = ("I couldn't find anything in my sources that answers this. It's best to ask the agent or the "
                       "relevant authority directly." if en else "资料里没有找到能回答这个问题的内容，建议直接问中介或相关部门。")
            return {"answer_md": nothing + disclaimer,
                    "citations": [], "rule_hits": [], "abstained": True, "steps": steps}
        task, system = ("rag_answer:en:v1", ANSWER_SYS_EN) if en else ("rag_answer:v1", ANSWER_SYS)
        try:
            a = llm.generate(task, system, f"Question: {question}\n{listing_context}\n\nSources:\n{numbered}",
                             Answer).parsed
        except llm.LLMUnavailable:
            a = Answer(sentences=[Cited(text=s["text"], cite=[i]) for i, s in enumerate(sources[:2], 1)])
        valid = [s for s in a.sentences if s.cite and all(1 <= n <= len(sources) for n in s.cite)]
        dropped = len(a.sentences) - len(valid)
        steps.append({"step": "answer", "sentences": len(a.sentences), "dropped_uncited": dropped, "abstain": a.abstain})
        if a.abstain or not valid:
            if en:
                text = "I couldn't find a definite answer in my sources." + \
                       (f" It's best to ask {a.ask_who}." if a.ask_who else "") + disclaimer
            else:
                text = "资料里没有找到确切答案。" + (f"建议问{a.ask_who}。" if a.ask_who else "") + DISCLAIMER
            span.set(output="abstain")
            return {"answer_md": text, "citations": [], "rule_hits": [r.rule_id for r in rules], "abstained": True,
                    "steps": steps}
        used = sorted({n for s in valid for n in s.cite})
        sep = " " if en else ""
        body = sep.join(f"{s.text}" + "".join(f"[{n}]" for n in s.cite) for s in valid)
        cites = [{"n": n, "ref": sources[n - 1]["ref"], "doc": sources[n - 1]["doc"],
                  "title": sources[n - 1].get("title") or sources[n - 1]["doc"],
                  "url": sources[n - 1].get("url", ""), "quote": sources[n - 1]["text"][:200]} for n in used]
        span.set(output=f"{len(valid)} sentences, {len(used)} sources")
        return {"answer_md": body + disclaimer, "citations": cites, "rule_hits": [r.rule_id for r in rules],
                "abstained": False, "steps": steps}
