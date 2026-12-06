"""Unsupported quality / reputation words (engine addendum, section 6).

A word is allowed only when the project facts state it, or a word from the same
group in another language ("premium" in the facts allows "प्रीमियम" in a
Hindi script). Field labels in the project file don't count: a schema line like
"- Premium Units: Not Available" must not unlock "premium".
"""

import re

# Each group is one idea in English, Hinglish (Roman) and Hindi (Devanagari).
GROUPS: dict[str, list[str]] = {
    "trusted": ["trusted", "trustworthy", "bharosemand", "vishwasniya", "भरोसेमंद", "विश्वसनीय"],
    "reputed": ["reputed", "reputable", "pratishthit", "naami", "प्रतिष्ठित", "नामी"],
    "renowned": ["renowned", "famous", "mashhoor", "mashoor", "prasiddh", "मशहूर", "प्रसिद्ध"],
    "leading": ["leading", "number one", "no. 1", "agrani", "अग्रणी", "नंबर वन"],
    "best": ["best", "finest", "behtareen", "behtarin", "sabse accha", "sabse acha", "बेस्ट", "सर्वश्रेष्ठ",
             "बेहतरीन", "सबसे अच्छा"],
    "premium": ["premium", "प्रीमियम"],
    "world-class": ["world-class", "world class", "विश्वस्तरीय", "वर्ल्ड-क्लास", "वर्ल्ड क्लास"],
    "prime": ["prime", "प्राइम"],
    "iconic": ["iconic", "आइकॉनिक", "आइकोनिक"],
    "guaranteed": ["guaranteed", "guarantee", "guarantees", "गारंटी", "गारंटीड"],
}

# Word edges that also work for Devanagari (Python's \b breaks at vowel signs).
_EDGE_L = r"(?<![\wऀ-ॿ])"
_EDGE_R = r"(?![\wऀ-ॿ])"
# "leading" as a verb ("a path leading to the clubhouse") is not a claim.
_NOT_AFTER = {"leading": r"(?!\s+(?:to|into|up|towards|onto|from|out|off)\b)"}


def _pattern(word: str) -> re.Pattern:
    body = re.escape(word).replace(r"\ ", r"[\s-]+").replace(r"\-", r"[\s-]?")
    return re.compile(_EDGE_L + body + _EDGE_R + _NOT_AFTER.get(word, ""), re.IGNORECASE)


_PATTERNS: list[tuple[str, str, re.Pattern]] = [
    (group, word, _pattern(word)) for group, words in GROUPS.items() for word in words
]

_NA = {"not available", "not applicable", ""}
_LABELLED = re.compile(r"^\s*[-*]\s*[^:\n]{1,80}:\s*(.*)$")


def facts_values_text(sources: list[str]) -> str:
    """The project facts with schema labels, headings and notes stripped: values only."""
    out: list[str] = []
    for src in sources:
        for line in (src or "").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith(("#", ">")):
                continue
            m = _LABELLED.match(line)
            value = (m.group(1) if m else stripped).strip()
            if value.lower().strip("`. ") in _NA:
                continue
            out.append(value)
    return "\n".join(out)


def allowed_groups(sources: list[str]) -> set[str]:
    text = facts_values_text(sources)
    return {group for group, _, pat in _PATTERNS if pat.search(text)}


def unsupported_claims(text: str, allowed: set[str]) -> list[str]:
    """Claim words in `text` whose group the facts don't state: in text order, each once, as written."""
    hits: list[tuple[int, str]] = []
    for group, _, pat in _PATTERNS:
        if group in allowed:
            continue
        hits += [(m.start(), m.group(0)) for m in pat.finditer(text or "")]
    found: list[str] = []
    for _, word in sorted(hits):
        if word.lower() not in (f.lower() for f in found):
            found.append(word)
    return found
