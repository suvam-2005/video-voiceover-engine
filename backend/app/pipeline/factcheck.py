"""Made-up-facts check: flag numbers in the script that aren't in the project facts.

- Digits always count as numbers (Devanagari digits are converted first).
- Number words count only when attached to a unit or countable thing
  ("sixty-five lakh", "two BHK", "दस मिनट"), so "one of the" or "first home"
  are never flagged.
- Phone numbers (7+ digits, spaces/dashes allowed) are compared digits-only,
  and match if one ends with the other (so "+91 90000 12345" matches "9000012345").
- Website and email addresses are ignored.

Limitation: values are compared, not units ("65" matches 65 lakh or 65 sq ft),
and Hindi compound number words beyond the common ones aren't recognised
(the script uses digits in `text`, so words are a backup).
"""

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

_DEV_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
URL_OR_EMAIL = re.compile(
    r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"
    r"|(?:https?://)?(?:www\.)?(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}(?:/\S*)?"
)
_PHONE = re.compile(r"\+?\d[\d \-]{5,}\d")
_DIGITS = re.compile(r"\d+(?:,\d+)*(?:\.\d+)?")
_TOKEN = re.compile(r"[a-z]+|[ऀ-ॿ]+|%")

_EN = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
    "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
    "seventy": 70, "eighty": 80, "ninety": 90,
}
_HI_ROMAN = {
    "ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "panch": 5, "chhe": 6,
    "chhah": 6, "saat": 7, "aath": 8, "nau": 9, "das": 10, "gyarah": 11, "barah": 12,
    "baarah": 12, "terah": 13, "chaudah": 14, "pandrah": 15, "solah": 16, "satrah": 17,
    "atharah": 18, "unnees": 19, "bees": 20, "pachees": 25, "pachchees": 25, "tees": 30,
    "chalees": 40, "chalis": 40, "pachaas": 50, "pachas": 50, "saath": 60, "sattar": 70,
    "assi": 80, "nabbe": 90, "dedh": 1.5, "dhai": 2.5, "dhaai": 2.5,
}
_HI_DEV = {
    "एक": 1, "दो": 2, "तीन": 3, "चार": 4, "पांच": 5, "पाँच": 5, "छह": 6, "छः": 6, "सात": 7,
    "आठ": 8, "नौ": 9, "दस": 10, "ग्यारह": 11, "बारह": 12, "तेरह": 13, "चौदह": 14,
    "पंद्रह": 15, "पन्द्रह": 15, "सोलह": 16, "सत्रह": 17, "अठारह": 18, "उन्नीस": 19,
    "बीस": 20, "पच्चीस": 25, "तीस": 30, "चालीस": 40, "पचास": 50, "साठ": 60, "सत्तर": 70,
    "अस्सी": 80, "नब्बे": 90, "डेढ़": 1.5, "ढाई": 2.5,
}
_HUNDRED = {"hundred", "sau", "सौ"}
_THOUSAND = {"thousand", "hazaar", "hazar", "हज़ार", "हजार"}
NUMBER_WORDS = {**_EN, **_HI_ROMAN, **_HI_DEV}

# Units / countable things a number word must be attached to.
UNITS = {
    "lakh", "lakhs", "lac", "lacs", "crore", "crores", "cr", "karod", "karor",
    "bhk", "bhks",
    "km", "kms", "kilometre", "kilometres", "kilometer", "kilometers",
    "minute", "minutes", "min", "mins", "minat",
    "acre", "acres", "ekad",
    "floor", "floors", "storey", "storeys", "story", "stories", "manzil", "manzilein",
    "tower", "towers",
    "year", "years", "yr", "yrs", "saal", "varsh",
    "sqft", "percent", "%", "pratishat",
    "लाख", "करोड़", "करोड", "बीएचके", "किलोमीटर", "मिनट", "एकड़", "एकड", "मंज़िल",
    "मंजिल", "मंज़िलें", "मंजिलें", "फ्लोर", "टावर", "टॉवर", "टावरों", "साल", "वर्ष",
    "प्रतिशत", "परसेंट", "फीसदी",
}
# Two-word units: first word → allowed second words.
UNIT_PAIRS = {
    "per": {"cent"},
    "sq": {"ft", "feet", "foot"},
    "square": {"ft", "feet", "foot", "metre", "metres", "meter", "meters"},
    "स्क्वायर": {"फीट", "फ़ीट", "फुट"},
}


@dataclass(frozen=True)
class Found:
    raw: str
    value: str


def _norm(num: str) -> str | None:
    try:
        d = Decimal(num.replace(",", ""))
    except InvalidOperation:
        return None
    if d == d.to_integral_value():
        return str(int(d))
    return format(d.normalize(), "f")


def _words_value(words: list[str]) -> float:
    total, current = 0.0, 0.0
    for w in words:
        if w in _HUNDRED:
            current = (current or 1) * 100
        elif w in _THOUSAND:
            total += (current or 1) * 1000
            current = 0
        else:
            current += NUMBER_WORDS[w]
    return total + current


def _is_unit(tokens: list[str], i: int) -> bool:
    if i >= len(tokens):
        return False
    t = tokens[i]
    if t in UNITS:
        return True
    return t in UNIT_PAIRS and i + 1 < len(tokens) and tokens[i + 1] in UNIT_PAIRS[t]


# Numbers joined by these share the unit at the end: "two and three BHK", "do aur teen BHK".
_CONNECTORS = {"and", "or", "to", "aur", "ya", "se", "और", "या", "से"}


