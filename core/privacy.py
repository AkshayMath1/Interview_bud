"""Personal details out of the candidate's files, before any cloud model reads them.

A résumé or job description is cleaned before the profiler reads it. A document is cleaned
part by part before it is stored, so its pictures reach the local describer first.

Code does this, not a model: a model asked to leave details out has already read them.
What is removed: e-mail addresses, phone numbers, links (résumés and job descriptions;
documents keep their links, which point at study material), and the candidate's name
(CANDIDATE_NAME in .env), each replaced by a marker such as [email].

What is not: a postal address or an employer's name has no pattern that tells it apart
from other text. The profile has no field for an address, so even if the profiler reads
one, nothing of it is stored (core/schemas/profiles.py).
"""

import re
from collections import Counter
from dataclasses import dataclass, field

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
LINK = re.compile(
    r"(?:https?://|www\.)\S+"
    r"|\b(?:linkedin\.com|github\.com|gitlab\.com|twitter\.com|x\.com|medium\.com)/\S*",
    re.IGNORECASE,
)
# A run of digits, spaces and phone punctuation, checked for its digit count below.
PHONE_LIKE = re.compile(r"(?<![\w.])\+?\(?\d[\d\s().-]{6,}\d(?![\w.])")
# Phone numbers have 9 to 15 digits (15 is the international maximum, ITU-T E.164). A
# year range such as "2019 - 2023" has 8, so it stays.
PHONE_DIGITS = range(9, 16)
# Parts of a name shorter than this are left alone: "Li" or "Al" would hit ordinary words.
MIN_NAME_PART = 3


@dataclass
class Cleaned:
    text: str
    removed: Counter = field(default_factory=Counter)  # {"email": 1, "phone": 2, ...}


def _phones(text: str, removed: Counter) -> str:
    def replace(match: re.Match) -> str:
        digits = sum(ch.isdigit() for ch in match.group())
        if digits in PHONE_DIGITS:
            removed["phone"] += 1
            return "[phone]"
        return match.group()

    return PHONE_LIKE.sub(replace, text)


def _name(text: str, name: str, removed: Counter) -> str:
    """The whole name, then each part of it, as whole words, in any letter case."""
    name = " ".join(name.split())
    if not name:
        return text
    parts = [name] + [part for part in name.split() if len(part) >= MIN_NAME_PART]
    for part in parts:
        pattern = re.compile(rf"(?<!\w){re.escape(part)}(?!\w)", re.IGNORECASE)
        text, count = pattern.subn("[name]", text)
        removed["name"] += count
    return text


def clean(text: str, kind: str, candidate_name: str = "") -> Cleaned:
    """The text with personal details replaced. kind is resume, jd or doc."""
    removed: Counter = Counter()

    def sub(pattern: re.Pattern, marker: str, value: str) -> str:
        value, count = pattern.subn(f"[{marker}]", value)
        removed[marker] += count
        return value

    text = sub(EMAIL, "email", text)
    if kind != "doc":
        text = sub(LINK, "link", text)
        text = _phones(text, removed)
    text = _name(text, candidate_name, removed)
    return Cleaned(text, Counter({k: v for k, v in removed.items() if v}))
