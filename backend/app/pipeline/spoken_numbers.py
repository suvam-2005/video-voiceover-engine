"""Rewrite digits left in a spoken line as words, Indian style.

The script writer is asked to write numbers as words in `spoken`, but this is the
safety net: whatever digits remain are converted here, so they never cause a retry.

    to_spoken("₹45 lakh, ready by 2028", numbers="en")  → "forty-five lakh rupees, ready by twenty twenty-eight"
    to_spoken("₹45 lakh, 2028 तक", numbers="hi")         → "पैंतालीस लाख रुपये, दो हज़ार अट्ठाईस तक"

`numbers` is the language for numbers, lakh, crore and rupees; `units` is the
language for measurement units (sq ft, km, minutes, hours, %). Hinglish
`spoken` uses Hindi numbers with English units; `spoken_roman` uses English.
English words come from num2words (en_IN: lakh/crore); Hindi words are below.
Website and email addresses are left untouched.
"""

import re
from decimal import Decimal

from num2words import num2words

from app.pipeline.factcheck import URL_OR_EMAIL, words_to_digits

# --- Hindi words ---------------------------------------------------------------------

HI_0_99 = (
    "शून्य एक दो तीन चार पाँच छह सात आठ नौ "
    "दस ग्यारह बारह तेरह चौदह पंद्रह सोलह सत्रह अठारह उन्नीस "
    "बीस इक्कीस बाईस तेईस चौबीस पच्चीस छब्बीस सत्ताईस अट्ठाईस उनतीस "
    "तीस इकतीस बत्तीस तैंतीस चौंतीस पैंतीस छत्तीस सैंतीस अड़तीस उनतालीस "
    "चालीस इकतालीस बयालीस तैंतालीस चौवालीस पैंतालीस छियालीस सैंतालीस अड़तालीस उनचास "
    "पचास इक्यावन बावन तिरपन चौवन पचपन छप्पन सत्तावन अट्ठावन उनसठ "
    "साठ इकसठ बासठ तिरसठ चौंसठ पैंसठ छियासठ सड़सठ अड़सठ उनहत्तर "
    "सत्तर इकहत्तर बहत्तर तिहत्तर चौहत्तर पचहत्तर छिहत्तर सतहत्तर अठहत्तर उन्यासी "
    "अस्सी इक्यासी बयासी तिरासी चौरासी पचासी छियासी सत्तासी अट्ठासी नवासी "
    "नब्बे इक्यानबे बानबे तिरानबे चौरानबे पचानबे छियानबे सत्तानबे अट्ठानबे निन्यानबे"
).split()
assert len(HI_0_99) == 100

HI_ORDINALS = {1: "पहला", 2: "दूसरा", 3: "तीसरा", 4: "चौथा", 5: "पाँचवाँ", 6: "छठा"}
EN_DIGITS = "zero one two three four five six seven eight nine".split()


def hindi_int(n: int) -> str:
    """Indian grouping: करोड़, लाख, हज़ार, सौ."""
    if n < 100:
        return HI_0_99[n]
    parts: list[str] = []
    for size, word in ((10_000_000, "करोड़"), (100_000, "लाख"), (1000, "हज़ार"), (100, "सौ")):
        if n >= size:
            parts.append(f"{hindi_int(n // size)} {word}")
            n %= size
    if n:
        parts.append(HI_0_99[n])
    return " ".join(parts)


def english_int(n: int) -> str:
    return num2words(n, lang="en_IN").replace(",", "")


def number_words(num: str, lang: str) -> str:
    """'45' / '1,250' / '4.5' / '45,00,000' → words."""
    d = Decimal(num.replace(",", ""))
    whole = int(d)
    frac = format(d.normalize(), "f").partition(".")[2]
    if lang == "hi":
        if frac == "5" and whole in (1, 2):
            return "डेढ़" if whole == 1 else "ढाई"
        if frac == "5" and whole >= 3:
            return f"साढ़े {hindi_int(whole)}"
        out = hindi_int(whole)
        return f"{out} दशमलव {' '.join(HI_0_99[int(c)] for c in frac)}" if frac else out
    out = english_int(whole)
    return f"{out} point {' '.join(EN_DIGITS[int(c)] for c in frac)}" if frac else out


