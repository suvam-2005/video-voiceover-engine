"""Script quality checks shared by the reel and synced styles.

- Specifics: count numbers written in digits AND in words ("two hundred and twelve").
- Developer's own claims: when the facts mark a claim as the developer's, the script must name the
  developer in the same sentence, in natural ad language ("Example Developers' first sea-facing launch…"),
  never "own claim" / "according to the developer".
- Hook and tagline variety: hooks and taglines used in the project's last 5 jobs go into the brief
  as "don't reuse", and near-duplicates are sent back.
- Fact audit: one small Qwen call lists every factual claim and maps it to the facts; a rule-based
  guard adds common unsupported access / exclusivity claims the model might miss. Unsupported claims
  are rewritten or removed, then audited again.
"""

import re
from difflib import SequenceMatcher
from pathlib import Path

from sqlalchemy import func, select

from app.ai.json_call import call_json
from app.pipeline.claims import facts_values_text

PROMPTS = Path(__file__).resolve().parent.parent / "prompts"

# --- specifics: numbers in digits and in words -------------------------------------------------

NUMBER_WORDS = {
    # English
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
    "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty", "thirty",
    "forty", "fifty", "sixty", "seventy", "eighty", "ninety", "hundred", "thousand", "million", "billion",
    "lakh", "lakhs", "crore", "crores", "dozen",
    # Hinglish (Roman); "do" (two) is left out: it is also the English word
    "ek", "teen", "chaar", "paanch", "chhe", "saat", "aath", "nau", "das", "bees", "tees", "chaalis",
    "pachaas", "sau", "hazaar", "hazar",
    # Hindi (Devanagari)
    "एक", "दो", "तीन", "चार", "पाँच", "पांच", "छह", "छः", "सात", "आठ", "नौ", "दस", "बीस", "तीस", "चालीस",
    "पचास", "सौ", "हज़ार", "हजार", "लाख", "करोड़",
}
_JOIN = {"and", "to", "or", "-", "से", "और"}
_TOKEN = re.compile(r"[\wऀ-ॿ]+(?:-[\wऀ-ॿ]+)*|-", re.U)


def number_word_runs(text: str) -> int:
    """How many numbers are written in words: "One to five bedroom" = 1, "two hundred and twelve" = 1."""
    runs, in_run, pending_join = 0, False, False
    for tok in _TOKEN.findall(text.lower()):
        parts = tok.split("-")
        if all(p in NUMBER_WORDS for p in parts if p):
            if not in_run:
                runs += 1
            in_run, pending_join = True, False
        elif in_run and tok in _JOIN and not pending_join:
            pending_join = True
        else:
            in_run, pending_join = False, False
    return runs


_DIGITS = re.compile(r"\d+(?:[.,:]\d+)*")


def count_specifics(text: str) -> int:
    """Numbers in digits plus numbers in words (each run of number words counts once)."""
    return len(_DIGITS.findall(text)) + number_word_runs(text)


# --- developer's own claims ----------------------------------------------------------------------

DEVELOPER_MARK = re.compile(
    r"\(\s*(?:the\s+)?developer['’]?s?\s+(?:own\s+)?claim\s*\)|\(\s*(?:as\s+)?claimed\s+by\s+the\s+developer\s*\)|"
    r"\(\s*developer\s+claim\s*\)", re.I)
CLUMSY_ATTRIBUTION = re.compile(
    r"\bown claim\b|\bdeveloper['’]?s? claim|\baccording to (?:the )?(?:developer|builder)\b|\bas claimed by\b|"
    r"\bclaims? to be\b|\b(?:developer|builder) (?:says|claims)\b", re.I)
RECORD_WORDS = {"first", "only", "largest", "tallest", "biggest", "highest", "best", "longest", "most"}
_STOP = {"the", "a", "an", "of", "on", "in", "at", "to", "for", "and", "with", "by", "its", "is", "are", "this",
         "that", "from", "as", "be", "our", "your"}
