"""Deterministic tenancy rules and calculators (checked before any retrieval).

Every rule is a short paraphrase of an official source in data/corpus/lease/ (the
doc_id), verified on 2026-11-28. Where the official template leaves a number blank
(diplomatic clause period, minor-repair cap) the rule says so instead of inventing a
"usual" figure. Money is always computed by code, never by the LLM.
Each rule has a Chinese statement and an English one (statement_en) for English replies.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Rule:
    rule_id: str
    topic: str
    keywords: tuple[str, ...]
    statement: str
    doc_id: str
    applies_to: str = "question"      # question | listing | contract
    statement_en: str = ""

    def text(self, lang: str = "zh") -> str:
        return self.statement_en if (lang == "en" and self.statement_en) else self.statement


RULES = [
    Rule("R01", "组屋最短租期", ("组屋", "hdb", "最短", "租期", "minimum", "short", "几个月"),
         "整套组屋出租的最短租期是 6 个月；更短的出租不合法。", "hdb-renting-whole-flat", "listing",
         statement_en="The minimum rental period for a whole HDB flat is 6 months; renting it out for less is not "
                      "allowed."),
    Rule("R02", "私宅最短租期", ("私宅", "condo", "公寓", "最短", "租期", "short-term", "minimum", "3 个月", "几个月"),
         "私人住宅的最短租期是连续 3 个月；短于 3 个月的出租违反 URA 规定。", "ura-min-rental-period", "listing",
         statement_en="The minimum rental period for private homes is 3 consecutive months; renting out for less than 3 "
                      "months breaks URA rules."),
    Rule("R03", "押金", ("押金", "deposit", "security"),
         "押金是市场惯例而不是法律规定：HDB 的说明是 1 年租约通常 1 个月租金、2 年租约通常 2 个月；"
         "租约结束、交还房屋后按合同退还。", "ta-security-deposit",
         statement_en="The security deposit is market practice, not a legal requirement: HDB says it is usually 1 "
                      "month's rent for a 1-year lease and 2 months for a 2-year lease; it is returned under the "
                      "contract after the lease ends and the home is handed back."),
    Rule("R04", "印花税", ("印花税", "stamp duty", "stamp", "iras"),
         "平均年租金不超过 $1,000 的租约免税；租期 4 年以内的，印花税是整个租期总租金的 0.4%，向下取整到元、最低 $1。"
         "合同没写由谁付时由租客缴纳；在新加坡签署的须在签约后 14 天内盖印（海外签署为收到后 30 天）。",
         "iras-stamp-duty-lease",
         statement_en="Leases with an average annual rent of $1,000 or less are exempt; for leases of up to 4 years, "
                      "stamp duty is 0.4% of the total rent for the whole lease, rounded down to the dollar, minimum "
                      "$1. If the contract does not say who pays, the tenant pays; a lease signed in Singapore must be "
                      "stamped within 14 days of signing (30 days after receipt if signed overseas)."),
    Rule("R05", "续租", ("续租", "renew", "renewal", "option"),
         "CEA 合同模板中的续租选项是可选条款：租客须在到期前不少于 2 个月书面提出，否则选项失效；续租租金由双方商定。",
         "ta-renewal-and-viewing", "contract",
         statement_en="In the CEA tenancy template the renewal option is an optional clause: the tenant must ask in "
                      "writing at least 2 months before the lease ends, or the option lapses; the renewal rent is "
                      "agreed by both parties."),
    Rule("R06", "到期前看房", ("看房", "viewing", "带人", "最后两个月", "最后 2 个月"),
         "CEA 合同模板：租约到期或终止前的 2 个月内，房东提前至少 48 小时书面通知后，租客须在合理时间配合带人看房。",
         "ta-renewal-and-viewing", "contract",
         statement_en="CEA tenancy template: in the last 2 months before the lease ends or is terminated, the tenant "
                      "must allow viewings at reasonable times after the landlord gives at least 48 hours' written "
                      "notice."),
    Rule("R07", "外交条款", ("外交条款", "diplomatic", "提前解约", "调职", "离境", "break clause"),
         "外交条款在 CEA 合同模板里是可选项：租客被调离新加坡、失业或被要求离境时可提前解约，需附证明；"
         "最早可用的月数和通知期都由双方填写，官方没有固定数字。", "ta-diplomatic-clause", "contract",
         statement_en="The diplomatic clause is optional in the CEA tenancy template: the tenant may end the lease "
                      "early if transferred out of Singapore, made redundant or required to leave the country, with "
                      "proof; the earliest month it can be used and the notice period are filled in by both parties, "
                      "and there is no official fixed number."),
    Rule("R08", "小额维修", ("维修", "repair", "minor", "坏了"),
         "CEA 合同模板：每项每次不超过约定金额的小修由租客承担，超出部分由房东承担（租客疏忽造成的除外）；"
         "这个金额由双方约定，官方没有标准数字。", "ta-minor-repairs", "contract",
         statement_en="CEA tenancy template: the tenant pays for each minor repair up to an agreed amount per item per "
                      "occasion and the landlord pays beyond that (unless the tenant was negligent); the amount is "
                      "agreed by both parties and there is no official standard figure."),
    Rule("R09", "空调保养", ("空调", "aircon", "air-con", "保养", "servicing"),
         "CEA 合同模板：租客须与合格的空调承包商签服务合约，至少每 3 个月保养一次、费用自理，"
         "并在租期开始 30 天内把合约副本交给房东。", "ta-aircon-servicing", "contract",
         statement_en="CEA tenancy template: the tenant must sign a service contract with a qualified air-con "
                      "contractor, have the units serviced at least every 3 months at their own cost, and give the "
                      "landlord a copy of the contract within 30 days of the lease start."),
    Rule("R10", "中介佣金", ("中介", "佣金", "agent", "commission", "agent fee", "两头"),
         "同一个中介不能同时代表房东和租客；请中介前先看清佣金由谁付，并在 CEA 公开名册上核对中介注册信息。",
         "cea-agent-fees",
         statement_en="The same agent cannot represent both the landlord and the tenant; before engaging an agent, "
                      "check who pays the commission and verify the agent's registration on the CEA public register."),
    Rule("R11", "组屋养狗", ("组屋", "hdb", "狗", "dog", "犬", "宠物", "pet"),
         "组屋只能养 HDB 批准名单上的犬种，每户限一只，并须办理 AVS 狗牌；"
         "condo 还要遵守管理处（MCST）的 by-laws。", "hdb-pets", "listing",
         statement_en="HDB flats may only keep dog breeds on HDB's approved list, one per flat, with an AVS dog "
                      "licence; in a condo the management's (MCST) by-laws also apply."),
    Rule("R12", "非公民配额", ("非公民", "配额", "quota", "外国人", "ep", "准证"),
         "组屋整套出租给非公民租客受邻里和楼栋的非公民配额限制，要请房东确认配额是否允许。", "hdb-non-citizen-quota", "listing",
         statement_en="Renting a whole HDB flat to non-citizen tenants is subject to the neighbourhood and block "
                      "non-citizen quota; ask the landlord to confirm the quota allows it."),
    Rule("R13", "租房诈骗", ("诈骗", "scam", "骗", "定金", "订金", "转账", "海外"),
         "常见诈骗：冒充真实中介、换用不同的电话号码、自称人在国外，要求看房前先转\"可退\"订金或押金。"
         "付款前到 CEA 公开名册核对中介，并用名册上的号码联系。", "scam-rental",
         statement_en="Common scams: impersonating a real agent, switching to a different phone number, claiming to be "
                      "overseas, and asking for a 'refundable' holding fee or deposit before any viewing. Before "
                      "paying, check the agent on the CEA public register and contact them on the number listed there."),
    Rule("R14", "身份证件", ("身份证", "nric", "证件号", "护照", "fin"),
         "CEA 指引允许中介为办理租赁交易收集身份证件号码；按法规，中介必须核对并复印所有租客和同住者的身份证或准证。"
         "可以先确认对方是 CEA 注册中介，在正式办理时再提供，首次询价时不必发证件。", "pdpc-nric",
         statement_en="CEA guidelines allow agents to collect ID numbers to process a rental transaction; by law the "
                      "agent must check and copy the NRIC or pass of every tenant and occupant. You can first confirm "
                      "they are a CEA-registered agent and provide it when the deal is processed; there is no need to "
                      "send ID with a first enquiry."),
]


def match(question: str, k: int = 3) -> list[Rule]:
    q = question.lower()
    scored = []
    for r in RULES:
        hits = sum(1 for kw in r.keywords if kw.lower() in q)
        if hits:
            scored.append((hits, r))
    return [r for _, r in sorted(scored, key=lambda t: -t[0])[:k]]


def calc_stamp_duty(monthly_rent: float, months: int) -> dict:
    """IRAS: exempt if average annual rent <= $1,000; up to 4 years: 0.4% of total rent,
    rounded down to the dollar with a $1 minimum."""
    total = monthly_rent * months
    aar = total / (months / 12) if months else 0
    if months > 48:
        duty = max(1, math.floor(0.004 * 4 * aar))
        return {"total_rent": round(total, 2), "average_annual_rent": round(aar, 2), "stamp_duty": duty,
                "note": "租期超过 4 年：按 4 倍平均年租金的 0.4% 计"}
    if aar <= 1000:
        return {"total_rent": round(total, 2), "average_annual_rent": round(aar, 2), "stamp_duty": 0,
                "note": "平均年租金不超过 $1,000，免印花税"}
    duty = max(1, math.floor(total * 0.004))
    return {"total_rent": round(total, 2), "average_annual_rent": round(aar, 2), "rate": "0.4%", "stamp_duty": duty,
            "note": "在新加坡签署的须在签约后 14 天内盖印"}


NOTE_EN = {"租期超过 4 年：按 4 倍平均年租金的 0.4% 计": "Lease over 4 years: 0.4% of 4 times the average annual rent",
           "平均年租金不超过 $1,000，免印花税": "Average annual rent of $1,000 or less: no stamp duty",
           "在新加坡签署的须在签约后 14 天内盖印": "If signed in Singapore, it must be stamped within 14 days of signing",
           "按 HDB 说明的常见做法（每租一年约 1 个月）估算，以租约为准":
               "Estimated from the common practice HDB describes (about 1 month per year of lease); your tenancy "
               "agreement prevails"}


def calc_deposit(monthly_rent: float, lease_months: int, months_per_year: float = 1.0) -> dict:
    years = max(1, math.ceil(lease_months / 12))
    months = months_per_year * years
    return {"deposit_months": months, "deposit": round(monthly_rent * months, 2),
            "note": "按 HDB 说明的常见做法（每租一年约 1 个月）估算，以租约为准"}


def describe(calc: dict, lang: str = "zh") -> str:
    """Calculator result as one readable sentence (this is what the answer model sees and cites)."""
    def money(v) -> str:
        return f"${v:,.0f}" if float(v).is_integer() else f"${v:,.2f}"
    if lang == "en":
        parts = []
        if "stamp_duty" in calc:
            parts.append(f"Total rent {money(calc['total_rent'])}, average annual rent "
                         f"{money(calc['average_annual_rent'])}")
            if calc.get("rate"):
                parts.append(f"rate {calc['rate']}")
            parts.append(f"stamp duty payable {money(calc['stamp_duty'])}")
        if "deposit" in calc:
            parts.append(f"deposit about {calc['deposit_months']:g} month(s) of rent, i.e. {money(calc['deposit'])}")
        note = NOTE_EN.get(calc.get("note", ""), calc.get("note", ""))
        text = ", ".join(parts)
        return (text[:1].upper() + text[1:] + ". " + note + ("." if note and note[-1] not in ".!?" else "")).strip()
    parts = []
    if "stamp_duty" in calc:
        parts.append(f"总租金 {money(calc['total_rent'])}，平均年租金 {money(calc['average_annual_rent'])}")
        if calc.get("rate"):
            parts.append(f"税率 {calc['rate']}")
        parts.append(f"应缴印花税 {money(calc['stamp_duty'])}")
    if "deposit" in calc:
        parts.append(f"押金约 {calc['deposit_months']:g} 个月租金，即 {money(calc['deposit'])}")
    return "，".join(parts) + "。" + calc.get("note", "")


def extract_money_question(q: str) -> tuple[float | None, int | None]:
    rent = re.search(r"(\d[\d,]{2,6})\s*(?:/月|每月|一个月|per month|/mo|新币|sgd|块)?", q, re.I)
    months = re.search(r"(\d{1,2})\s*(?:个月|months?)", q, re.I)
    years = re.search(r"(\d)\s*(?:年|years?)", q, re.I)
    m = int(months[1]) if months else (int(years[1]) * 12 if years else None)
    return (float(rent[1].replace(",", "")) if rent else None), m