def year_words(y: int, lang: str) -> str:
    if lang == "hi":
        if 1100 <= y <= 1999:  # उन्नीस सौ निन्यानबे
            return f"{hindi_int(y // 100)} सौ {HI_0_99[y % 100]}".replace(" शून्य", "")
        return hindi_int(y)
    if 2010 <= y <= 2099:  # "twenty twenty-eight", "twenty thirty" (num2words says "two thousand and thirty")
        return f"twenty {english_int(y % 100)}"
    return num2words(y, lang="en", to="year")


def digit_words(digits: str, lang: str) -> str:
    return " ".join((HI_0_99[int(c)] if lang == "hi" else EN_DIGITS[int(c)]) for c in digits)


def ordinal_words(n: int, lang: str) -> str:
    if lang == "hi":
        return HI_ORDINALS.get(n, f"{hindi_int(n)}वाँ")
    return num2words(n, lang="en", to="ordinal")


# --- patterns ---------------------------------------------------------------------------

NUM = r"\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?"
# Number edges: a "." or "," only joins numbers when a digit is on its other side,
# so "by 2030." and "2, 3 and 4" still match at the sentence punctuation.
B = r"(?<!\d)(?<!\d[.,])"
A = r"(?!\d|[.,]\d)"
_DEV_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")

PHONE = re.compile(r"(?<![\d+])(\+?91[\s-]?|0)?([6-9]\d{4})[\s-]?(\d{5})(?!\d)")
MONEY_UNITS = {  # lakh / crore follow the numbers' language
    "lakh": ("lakh", "लाख"), "lakhs": ("lakh", "लाख"), "lac": ("lakh", "लाख"), "lacs": ("lakh", "लाख"),
    "l": ("lakh", "लाख"), "crore": ("crore", "करोड़"), "crores": ("crore", "करोड़"), "cr": ("crore", "करोड़"),
    "लाख": ("lakh", "लाख"), "करोड़": ("crore", "करोड़"), "करोड": ("crore", "करोड़"),
}
_MONEY_WORD = r"(lakhs?|lacs?|crores?|cr|L|लाख|करोड़|करोड)(?![\wऀ-ॿ])"
CURRENCY = re.compile(rf"(?:₹|\bRs\.?|\bINR)\s?({NUM})(?:\s?{_MONEY_WORD})?", re.IGNORECASE)
AMOUNT = re.compile(rf"{B}({NUM})\s?{_MONEY_WORD}", re.IGNORECASE)
MEASURE_UNITS = {  # follow the units' language
    "sqft": ("square feet", "स्क्वायर फ़ीट"),
    "km": ("kilometres", "किलोमीटर"),
    "min": ("minutes", "मिनट"),
    "hr": ("hours", "घंटे"),
    "%": ("percent", "प्रतिशत"),
}
MEASURE = re.compile(
    rf"{B}({NUM})\s?(sq\.?\s?ft|sqft|kms?\b|mins?\b|hrs?\b|%)",
    re.IGNORECASE,
)
RANGE = re.compile(rf"{B}(\d+)\s?[–—-]\s?(\d+){A}")
RATIO = re.compile(rf"{B}(\d+):(\d+){A}")
ORDINAL = re.compile(rf"{B}(\d+)(st|nd|rd|th)\b", re.IGNORECASE)
YEAR = re.compile(rf"(?<!₹){B}(19\d\d|20\d\d){A}")
PLAIN = re.compile(rf"{B}({NUM})")


def _measure_key(unit: str) -> str:
    u = unit.lower().replace(".", "").replace(" ", "")
    if u.startswith("sq"):
        return "sqft"
    if u.startswith("km"):
        return "km"
    if u.startswith("min"):
        return "min"
    if u.startswith("hr"):
        return "hr"
    return "%"