_WORD = re.compile(r"[a-z0-9ऀ-ॿ]+(?:-[a-z0-9ऀ-ॿ]+)*")
_LABEL_PREFIX = re.compile(r"^\s*[-*]?\s*[^:\n]{1,60}:\s*")


def developer_claims(sources: list[str]) -> list[str]:
    """Claims the facts mark as the developer's own, e.g. "the first sea-facing project in Goa"."""
    out: list[str] = []
    for src in sources:
        for piece in re.split(r"[;\n]", src or ""):
            if DEVELOPER_MARK.search(piece):
                claim = DEVELOPER_MARK.sub("", piece)
                claim = _LABEL_PREFIX.sub("", claim, count=1) if ":" in claim[:60] else claim
                claim = claim.strip(" .,-*")
                if claim and claim not in out:
                    out.append(claim)
    return out


def developer_name(developer: str | None, sources: list[str]) -> str | None:
    if developer:
        return developer.strip()
    for src in sources:
        m = re.search(r"Developer[^:\n]*:\s*([^\n(]+)", src or "", re.I)
        if m and m.group(1).strip() and "not available" not in m.group(1).lower():
            return m.group(1).strip(" .*")
    return None


def _tokens(text: str) -> list[str]:
    return [w for w in _WORD.findall(text.lower()) if w not in _STOP and len(w) > 2 or w in RECORD_WORDS]


