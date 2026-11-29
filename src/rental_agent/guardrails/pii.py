"""PII detection and redaction (Singapore-specific).

Used in three places:
  1. building the snapshot (agent names, phones, CEA numbers in listing text),
  2. the trace logger (nothing personal is written to traces),
  3. the outbound-message guardrail (only allow-listed facts may leave the system).

Listing addresses and postal codes are NOT redacted: they describe the property,
not a person.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache

# Singapore numbers: optional +65, then 8 digits starting with 3/6/8/9 ("9852.3304" and
# "9277 1349" both occur in listings). Masked numbers such as "9*****" are left alone.
PHONE_RE = re.compile(r"(?<!\d)(?:\+?65[\s.-]?)?[3689]\d{3}[\s.-]?\d{4}(?!\d)")
# "Contact Sharon Loh", "Whatsapp Joey at ..." — names right after a contact verb.
CONTACT_NAME_RE = re.compile(
    r"(?:(?i:contact|call|whatsapp|whats app|text|sms|ask for|look for|speak to)\s*(?:me\s*)?[@:：]?\s*)"
    r"([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})"
)
_NOT_NAMES = {"Us", "Now", "Me", "For", "The", "Agent", "Owner", "Today", "Direct", "Landlord", "Viewing",
              "More", "Details", "Info", "Whatsapp", "To", "At", "Or", "And", "If", "Your", "Our", "Any",
              "Action", "Appointment", "Enquiry", "Enquiries", "Interested", "Free", "Exclusive", "This"}
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# Addresses written to dodge filters: "jane.tan @gmail.com", "jane.tan (at) gmail dot com".
SPACED_EMAIL_RE = re.compile(r"(?<![\w.])[A-Za-z0-9][A-Za-z0-9._%+-]+\s*(?:@|\(at\)|\[at\])\s*"
                             r"(?:gmail|hotmail|yahoo|outlook|icloud|singnet"     # glued text: "@gmailFacilities"
                             r"|(?:live|qq|163|pacific)(?=\s*(?:\.|dot)\s*(?:com|net|cn|sg)\b))"   # "@ live music" is not one
                             r"(?:\s*(?:\.|dot)\s*[a-z]{2,4}){0,2}", re.I)
NRIC_RE = re.compile(r"\b[STFGM]\d{7}[A-Z]\b")
CEA_RE = re.compile(r"\b(?:R\d{6}[A-Z]|L\d{7}[A-Z])\b")          # salesperson / agency licence
CARD_RE = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")
WECHAT_RE = re.compile(r"(?i)(?:微信号?|vx|wx|wechat|v信)\s*[:：]?\s*[A-Za-z][-_A-Za-z0-9]{5,19}")


def luhn_ok(digits: str) -> bool:
    nums = [int(c) for c in digits if c.isdigit()]
    if not 13 <= len(nums) <= 19:
        return False
    total, parity = 0, len(nums) % 2
    for i, n in enumerate(nums):
        if i % 2 == parity:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


@dataclass
class Redaction:
    text: str
    hits: list[tuple[str, str]] = field(default_factory=list)   # (kind, original) — never log the originals

    @property
    def kinds(self) -> list[str]:
        return sorted({k for k, _ in self.hits})


# Agents dodge filters with "985233O4" or "9•0•0•4…": letters for digits, bullets between them.
# Phones written to dodge filters: "9.7.9.9.3.9.9.9", "8*6*9*9*…", "8_7_…", "8.6.9.9. 1.2.3.4", "8 7 x x - x x x x".
OBFUSCATED_PHONE_RE = re.compile(r"(?<![A-Za-z0-9])[3689](?:(?:[\s.•·*_/]|\s?-\s?){0,3}[\dOoIl]){7}(?![0-9])")


def _obfuscated_phone(s: str) -> bool:
    digits = s.translate(str.maketrans("OoIl", "0011"))
    digits = re.sub(r"\D", "", digits)
    return len(digits) == 8 and not s.isdigit()


_WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z][a-z]*|[a-z]+")        # JOEY / LadyJoey -> joey


def _name_patterns(names: list[str]) -> list[re.Pattern]:
    return [pat for _, pat in _name_index(tuple(names))[0]]


@lru_cache(maxsize=8)
def _name_index(names: tuple[str, ...]):
    """Compiled patterns (longest name first) plus an index by the lower-cased first word.

    A full crawl brings thousands of agent names; trying every pattern on every text would take
    hours. A name can only match where its first word occurs, and the match needs a capital first
    letter, so a text is split into capitalised/lower-case words ("LadyJoey" -> lady, joey) and only
    names whose first word is among them are tried. Chinese names and first words with inner
    capitals ("McDonald") are checked by plain substring search instead.
    """
    ordered, by_first, other = [], {}, []
    for name in sorted({n.strip() for n in names if n and len(n.strip()) >= 3}, key=len, reverse=True):
        if re.fullmatch(r"[\u4e00-\u9fff]+", name):
            pat = re.compile(re.escape(name))
            other.append((len(ordered), name, pat))
            ordered.append((name, pat))
            continue
        parts = name.split()
        if len(parts) < 2:
            continue
        # Scraped text glues words together ("Key LadyJoey Ong", "Kelly kokPropnex"), so there is
        # no word boundary. Instead the first letter must be a capital, which stops "Ng Kang"
        # from matching inside "Sengkang".
        first, rest = parts[0], [re.escape(p) for p in parts[1:]]
        head = re.escape(first[0].upper()) + "(?i:" + re.escape(first[1:]) + ")"
        pat = re.compile(head + r"(?i:\s*" + r"\s*".join(rest) + ")")
        key = first.lower()
        if re.fullmatch(r"[a-z]+", key):
            by_first.setdefault(key, []).append(len(ordered))
        else:
            other.append((len(ordered), key, pat))
        ordered.append((name, pat))
    return ordered, by_first, other


def _candidate_patterns(text: str, names: list[str]) -> list[re.Pattern]:
    ordered, by_first, other = _name_index(tuple(names))
    words = {w.lower() for w in _WORD.findall(text)}
    hit = {k for w in words for k in by_first.get(w, ())}
    low = text.lower()
    hit.update(k for k, key, _ in other if key in text or key in low)
    return [ordered[k][1] for k in sorted(hit)]


def redact(text: str | None, names: list[str] | None = None, allow: list[str] | None = None) -> Redaction:
    """Replace personal data with typed placeholders such as [PHONE]. Values in `allow`
    (e.g. the recipient of a draft the user must verify) are kept."""
    if not text:
        return Redaction(text or "")
    hits: list[tuple[str, str]] = []
    allowed = {re.sub(r"\D", "", a) for a in (allow or []) if re.sub(r"\D", "", a)}

    def sub(pattern: re.Pattern, label: str, s: str, check=None) -> str:
        def repl(m: re.Match) -> str:
            if check and not check(m.group(0)):
                return m.group(0)
            digits = re.sub(r"\D", "", m.group(0))
            if len(digits) >= 8 and any(a.endswith(digits) for a in allowed):
                return m.group(0)
            hits.append((label, m.group(0)))
            return f"[{label}]"
        return pattern.sub(repl, s)

    out = sub(EMAIL_RE, "EMAIL", text)
    out = sub(SPACED_EMAIL_RE, "EMAIL", out)
    out = sub(CARD_RE, "CARD", out, check=luhn_ok)
    out = sub(NRIC_RE, "NRIC", out)
    out = sub(CEA_RE, "CEA_NO", out)
    out = sub(WECHAT_RE, "WECHAT", out)
    out = sub(PHONE_RE, "PHONE", out)
    out = sub(OBFUSCATED_PHONE_RE, "PHONE", out, check=_obfuscated_phone)
    for pat in _candidate_patterns(out, names) if names else ():
        out = sub(pat, "AGENT", out)
    if "[AGENT]" in out:                       # "WeChat: Name98765432" -> the number shows once the name is gone
        out = sub(PHONE_RE, "PHONE", out)
        out = sub(OBFUSCATED_PHONE_RE, "PHONE", out, check=_obfuscated_phone)

    def contact_repl(m: re.Match) -> str:
        name = m.group(1)
        first = name.split()[0]
        if name in _NOT_NAMES or first in _NOT_NAMES or len(first) < 3:
            return m.group(0)
        hits.append(("AGENT", name))
        return m.group(0)[: m.start(1) - m.start(0)] + "[AGENT]"
    out = CONTACT_NAME_RE.sub(contact_repl, out)
    return Redaction(out, hits)


def contains_pii(text: str | None) -> list[str]:
    """Kinds of PII still present (used by tests and the output guardrail)."""
    if not text:
        return []
    kinds = []
    if EMAIL_RE.search(text) or SPACED_EMAIL_RE.search(text):
        kinds.append("EMAIL")
    if NRIC_RE.search(text):
        kinds.append("NRIC")
    if CEA_RE.search(text):
        kinds.append("CEA_NO")
    if PHONE_RE.search(text):
        kinds.append("PHONE")
    if any(luhn_ok(m.group(0)) for m in CARD_RE.finditer(text)):
        kinds.append("CARD")
    return kinds


# Agency words that follow an agent's name in scraped card text.
# Short agency names must start a word, or "ERA" would cut "Vera Wong" down to "V".
_AGENCY = re.compile(
    r"(?i)((?<![A-Za-z])ERA\b|ERA REALTY|PROPNEX|ORANGETEE|HUTTONS|(?<![A-Za-z])SRI\b|(?<![A-Za-z])PLB\b|REALTY"
    r"|PTE\.?\s*LTD|PROPERTY|PROPERTIES|KNIGHT FRANK|SAVILLS|(?<![A-Za-z])CBRE|(?<![A-Za-z])JLL\b|NETWORK"
    r"|(?<![A-Za-z])ASIA\b|INTERNATIONAL|GROUP|AGENCY|HOLDINGS|SINGAPORE)"
)
_CJK = re.compile(r"[一-鿿]{3,4}")     # 2-character names collide with ordinary words


def agent_name_variants(raw: str | None) -> list[str]:
    """Turn 'Lucas Chen 陈昭才SRI PTE. LTD.' into ['Lucas Chen', '陈昭才'].

    Also returns the first two Latin tokens of longer names, because listings
    often write the agent's name shorter than the card does.
    """
    if not raw:
        return []
    s = _AGENCY.split(raw, maxsplit=1)[0].strip(" |-")
    variants = []
    cjk = _CJK.findall(s)
    variants += cjk
    latin = _CJK.sub(" ", s)
    latin = re.sub(r"[^A-Za-z' -]", " ", latin)
    words = latin.split()
    tokens = [t for t in words if len(t) >= 2]
    if len(words) >= 2 and len(words) > len(tokens):
        variants.append(" ".join(words))                 # with initials: "S M Chia", "Gideon R Sim"
    if len(tokens) >= 2:
        variants.append(" ".join(tokens))
        variants.append(" ".join(tokens[:2]))
    return list(dict.fromkeys(variants))


def redact_own_agent(text: str | None, raw_name: str | None) -> Redaction:
    """Second pass for one listing, knowing who its own agent is.

    The shared name list needs a capital first letter and two words, so "call serene toh" or a
    one-word card name ("Gina") can slip through. For the listing's own agent we can be stricter:
    the full name in any letter case, and the first name alone when written with a capital
    ("Call Billy at …"). Surnames alone are left, since "Tan" or "Lim" also occur in street names.
    """
    if not text or not raw_name:
        return Redaction(text or "")
    hits: list[tuple[str, str]] = []
    pats = []
    for v in agent_name_variants(raw_name):
        parts = v.split()
        if len(parts) >= 2:
            pats.append(re.compile(r"(?<![A-Za-z])" + r"[\s.]*".join(map(re.escape, parts)) + r"(?![A-Za-z])", re.I))
    words = [w for w in re.sub(r"[^A-Za-z' -]", " ", _CJK.sub(" ", _AGENCY.split(raw_name, maxsplit=1)[0])).split()]
    first = words[0] if words else ""
    tail = []                                               # (pattern, group to replace)
    if len(first) >= 3 and first.isalpha():
        f = re.escape(first)
        cap = first[0].upper() + first[1:].lower()
        pats.append(re.compile(r"(?<![A-Za-z])(?:" + re.escape(cap) + "|" + re.escape(first.upper()) + r")(?![A-Za-z])"))
        # "call vincent 9101…", "Contact alethea …": any case right after a contact verb
        tail.append((re.compile(r"(?i)(?:contact|call|whatsapp|whats app|text|sms|msg|message|ask for|speak to)"
                                r"[\s:;,.@-]{0,3}(?:me\s+)?(" + f + r")(?![A-Za-z])"), 1))
        if len(first) >= 4:                                 # "#stanleywee2", "@RealtorElna"
            tail.append((re.compile(r"(?i)[#@][\w.]*" + f + r"[\w.]*"), 0))
    for v in agent_name_variants(raw_name):                 # "#veraWong", "@vera.wong"
        parts = v.split()
        if len(parts) >= 2 and all(len(x) >= 2 for x in parts[:2]):
            tail.append((re.compile(r"(?i)[#@][\w.]*" + r"[._]?".join(map(re.escape, parts[:2])) + r"[\w.]*"), 0))

    def repl(m: re.Match) -> str:
        hits.append(("AGENT", m.group(0)))
        return "[AGENT]"
    out = text
    for pat, g in tail:                                     # handles first, before names inside them are replaced
        out = pat.sub(lambda m: m.group(0)[: m.start(g) - m.start(0)] + repl(m) if g else repl(m), out)
    for pat in pats:
        out = pat.sub(repl, out)
    return Redaction(out, hits)
