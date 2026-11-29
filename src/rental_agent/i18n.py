"""Reply language: Chinese (zh, the default) or English (en).

Rules:
  * "zh" is the default and any unknown value falls back to it (norm()).
  * The zh strings here are the original replies, unchanged character for character.
  * Facts are produced once in both languages (Evidence.display / display_en, FunnelStep.label /
    label_en, ScorePart.why / why_en, relaxation "label" / "label_en"); the language is only chosen
    when a reply is rendered, so switching language never needs a new search.
  * LLM prompts change only for en (an English instruction or prompt is used), so every cached zh
    call keeps hitting the cache. Intent classification and requirement extraction are
    language-agnostic and identical in both languages.
This module imports nothing from the package, so any module can use it.
"""
from __future__ import annotations

LANGS = ("zh", "en")
DEFAULT = "zh"


def norm(lang) -> str:
    """'en', 'EN', 'en-US' -> 'en'; None, '', 'fr', anything else -> 'zh'."""
    if not lang:
        return DEFAULT
    code = str(lang).strip().lower().replace("_", "-").split("-")[0]
    return code if code in LANGS else DEFAULT


def is_en(lang) -> bool:
    return norm(lang) == "en"


def pick(lang, zh, en):
    """The zh or en variant of anything (string, list, dict)."""
    return en if is_en(lang) else zh


# Area / place names stored in Chinese inside the requirement (the Geylang rule is named 芽笼).
PLACE_EN = {"芽笼": "Geylang"}


def place(name: str | None, lang) -> str | None:
    return PLACE_EN.get(name, name) if (name and is_en(lang)) else name


def join(items, lang) -> str:
    """Lists inside a sentence: 、 in Chinese, comma in English."""
    return pick(lang, "、", ", ").join(items)


def semi(items, lang) -> str:
    """Clauses: ； in Chinese, semicolon in English."""
    return pick(lang, "；", "; ").join(items)