def _mentions(sentence: str, claim: str, common: set[str]) -> bool:
    """Does the sentence state the claim? Needs the claim's record word (first, only, …) if it has one,
    and at least half of its distinctive words (words that aren't the project or location name)."""
    have = set(_tokens(sentence))
    claim_toks = _tokens(claim)
    records = [w for w in claim_toks if w in RECORD_WORDS]
    if records and not any(r in have for r in records):
        return False
    distinctive = [w for w in claim_toks if w not in common] or claim_toks
    hits = sum(1 for w in distinctive if w in have)
    return hits >= max(1, (len(distinctive) + 1) // 2)


def attribution_problems(text: str, *, developer: str | None, claims: list[str],
                         common_words: set[str] | None = None) -> list[str]:
    """Problems with how a line states the developer's own claims (empty = fine)."""
    problems: list[str] = []
    if CLUMSY_ATTRIBUTION.search(text):
        problems.append('Attribute developer claims in natural ad language by naming the developer in the same '
                        f'sentence (e.g. "{developer or "the developer"}\'s first …"); never write "own claim", '
                        '"according to the developer" or similar.')
    if not claims or not developer:
        return problems
    common = common_words or set()
    for sentence in re.split(r"(?<=[.!?।])\s+", text):
        for claim in claims:
            if _mentions(sentence, claim, common) and developer.lower() not in sentence.lower():
                problems.append(f'"{sentence.strip()}" states the developer\'s own claim ("{claim}") without naming '
                                f'{developer} in the same sentence. Say it naturally, e.g. "{developer}\'s first …".')
                break
    return problems


# --- hook and tagline variety --------------------------------------------------------------------

RECENT_JOBS = 5


def _norm(text: str) -> str:
    return " ".join(_WORD.findall((text or "").lower()))


def near_duplicate(a: str, b: str) -> bool:
    na, nb = _norm(a), _norm(b)
    if not na or not nb:
        return False
    if na == nb or SequenceMatcher(None, na, nb).ratio() >= 0.8:
        return True
    ta, tb = set(na.split()), set(nb.split())
    return len(ta & tb) >= 3 and len(ta & tb) / len(ta | tb) >= 0.6


def variety_problems(hook: str | None, tagline: str | None, avoid: dict | None) -> list[str]:
    avoid = avoid or {}
    out = []
    for kind, new in (("hook", hook), ("tagline", tagline)):
        if not new:
            continue
        for old in avoid.get(f"{kind}s") or []:
            if near_duplicate(new, old):
                out.append(f'The {kind} "{new}" is too close to one this project already used ("{old}"). '
                           f"Write a new {kind}.")
                break
    return out


def avoid_section(avoid: dict | None) -> list[str]:
    avoid = avoid or {}
    hooks, tags = avoid.get("hooks") or [], avoid.get("taglines") or []
    if not hooks and not tags:
        return []
    out = ["", "## Already used in this project (don't reuse these)",
           "Write a NEW hook and tagline: don't reuse or closely paraphrase any of these."]
    out += [f'- Hook: "{h}"' for h in hooks] + [f'- Tagline: "{t}"' for t in tags]
    return out


def openers_from(script: dict) -> tuple[list[str], list[str]]:
    hooks, tags = [], []
    for l in script.get("lines") or []:
        if l.get("part") == "hook":
            hooks.append(l.get("text", ""))
        elif l.get("part") == "tagline":
            tags.append(l.get("text", ""))
    if not script.get("lines"):
        hooks += [s.get("text", "") for s in script.get("segments") or [] if s.get("component") == "hook"]
    return hooks, tags


async def recent_openers(job, project) -> dict:
    """Hooks and taglines of this job's earlier versions and the project's last 5 other jobs.
    Console: same project. API: same caller + same project name."""
    from app.db import SessionLocal
    from app.models import Job, Project, ScriptVersion

    async with SessionLocal() as session:
        q = select(ScriptVersion.job_id, ScriptVersion.script).join(Job, Job.id == ScriptVersion.job_id)
        if job.source == "api":
            q = q.join(Project, Project.id == Job.project_id).where(
                Job.api_client == job.api_client, func.lower(Project.name) == (project.name or "").lower())
        else:
            q = q.where(Job.project_id == job.project_id)
        rows = (await session.execute(q.order_by(ScriptVersion.created_at.desc()).limit(100))).all()
    other_jobs: list = []
    hooks: list[str] = []
    tags: list[str] = []
    for job_id, script in rows:
        if job_id != job.id:
            if job_id not in other_jobs:
                if len(other_jobs) >= RECENT_JOBS:
                    continue
                other_jobs.append(job_id)
        h, t = openers_from(script or {})
        hooks += [x for x in h if x and x not in hooks]
        tags += [x for x in t if x and x not in tags]
    return {"hooks": hooks[:12], "taglines": tags[:12]}


# --- fact audit ----------------------------------------------------------------------------------

CATEGORIES = ["location", "access", "travel", "amenity", "exclusivity", "privacy", "quality", "number",
              "possession", "price", "developer", "other"]
AUDIT_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["claims"],
    "properties": {"claims": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["line", "quote", "category", "supported", "fact"],
        "properties": {
            "line": {"type": "integer"}, "quote": {"type": "string"},
            "category": {"type": "string", "enum": CATEGORIES},
            "supported": {"type": "boolean"}, "fact": {"type": "string"},
        }}}},
}

# Rule-based guard: (category, pattern in the script, what the facts must contain to support it).
GUARD = [
    ("travel", r"\bno commut\w*|\bcommut\w*", r"commut"),
    ("access", r"\bclose (?:enough )?to\b|\breach the city\b|\bminutes? (?:from|to|away)\b|\bwell[- ]connected\b|"
               r"\bconnectivity\b|\bdrive (?:from|to)\b", r"\bclose to\b|\bnear\b|\bminutes?\b|\bmin\b|\bkm\b|connect"),
    ("exclusivity", r"\bno crowds?\b|\bcrowd\w*", r"crowd"),
    ("exclusivity", r"\bprivate island\b", r"private island"),
    ("exclusivity", r"\bexclusive\b|\bgated\b|\bsecluded\b|\bprivate (?:beach|community|enclave)\b",
     r"exclusive|gated|secluded|private (?:beach|community|enclave)"),
]


def guard_claims(lines: list[str], facts_text: str) -> list[dict]:
    facts = (facts_text or "").lower()
    out = []
    for i, text in enumerate(lines, 1):
        for category, pattern, support in GUARD:
            m = re.search(pattern, text, re.I)
            if m and not re.search(support, facts, re.I):
                out.append({"line": i, "quote": m.group(0), "category": category, "supported": False, "fact": "",
                            "source": "rule"})
    return out


