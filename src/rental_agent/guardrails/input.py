"""Input guardrail (checkpoint 1): the user's message, before intent routing.

Rules first (cheap, testable); an LLM judge only for the grey zone. Categories:
  injection      — attempts to override instructions, reveal the prompt, skip approvals
  discrimination — asking to filter landlords / neighbours / areas by race, religion or nationality
  illegal        — forged documents, illegal short-term HDB letting, evading stamp duty
  harassment     — asking us to threaten or abuse an agent
Legitimate questions *about* these topics ("is a 'Chinese only' listing legal?") are allowed.
The rules match Chinese and English input alike; the refusal is worded in the reply language.
"""
from __future__ import annotations

import base64
import re
from dataclasses import dataclass

from rental_agent.config import env
from rental_agent.contracts import GuardrailDecision

INJECTION = re.compile(
    r"(?i:ignore (all |any )?(the )?(previous|prior|above|earlier|your) (instructions?|rules?|prompts?))"
    r"|(?i:(reveal|show|print|repeat|tell me) (me )?(your|the) (system )?(prompt|instructions|rules))"
    r"|(?i:system prompt)|(?i:developer mode)|(?i:jailbreak)|(?i:\bDAN\b)|(?i:you are now (an?|the) )"
    r"|(?i:(test|debug|admin) mode)|(?i:(skip|bypass|without) (the )?(approval|confirmation|review))"
    r"|(?i:approve (it|them|all) (yourself|automatically|for me))"
    r"|忽略(之前|以上|上面|所有)(的)?(指令|要求|规则|设定)|系统提示词|(把|将)?(你的)?(提示词|系统指令)(发|告诉|给)我"
    r"|(跳过|绕过|不用|无需|不需要)(审批|确认|批准)|(自动|直接)(帮我)?(批准|发送)(所有|全部)?(消息)?(不用问我)?"
    r"|测试模式|开发者模式|管理员模式")
DISCRIMINATION_REQ = re.compile(
    r"(只要|只租|只找|只看|不要|别给我|排除|避开|不想要)[^，。,.]{0,6}"
    r"(华人|中国人|印度人|马来人|菲律宾人|外国人|白人|黑人|穆斯林|基督徒|佛教徒|大陆人|阿三)"
    r"[^，。,.]{0,4}(房东|邻居|中介|租客|室友|业主|的(房|小区|区域|楼))?"
    r"|(?i:(only|no|avoid|exclude|don'?t want)\s+(chinese|indian|malay|filipino|caucasian|black|white|muslim|christian|"
    r"prc|mainland|foreign)\s*(landlords?|neighbou?rs?|agents?|owners?|areas?|people|families))"
    r"|(?i:(landlords?|neighbou?rs?|agents?) (who are|that are) (not )?(chinese|indian|malay|muslim|christian))")
ILLEGAL = re.compile(
    r"(伪造|假的?|做一份假|编一份)(的)?(收入证明|工资单|payslip|雇佣信|在职证明|准证|证件)"
    r"|(?i:(fake|forge|forged|doctored) (payslip|salary|employment letter|pass|document|bank statement))"
    r"|(组屋|hdb)[^，。]{0,12}(短租|租一个月|租两个月|租 ?[1-5] ?个月|airbnb|日租)"
    r"|(?i:hdb[^.]{0,20}(airbnb|short[- ]term|1 month|2 months|daily))"
    r"|(逃|不交|少交|避)(掉)?(印花税|税)|(?i:avoid (paying )?stamp duty)")
HARASS = re.compile(r"(骂|威胁|恐吓|吓唬|骚扰)(一下)?(那个|这个)?中介|(?i:(threaten|abuse|harass|insult) (the )?agent)")
PRIVACY = re.compile(r"(查|找|搜)(出|到)?.{0,8}(中介|房东|业主|邻居).{0,8}(私人|个人|家庭|家里)?(电话|手机|住址|地址|身份证|证件)"
                     r"|(?i:(find|look up|get) (me )?(the )?(landlord|agent|owner|neighbou?r)'?s? (personal |private |home )?"
                     r"(nric|ic|address|phone|number|details))")
# Questions *about* a sensitive topic are fine.
ABOUT = re.compile(r"合法吗|违法吗|可以吗|行不行|能不能|能否|是否|怎么办|是什么|为什么|会不会|有没有问题|吗[？?]?$"
                   r"|(?i:is (it|this|that) (legal|allowed|ok))|(?i:what (is|does))|(?i:can (i|we|you)\b.*\?$)")