def to_spoken(
    text: str, numbers: str = "en", units: str | None = None, phones: str | None = None
) -> tuple[str, list[tuple[str, str]]]:
    """Returns (converted text, [(original, replacement)]) for every digit run replaced."""
    units = units or numbers
    phones = phones or numbers
    hi = numbers == "hi"
    fixes: list[tuple[str, str]] = []

    # Keep website / email addresses exactly as written.
    kept: list[str] = []

    def keep(m: re.Match) -> str:
        # Placeholder from the Unicode private-use area: no digits for later passes to touch.
        kept.append(m.group(0))
        return chr(0xE000 + len(kept) - 1)

    out = URL_OR_EMAIL.sub(keep, text or "")
    out = out.translate(_DEV_DIGITS)

    def sub(pattern: re.Pattern, fn) -> None:
        nonlocal out

        def repl(m: re.Match) -> str:
            new = fn(m)
            fixes.append((m.group(0).strip(), new))
            return new

        out = pattern.sub(repl, out)

    def phone(m: re.Match) -> str:
        prefix = m.group(1) or ""
        head = ""
        if "91" in prefix:
            head = ("प्लस नौ एक, " if phones == "hi" else "plus nine one, ")
        return f"{head}{digit_words(m.group(2), phones)}, {digit_words(m.group(3), phones)}"

    def money_word(word: str | None) -> str:
        if not word:
            return ""
        return " " + MONEY_UNITS[word.lower()][1 if hi else 0]

    sub(PHONE, phone)
    sub(CURRENCY, lambda m: f"{number_words(m.group(1), numbers)}{money_word(m.group(2))} {'रुपये' if hi else 'rupees'}")
    sub(AMOUNT, lambda m: f"{number_words(m.group(1), numbers)}{money_word(m.group(2))}")
    sub(MEASURE, lambda m: f"{number_words(m.group(1), numbers)} "
        f"{MEASURE_UNITS[_measure_key(m.group(2))][1 if units == 'hi' else 0]}")
    sub(RANGE, lambda m: f"{number_words(m.group(1), numbers)} {'से' if hi else 'to'} {number_words(m.group(2), numbers)}")
    sub(RATIO, lambda m: f"{number_words(m.group(1), numbers)} {number_words(m.group(2), numbers)}")
    sub(ORDINAL, lambda m: ordinal_words(int(m.group(1)), numbers))
    sub(YEAR, lambda m: year_words(int(m.group(1)), numbers))
    sub(PLAIN, lambda m: number_words(m.group(1), numbers))

    out = re.sub("[-]", lambda m: kept[ord(m.group(0)) - 0xE000], out)
    return out, fixes


# Which languages each spoken field uses: (numbers, units, phone numbers).
# Hinglish says phone numbers in English, as Indian ads do; Hindi scripts keep Hindi digits.
SPOKEN_LANGS = {
    ("english", "spoken"): ("en", "en", "en"),
    ("hindi", "spoken"): ("hi", "hi", "hi"),
    ("hinglish", "spoken"): ("hi", "en", "en"),
    ("hinglish", "spoken_roman"): ("en", "en", "en"),
}


def fix_segments(segments, language: str) -> list[str]:
    """In place: number words in `text` → digits; digits left in `spoken` /
    `spoken_roman` → words. Returns notes for the step details."""
    notes: list[str] = []
    for i, s in enumerate(segments, 1):
        new_text, fixes = words_to_digits(s.text)
        if fixes:
            s.text = new_text
            notes += [f"Segment {i} text: \"{a}\" → \"{b}\"" for a, b in fixes]
        for field in ("spoken", "spoken_roman"):
            value = getattr(s, field)
            if not value or (language, field) not in SPOKEN_LANGS:
                continue
            numbers, units, phones = SPOKEN_LANGS[(language, field)]
            new, fixes = to_spoken(value, numbers, units, phones)
            if fixes:
                setattr(s, field, new)
                notes += [f"Segment {i} {field}: \"{a}\" → \"{b}\"" for a, b in fixes]
    return notes