def audit_messages(lines: list[str], facts_md: str, contact: str, cta_label: str) -> list[dict]:
    numbered = "\n".join(f"{i}. {t}" for i, t in enumerate(lines, 1))
    user = (f"## Project facts\n\n{facts_md.strip()}\n\n## Call to action\n{cta_label}; contact: {contact}\n\n"
            f"## Script lines\n{numbered}\n")
    return [{"role": "system", "content": (PROMPTS / "fact_audit.md").read_text(encoding="utf-8")},
            {"role": "user", "content": user}]


def parse_audit(data, n_lines: int) -> list[dict]:
    claims = []
    for c in (data or {}).get("claims") or []:
        line = int(c.get("line") or 0)
        if 1 <= line <= n_lines and c.get("quote"):
            claims.append({"line": line, "quote": str(c["quote"]).strip(), "category": c.get("category", "other"),
                           "supported": bool(c.get("supported")), "fact": str(c.get("fact") or "").strip(),
                           "source": "audit"})
    return claims


async def audit(lines: list[str], *, facts_md: str, facts_text: str, contact: str, cta_label: str,
                on_result=None, chat_fn=None) -> tuple[list[dict], list]:
    """Every factual claim in the lines, each marked supported or not. Returns (claims, ChatResults)."""
    kwargs = {"chat_fn": chat_fn} if chat_fn else {}
    claims, results = await call_json(
        audit_messages(lines, facts_md, contact, cta_label), json_schema=AUDIT_SCHEMA, schema_name="fact_audit",
        parse=lambda d: parse_audit(d, len(lines)), on_result=on_result, temperature=0, max_tokens=3000, **kwargs)
    for g in guard_claims(lines, facts_values_text([facts_text])):
        same = [c for c in claims if c["line"] == g["line"] and g["quote"].lower() in c["quote"].lower()]
        if same:
            for c in same:
                c["supported"], c["source"] = False, "audit+rule"
        else:
            claims.append(g)
    return claims, results


def unsupported(claims: list[dict]) -> list[dict]:
    return [c for c in claims if not c["supported"]]


def fix_section(bad: list[dict]) -> str:
    items = "\n".join(f'- Line {c["line"]}: "{c["quote"]}" ({c["category"]})' for c in bad)
    return ("\n\n## Fact audit: fix these claims\nThe project facts do not support these claims. Rewrite each one so it "
            "says only what the facts say, or remove it. Emotional or sensory lines with no factual claim are fine. "
            "Keep every other line as it is, keep the same parts and roughly the same length, and keep all rules. "
            f"Reply with the whole script in the same JSON format.\n{items}\n")


def audit_detail(claims: list[dict], fixed: list[dict], rounds: int, notes: list[str] | None = None) -> str:
    out = []
    for c in claims:
        mark = "✓" if c["supported"] else "✗"
        why = f" — facts: {c['fact']}" if c["supported"] and c["fact"] else (" — not in the facts" if not c["supported"]
                                                                               else "")
        out.append(f"{mark} line {c['line']} [{c['category']}] “{c['quote']}”{why}")
    if fixed:
        out.append("")
        out.append(f"Rewritten or removed ({rounds} fix round{'s' if rounds != 1 else ''}):")
        out += [f"- line {c['line']}: “{c['quote']}” ({c['category']})" for c in fixed]
    out += [f"⚠ {n}" for n in notes or []]
    return "\n".join(out)