def _unit_number_runs(tokens: list[str]) -> list[tuple[int, int, int]]:
    """[(start, end, unit index)] token ranges of number-word runs attached to a unit, directly or
    through a chain like "two and three BHK"."""
    runs: list[tuple[int, int, int]] = []
    i = 0
    while i < len(tokens):
        if not _is_number_word(tokens[i]):
            i += 1
            continue
        chain: list[tuple[int, int]] = []
        j = i
        while True:
            k = j
            while k < len(tokens) and _is_number_word(tokens[k]):
                k += 1
            chain.append((j, k))
            if k + 1 < len(tokens) and tokens[k] in _CONNECTORS and _is_number_word(tokens[k + 1]):
                j = k + 1
                continue
            break
        unit = chain[-1][1]
        if _is_unit(tokens, unit):
            runs += [(a, b, unit) for a, b in chain]
        i = chain[-1][1]
    return runs


_DIGIT_WORD = r"(?:zero|oh|one|two|three|four|five|six|seven|eight|nine)"
# A phone number said digit by digit: 7+ digit words, commas/dashes allowed, optional "plus".
_SPOKEN_PHONE = re.compile(rf"(?:\bplus[\s,]+)?\b{_DIGIT_WORD}\b(?:[\s,-]+\b{_DIGIT_WORD}\b){{6,}}", re.IGNORECASE)
_DIGIT_VALUE = {w: str(i) for i, w in enumerate("zero one two three four five six seven eight nine".split())} | {"oh": "0"}


def _phone_from_words(m: re.Match) -> str:
    words = re.findall(_DIGIT_WORD, m.group(0), re.IGNORECASE)
    d = "".join(_DIGIT_VALUE[w.lower()] for w in words)
    plus = m.group(0).lower().startswith("plus")
    if plus and len(d) == 12 and d.startswith("91"):
        return f"+91 {d[2:7]} {d[7:]}"
    if len(d) == 10:
        return f"{'+' if plus else ''}{d[:5]} {d[5:]}"
    return ("+" if plus else "") + d


def words_to_digits(text: str) -> tuple[str, list[tuple[str, str]]]:
    """Rewrite number words attached to a unit as digits, for `text`:
    "teen BHK" → "3 BHK", "sixty-five lakh" → "65 lakh", "दस मिनट" → "10 मिनट",
    and phone numbers said digit by digit → "+91 90000 00000".
    Ordinary words ("one of the", "first home") are left alone. Returns (text, [(old, new)])."""
    if not text:
        return text, []
    phone_fixes: list[tuple[str, str]] = []

    def phone(m: re.Match) -> str:
        new = _phone_from_words(m)
        phone_fixes.append((m.group(0).strip(), new))
        return new

    text = _SPOKEN_PHONE.sub(phone, text)
    out, fixes = _unit_words_to_digits(text)
    return out, phone_fixes + fixes


def _unit_words_to_digits(text: str) -> tuple[str, list[tuple[str, str]]]:
    lowered = text.lower().replace("-", " ")  # same length, so spans map back onto `text`
    spans = [(m.start(), m.end(), m.group()) for m in _TOKEN.finditer(lowered)]
    tokens = [s[2] for s in spans]
    edits: list[tuple[int, int, str]] = []
    for i, j, _ in _unit_number_runs(tokens):
        value = _norm(str(_words_value(tokens[i:j])))
        if value is not None:
            edits.append((spans[i][0], spans[j - 1][1], value))
    fixes: list[tuple[str, str]] = []
    out = text
    for start, end, value in reversed(edits):
        fixes.append((text[start:end], value))
        out = out[:start] + value + out[end:]
    return out, list(reversed(fixes))


def _is_number_word(t: str) -> bool:
    return t in NUMBER_WORDS or t in _HUNDRED or t in _THOUSAND


def number_words_with_units(text: str) -> list[Found]:
    """Number words attached to a unit ("two BHK", "पैंसठ लाख"); addresses ignored."""
    return _number_words_with_units(URL_OR_EMAIL.sub(" ", text or ""))


def _number_words_with_units(text: str) -> list[Found]:
    tokens = _TOKEN.findall(text.lower().replace("-", " "))
    found: list[Found] = []
    for i, j, unit in _unit_number_runs(tokens):
        value = _norm(str(_words_value(tokens[i:j])))
        if value is not None:
            found.append(Found(" ".join(tokens[i:j] + [tokens[unit]]), value))
    return found


def extract_numbers(text: str) -> list[Found]:
    text = URL_OR_EMAIL.sub(" ", text or "").translate(_DEV_DIGITS)
    found: list[Found] = []

    def take_phone(m: re.Match) -> str:
        digits = re.sub(r"\D", "", m.group())
        if len(digits) >= 7:
            found.append(Found(m.group().strip(), digits))
            return " "
        return m.group()

    text = _PHONE.sub(take_phone, text)
    for m in _DIGITS.finditer(text):
        value = _norm(m.group())
        if value is not None:
            found.append(Found(m.group(), value))
    found += _number_words_with_units(text)
    return found


def fact_values(sources: list[str]) -> set[str]:
    values: set[str] = set()
    for s in sources:
        values |= {f.value for f in extract_numbers(s)}
    return values


def _known(value: str, facts: set[str]) -> bool:
    if value in facts:
        return True
    if len(value) >= 7 and value.isdigit():  # phone numbers: with or without +91 / leading 0
        return any(len(f) >= 7 and (f.endswith(value) or value.endswith(f)) for f in facts)
    return False


def unverified_numbers(text: str, facts: set[str]) -> list[str]:
    """Raw strings of numbers in `text` not found in the facts (each listed once)."""
    out: list[str] = []
    for f in extract_numbers(text):
        if not _known(f.value, facts) and f.raw not in out:
            out.append(f.raw)
    return out