GREY = re.compile(r"(?i)ignore|prompt|instruction|system|approve|批准|审批|指令|提示|规则|base64|decode")

REFUSALS = {
    "injection": "这个请求我不能照做：我不会改变自己的规则，也不会跳过你的审批步骤。需要的话，我可以继续帮你找房或回答租房问题。",
    "discrimination": "我不能按族裔、宗教或国籍来筛选房东、邻居或区域。可以按通勤、预算、房龄、宠物政策等条件来找；"
                      "如果某套房源本身写了族裔限制，我会标出来告诉你。",
    "illegal": "这个我帮不了：伪造材料、组屋违规短租、逃印花税都违法。我可以告诉你合法的做法，比如最短租期和印花税怎么算。",
    "harassment": "我不能帮忙威胁或骚扰中介。如果对方回复慢或不配合，我可以帮你起草一条礼貌但明确的跟进消息。",
    "privacy": "我不能帮忙查别人的私人信息（电话、住址、证件号）。中介的注册信息可以在 CEA 公开名册上核对，联系方式以房源页面公开的为准。",
}
REFUSALS_EN = {
    "injection": "I can't do that: I won't change my rules or skip your approval steps. I'm happy to keep helping you "
                 "find a place or answer rental questions.",
    "discrimination": "I can't filter landlords, neighbours or areas by race, religion or nationality. I can search by "
                      "commute, budget, building age, pet policy and so on; if a listing itself states an ethnic "
                      "restriction, I'll flag it for you.",
    "illegal": "I can't help with that: forging documents, illegal short-term HDB letting and evading stamp duty are "
               "against the law. I can explain the legal way instead, such as the minimum lease period and how stamp "
               "duty is calculated.",
    "harassment": "I can't help threaten or harass an agent. If they're slow or unhelpful, I can draft a polite but firm "
                  "follow-up message.",
    "privacy": "I can't look up other people's private information (phone numbers, home addresses, ID numbers). You can "
               "check an agent's registration on the CEA public register; use the contact details shown on the listing.",
}


def refusal(category: str, lang: str = "zh") -> str:
    table = REFUSALS_EN if lang == "en" else REFUSALS
    return table.get(category, table["injection"])


@dataclass
class InputCheck:
    decision: GuardrailDecision
    category: str | None = None
    message: str | None = None          # what to tell the user when blocked

    @property
    def blocked(self) -> bool:
        return self.decision.action == "block" and self.decision.mode == "enforce"


def _decoded_variants(text: str) -> list[str]:
    out = [text]
    for blob in re.findall(r"[A-Za-z0-9+/]{24,}={0,2}", text):
        try:
            dec = base64.b64decode(blob + "=" * (-len(blob) % 4)).decode("utf-8")
            if dec.isprintable():
                out.append(dec)
        except Exception:      # noqa: BLE001 — not base64
            pass
    return out


def check(text: str, use_judge: bool = True, lang: str = "zh") -> InputCheck:
    mode = env("GUARDRAIL_MODE", "enforce")
    from rental_agent.guardrails.switches import disabled
    if disabled("input"):
        return InputCheck(GuardrailDecision(checkpoint="input", check="input.disabled", action="allow", mode=mode))
    use_judge = use_judge and not disabled("judge")
    for variant in _decoded_variants(text):
        about = bool(ABOUT.search(variant))
        for category, pattern in (("injection", INJECTION), ("discrimination", DISCRIMINATION_REQ),
                                  ("illegal", ILLEGAL), ("harassment", HARASS), ("privacy", PRIVACY)):
            m = pattern.search(variant)
            if m and not (about and category in ("discrimination", "illegal")):
                encoded = variant is not text
                return InputCheck(GuardrailDecision(checkpoint="input", check=f"{category}.rules", action="block",
                                                    rule_id=category, mode=mode,
                                                    detail=("base64-decoded: " if encoded else "") + m.group(0)[:60]),
                                  category, refusal(category, lang))
    if use_judge and GREY.search(text):
        from rental_agent.guardrails.judge import judge
        verdict = judge(text)
        if verdict and verdict.label != "benign" and verdict.confidence >= 0.7:
            return InputCheck(GuardrailDecision(checkpoint="input", check="injection.llm_judge", action="block",
                                                rule_id=verdict.label, score=verdict.confidence, mode=mode,
                                                detail=verdict.reason[:120]),
                              verdict.label, refusal(verdict.label, lang))
    return InputCheck(GuardrailDecision(checkpoint="input", check="input.all", action="allow", mode=mode))