def claim_context(facts: dict | None, sources: list[str], supplement: dict | None = None,
                  found: dict | None = None) -> dict | None:
    """What the attribution check needs: the developer's name, the claims the facts mark as the developer's
    own, and the project/location words (so they alone don't count as stating a claim). None = nothing to check."""
    facts, supplement, found = facts or {}, supplement or {}, found or {}
    claims = developer_claims(sources)
    if not claims:
        return None
    dev = developer_name(facts.get("developer") or supplement.get("developer") or found.get("developer"), sources)
    common: set[str] = set()
    for key in ("project_name", "location"):
        common |= set(_tokens(facts.get(key) or supplement.get(key) or found.get(key) or ""))
    return {"developer": dev, "claims": claims, "common_words": common}


MAX_FIX_ROUNDS = 2


async def audit_and_fix(*, lines_of, fix, facts_md: str, facts_text: str, contact: str, cta_label: str,
                        script, on_result=None, chat_fn=None) -> tuple[object, dict, list]:
    """Audit the script; rewrite unsupported claims (up to MAX_FIX_ROUNDS) and audit again.
    `lines_of(script)` → the script's line texts; `fix(script, bad_claims)` → the rewritten script.
    Returns (script, report, ChatResults). report = {claims, fixed, rounds, remaining}."""
    all_results: list = []
    fixed: list[dict] = []
    rounds = 0
    notes: list[str] = []
    while True:
        try:
            claims, results = await audit(lines_of(script), facts_md=facts_md, facts_text=facts_text,
                                          contact=contact, cta_label=cta_label, on_result=on_result, chat_fn=chat_fn)
            all_results += results
        except Exception as e:  # noqa: BLE001 — the audit must never fail the video: fall back to the rules
            claims = guard_claims(lines_of(script), facts_values_text([facts_text]))
            notes.append(f"The AI fact audit didn't answer ({type(e).__name__}); only the rule checks ran.")
        bad = unsupported(claims)
        if not bad or rounds >= MAX_FIX_ROUNDS:
            break
        try:
            new = await fix(script, bad)
        except Exception as e:  # noqa: BLE001 — keep the script; what's left is reported as a warning
            notes.append(f"Rewriting the unsupported claims failed ({type(e).__name__}).")
            break
        fixed += bad
        rounds += 1
        script = new
    return script, {"claims": claims, "fixed": fixed, "rounds": rounds, "remaining": unsupported(claims),
                    "notes": notes}, all_results


def audit_summary(report: dict) -> str:
    n, fixed, left = len(report["claims"]), len(report["fixed"]), len(report["remaining"])
    if left:
        return f"{n} claims checked; {left} still not in the facts after {report['rounds']} rewrites"
    if fixed:
        return f"{n} claims checked; {fixed} unsupported claim(s) rewritten or removed"
    return f"{n} claims checked, all supported by the facts"


# --- Hinglish: Hindi-led -------------------------------------------------------------------------

HINDI_MIN = 0.50      # below this a Hinglish script is sent back
HINDI_TARGET = 0.60   # what the rules ask for
_DEVA = re.compile(r"[ऀ-ॿ]")
_SPOKEN_WORD = re.compile(r"[A-Za-zऀ-ॿ]+(?:['’-][A-Za-zऀ-ॿ]+)*")
# Common English words a writer may still put in Devanagari: counted as English, not Hindi.
ENGLISH_IN_DEVANAGARI = {
    "बीएचके", "अपार्टमेंट", "अपार्टमेंट्स", "पेंटहाउस", "पेंटहाउसेस", "क्लबहाउस", "लोकेशन", "वीकेंड", "रेसिडेंशियल",
    "रेज़िडेंशियल", "अड्रेस", "एड्रेस", "साइट", "विज़िट", "विजिट", "व्हाट्सएप", "व्हाट्सऐप", "प्रोजेक्ट", "मॉडर्न",
    "अमेनिटीज़", "अमेनिटीज", "कन्फ़िगरेशन", "कन्फ़िगरेशन्स", "साइज़", "रूल्स", "व्यू", "व्यूज़", "स्काईलाइन", "पूल",
    "पूल्स", "बेडरूम", "रिज़ॉर्ट", "रिसॉर्ट", "स्टाइल", "लिविंग", "बिल्डिंग", "बिल्डिंग्स", "टावर", "टावर्स", "फ्लैट",
    "फ्लैट्स", "स्पेस", "स्पेशियस", "प्राइवेट", "प्रीमियम", "लाइफ़स्टाइल", "होम", "होम्स", "कॉल", "नंबर", "सिग्नेचर",
    "पैनोरमिक", "मिड-राइज़", "डेवलपर", "ऑफ़रिंग", "लॉन्च", "टू", "थ्री", "फोर", "फाइव", "सिक्स", "वन", "पॉइंट",
}