# key -> (zh, en). Templates use str.format fields; zh entries are the original texts.
M: dict[str, tuple[str, str]] = {
    # ---------------------------------------------------------------- general
    "help": (
        "我可以帮你：按通勤、预算、房型、宠物等条件找房；解释推荐理由；回答租约问题（押金、印花税、外交条款等）；"
        "起草看房消息并在你批准后发出。试试：“我在 Raffles Place 上班，找 1 房 1 卫整租，预算 2,500 左右、最多 2,800，"
        "1 月初入住，不要 dual key”。",
        "I can help you: find a place by commute, budget, unit type, pets and more; explain why I recommend each "
        "listing; answer tenancy questions (deposit, stamp duty, diplomatic clause, ...); and draft viewing requests "
        "that go out only after you approve them. Try: “I work at Raffles Place, looking for a whole 1-bedroom unit, "
        "around 2,500 and max 2,800, moving in early January, no dual key”."),
    "clarify_intent": ("我不太确定你的意思：是想{step}吗？可以换个说法再说一次。",
                       "I'm not sure what you mean. Did you want me to: {step}? Could you say it another way?"),
    "place_problem_tail": ("。能换个说法，或者给一个楼名、地铁站或邮编吗？",
                           ". Could you put it another way, or give a building name, MRT station or postal code?"),
    "problem_place": ("没找到“{name}”这个地点", "I couldn't find the place “{name}”"),
    "problem_move_in": ("入住时间没看懂", "I couldn't understand the move-in date"),
    "missing": ("还缺：{fields}。", "Still missing: {fields}."),
    # ---------------------------------------------------------------- results
    "learned_prefix": ("已按你的说法调整偏好：", "Adjusted your preferences as you said: "),
    "funnel_prefix": ("筛选过程：", "Filtering: "),
    "funnel_llm_step": ("{label}：复核 {before} 套，排除 {removed} 套", "{label}: re-checked {before}, excluded {removed}"),
    "relax_offer": ("只找到 {n} 套。可以这样放宽：", "Only {n} found. You could relax: "),
    "relax_item": ("{label}（多 {added} 套）", "{label} (+{added} listings)"),
    "recs_head": ("\n推荐（共 {n} 套符合条件，下面是前 {k} 套）：",
                  "\nRecommendations ({n} listings match; here are the top {k}):"),
    "rec_line": ("\n**{rank}. {name}**{tag}  ${rent}  · {score} 分", "\n**{rank}. {name}**{tag}  ${rent}  · {score} pts"),
    "rec_new": ("（新）", " (new)"),
    "recs_footer": ("\n请选择保留哪些：例如“保留 1 3，排除 2 太旧”。这是第一个审批点，你保留的房源才会进入联系环节。",
                    "\nPlease choose which to keep, e.g. “keep 1 3, exclude 2 too old”. This is the first approval "
                    "step: only the listings you keep go on to the contact step."),
    "relax_none": ("没有这个放宽选项。", "There's no such relaxation option."),
    "relax_applied": ("按你选的放宽了：{label}。\n", "Relaxed as you chose: {label}.\n"),
    # ---------------------------------------------------------------- approval 1
    "kept": ("已记录：保留 {n} 套（{names}）。", "Noted: keeping {n} listing(s) ({names})."),
    "none": ("无", "none"),
    "learned_head": ("\n我从你的选择里学到：\n", "\nWhat I learned from your choices:\n"),
    "offer_contact": ("\n要我给保留的房源起草看房消息吗？说“联系保留的房源”就行，发出前每一条都会先给你批准。",
                      "\nShall I draft viewing requests for the kept listings? Just say “Contact the kept listings”; "
                      "every message is shown to you for approval before it goes out."),
    "hard_set": ("已把 {names} 设成红线，以后不会自动放宽。", "Set {names} as red lines; they will never be relaxed automatically."),
    # ---------------------------------------------------------------- approval 2
    "no_results": ("还没有候选房源。先告诉我你的找房条件吧。", "There are no candidate listings yet. Tell me what you're looking for first."),
    "contact_which": ("要联系哪几套？可以说“联系第 1、3 套”，或者先在候选清单里选“保留”。",
                      "Which listings should I contact? You can say “contact #1 and #3”, or first mark some as "
                      "“keep” in the shortlist."),
    "drafts_head": ("起草了 {n} 条看房消息。每条都要你批准才会发出（发到模拟发件箱）：",
                    "Drafted {n} viewing request(s). Each one goes out only after you approve it (to the mock outbox):"),
    "draft_item": ("\n**{n}. {name}** → {who}（{addr}）\n```\n{body}\n```",
                   "\n**{n}. {name}** → {who} ({addr})\n```\n{body}\n```"),
    "drafts_blocked": ("⚠️ 外发护栏拦下了：", "⚠️ The outbound guardrail blocked: "),
    "drafts_howto": ("回复“批准 1”“全部发送”“修改 1: 新正文”或“拒绝 2”。",
                     "Reply “approve 1”, “send all”, “edit 1: new text” or “reject 2”."),
    "send_already": ("第 {n} 条已经处理过（{status}）。", "Message {n} was already handled ({status})."),
    "send_rejected": ("第 {n} 条不发了。", "Message {n} won't be sent."),
    "send_empty": ("第 {n} 条的新内容是空的，没有改。", "The new text for message {n} is empty; nothing changed."),
    "send_edit_blocked": ("改过的第 {n} 条被外发护栏拦下：{detail}。原消息没动，请再改一下。",
                          "The edited message {n} was blocked by the outbound guardrail: {detail}. The original is "
                          "unchanged; please edit it again."),
    "send_edited": ("第 {n} 条已改好，内容变了所以需要重新批准：回复“批准 {n}”。",
                    "Message {n} is updated. The text changed, so it needs your approval again: reply “approve {n}”."),
    "send_blocked": ("第 {n} 条被外发护栏拦下，不能发送：{detail}。可以先修改。",
                     "Message {n} was blocked by the outbound guardrail and can't be sent: {detail}. You can edit it first."),
    "send_sent": ("第 {n} 条已发出（模拟发件箱，回执 {receipt}）。", "Message {n} sent (mock outbox, receipt {receipt})."),
    "send_failed": ("第 {n} 条没有发出：{error}。", "Message {n} was not sent: {error}."),
    "send_nothing": ("没有可以处理的消息。", "There are no messages to handle."),
    # ---------------------------------------------------------------- questions & feedback
    "lq_which": ("你问的是哪一套？可以说“第 2 套”或者楼名。", "Which listing do you mean? You can say “#2” or the building name."),
    "lq_head": ("**{name}**：", "**{name}**:"),
    "lq_line": ("- {display}（来源：{src}）", "- {display} (source: {src})"),
    "lq_unknown": ("这些原帖没写，联系中介时我会一起问。",
                   "The listing doesn't say; I'll ask about these when contacting the agent."),
    "src_quote": ("原帖原文：“{quote}”", "listing text: “{quote}”"),
    "src_listing_text": ("原帖", "the listing"),
    "src_listing_field": ("房源网站字段", "listing site field"),
    "src_computed": ("计算/估算", "computed / estimated"),
    "src_api": ("OneMap", "OneMap"),
    "src_dataset": ("公开数据集", "public dataset"),
    "sources_head": ("\n\n来源：\n", "\n\nSources:\n"),
    "noted": ("记下了。", "Noted."),
    "correction_example": ("\n这条纠正会作为例子，帮房源审查以后判断类似的描述。",
                           "\nThis correction will be kept as an example to help the listing review judge similar "
                           "descriptions."),
    # ---------------------------------------------------------------- commands
    "reset": ("已重新开始（记住的偏好还在，可以用 /profile 查看）。",
              "Started over (your saved preferences are kept; see them with /profile)."),
    "profile_head": ("偏好记忆 v{version}：权重 ", "Preference memory v{version}: weights "),
    "profile_undone": ("（已撤销）", " (undone)"),
    "profile_item": ("- v{version}{undone}：", "- v{version}{undone}: "),
    "undo": ("已撤销最近一次偏好变更。", "Undid the most recent preference change."),
    "trace_count": ("这次会话已有 {n} 条 trace。", "This session has {n} trace events so far."),
    # ---------------------------------------------------------------- clarification
    "clarify_title": ("还差 {n} 项：", "I still need {n} thing(s):"),
    "clarify_note": ("其他按默认处理：{items}（随时可以改）。", "Everything else uses defaults: {items} (you can change them any time)."),
    "default_commute": ("通勤不设上限，只影响排序", "no commute limit, it only affects the ranking"),
    "default_types": ("房型不限", "any property type"),
    "q_anchor": ("在哪里上班或上学？", "Where do you work or study?"),
    "q_anchor_hint": ("（用来算通勤）", " (used to compute the commute)"),
    "q_budget": ("月租上限是多少？", "What's your maximum monthly rent?"),
    "q_unit": ("要整套还是单间？", "Whole unit or a room?"),
    "q_unit_confirm": ("我理解为要整套出租，对吗？", "I take it you want the whole unit, right?"),
    "q_move_in": ("最早、最晚什么时候入住？", "When do you want to move in (earliest / latest)?"),
    "opt_free": ("自己填", "Other"),
    # ---------------------------------------------------------------- "what are you doing?": the current search
    "st_head": ("我现在是按这些条件在找：", "Here is what I'm searching with right now: "),
    "st_anchor": ("通勤算到 {name}（当作你上班或上学的地方）", "commute to {name} (taken as where you work or study)"),
    "st_live": ("房子只在 {names}", "homes only in {names}"),
    "st_exclude": ("排除 {names}", "not in {names}"),
    "st_budget": ("月租最多 ${b}", "rent at most ${b}"),
    "st_budget_none": ("预算不设上限", "no budget cap"),
    "st_whole": ("整套", "whole unit"),
    "st_room": ("单间也行", "a room is fine"),
    "st_move": ("{a} 到 {b} 入住", "move in {a}–{b}"),
    "st_commute": ("通勤不超过 {n} 分钟", "commute at most {n} min"),
    "st_no_dk": ("不要 dual key", "no dual key"),
    "st_tail": ("。哪里理解错了直接告诉我，比如“我是想住在那边，不是在那上班”。",
                ". If I got something wrong, just tell me, e.g. “I want to live there, I don't work there”."),
}


def t(key: str, lang=DEFAULT, **kw) -> str:
    zh, en = M[key]
    s = en if is_en(lang) else zh
    return s.format(**kw) if kw else s