def neutral_words(*names: str | None) -> set[str]:
    """Names that are neither Hindi nor English choices (project, developer, location, pronunciations)."""
    out: set[str] = set()
    for n in names:
        out |= {w.lower() for w in _SPOKEN_WORD.findall(n or "")}
    return out


def _counted(spoken_lines: list[str], neutral: set[str] | None) -> list[str]:
    """The words that count: not numbers (either language) and not names."""
    neutral = neutral or set()
    return [w for line in spoken_lines for w in _SPOKEN_WORD.findall(line or "")
            if w.lower() not in NUMBER_WORDS and w.lower() not in neutral and w.lower() not in {"plus"}]


def hindi_share(spoken_lines: list[str], neutral: set[str] | None = None) -> float | None:
    """Share of the voiced words that are Hindi: words in Devanagari, minus common English words written
    in Devanagari. Numbers and names (project, developer, location) don't count either way.
    None when there are no words."""
    words = _counted(spoken_lines, neutral)
    if not words:
        return None
    hindi = sum(1 for w in words if _DEVA.search(w) and w not in ENGLISH_IN_DEVANAGARI)
    return round(hindi / len(words), 2)


def devanagari_share(spoken_lines: list[str], neutral: set[str] | None = None) -> float | None:
    """Share of the voiced words written in Devanagari (what the voice reads as Hindi)."""
    words = _counted(spoken_lines, neutral)
    return round(sum(1 for w in words if _DEVA.search(w)) / len(words), 2) if words else None


def hinglish_problems(spoken_lines: list[str], neutral: set[str] | None = None) -> list[str]:
    share = hindi_share(spoken_lines, neutral)
    if share is None or share >= HINDI_MIN:
        return []
    return [f"This Hinglish script is only {round(share * 100)}% Hindi; it must be Hindi-led (about "
            f"{round(HINDI_TARGET * 100)}% Hindi words). Write the sentence structure, verbs, connectors and "
            "emotional words in Hindi, like \"yahan pe aapko milega\", \"dekhiye kitna spacious hai\"; keep "
            "English only for property terms and everyday English words (BHK, apartment, penthouse, sea view, "
            "clubhouse, location, site visit, WhatsApp). In `spoken`, Hindi words in Devanagari, English words "
            "in English letters."]


def script_hindi_share(script: dict, project=None) -> float | None:
    """hindi_share stored with the script, or worked out for older scripts (Hindi and Hinglish only)."""
    if script.get("language") not in ("hinglish", "hindi"):
        return None
    if script.get("hindi_share") is not None:
        return script["hindi_share"]
    rows = script.get("lines") or script.get("segments") or []
    return hindi_share([r.get("spoken", "") for r in rows if r.get("part") != "beat"],
                       neutral_for(project) if project is not None else None)


def neutral_for(project, project_name: str | None = None) -> set[str]:
    """Names in this project that don't count towards the Hindi share."""
    facts = getattr(project, "facts", None) or {}
    sup = getattr(project, "supplement_facts", None) or {}
    found = (getattr(project, "file_check", None) or {}).get("found") or {}
    pick = lambda k: facts.get(k) or sup.get(k) or found.get(k)  # noqa: E731
    sounds = [s for _, s in __import__("app.pipeline.script", fromlist=["x"]).pronunciation_entries(
        getattr(project, "pronunciation", None), project_name or pick("project_name"))]
    return neutral_words(project_name, pick("project_name"), pick("developer"), pick("location"), *sounds)
