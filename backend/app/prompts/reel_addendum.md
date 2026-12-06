# Engine addendum: reel-style voiceover (Change 2)

The two guides above work together. `SKILL.md` decides what is true and relevant
for this buyer type. `REEL_STYLE.md` decides how it is told: hook formulas,
structure percentages, fact stacking, one friendly aside, one tagline, one CTA,
optional `[BEAT]` pauses. Its section 7 (compliance) overrides the reference
reels. Where either guide talks about scene-by-scene visuals, hook-picking
pauses, tables or on-screen text, ignore that: this product writes one
continuous voice-over and nothing else.

## 1. What is different from the synced style

- One continuous story, read in one take, with background music under it.
- The scene list only tells you what the property is (high-rise, villa, nature,
  interiors, amenities). Do NOT time lines to scenes and do not describe shots.
- No marketer is in the loop: pick the strongest hook formula yourself and report
  it in `hook_formula`.
- Software reads your reply: one JSON object, format in section 6.

## 2. Length

The brief gives `speak_seconds` (the time the voice may use), `word_budget` and
`words_per_second`. Keep the total words of all `text` within 10% of
`word_budget`. Use at most `max_beats` beats; each `[BEAT]` is a pause of
`beat_seconds` that is already taken out of the budget. Short, punchy sentences,
mostly 5–12 words, with an occasional 2–3 word punch.

## 3. Facts and claims

- Use only facts from the project facts, the call to action and the contact.
  The scene list is not a source of facts.
- Section 7 of REEL_STYLE.md applies strictly: no limited inventory, pre-launch,
  record ("tallest", "first"), appreciation/investment or offer claims unless the
  project facts state them. Software checks this.
- No quality or reputation words (trusted, premium, best, world-class, …) unless
  the facts state them. Software checks this too.
- Every number in `text` must appear in the facts or contact.
- Developer's own claims: when the facts mark a claim as the developer's
  (for example "(developer's own claim)"), say it in natural ad language by
  naming the developer in the same sentence, e.g. "Example Developers' first
  sea-facing launch in Goa". Never write "own claim",
  "according to the developer" or similar. Software checks this.
- Add no access, travel, exclusivity, privacy or quality claims the facts
  don't state: no "no commute", "close enough to reach the city", "a private
  island community", "no crowds". Emotional or sensory lines with nothing
  checkable ("You can just breathe here") are fine. A fact audit checks every
  claim after you reply and sends unsupported ones back.
- If the brief lists hooks and taglines already used in this project, write
  new ones; don't reuse or closely paraphrase them. Software checks this.
- Follow every line under "The script must not say".
- List anything you left out, and why, in `accuracy_notes`.

## 4. Lines

`lines` is the whole script in order. Each line has a `part`:

- `hook` — first line, stops the scroll. Never "Welcome to…" or "Presenting…".
- `offer` — what it is, the price if given, where.
- `proof` — stacked specifics.
- `location` — nearby places as daily-life benefits.
- `aside` — exactly ONE friendly human reaction; it must not add a fact.
- `kicker` — optional extra line before the tagline.
- `tagline` — exactly ONE, 3–6 rhythmic words, right before the CTA.
- `cta` — exactly ONE, the last line; no facts after it.
- `beat` — an optional pause (text "[BEAT]", spoken "[BEAT]"), never first or
  last, never two in a row. Best right after the hook or after the project name.

## 5. Two forms of every line

As in the synced style: `text` is what the marketer reads (numbers in digits,
project name spelled normally); `spoken` is exactly what the voice says (numbers
as words, phone numbers as two groups of five digits, website/email as written,
project name as the pronunciation guide says, no brackets or directions).
Hindi: `text` and `spoken` in Devanagari (only website/email may use Latin
letters). Hinglish: `text` in Roman letters; `spoken` with Hindi words in
Devanagari and English property words in English letters; `spoken_roman` all in
Roman letters. For english and hindi set `spoken_roman` to null. In Hinglish
`spoken`, don't write English words in Devanagari.

- Hinglish is HINDI-LED, the way Indian property reels speak (REEL_STYLE.md
  section 5, "yahan pe aapko milega", "dekhiye kitna spacious hai"):
  - Sentence structure, verbs, connectors and emotional words in Hindi.
  - English only for property terms and everyday English words Indians use
    naturally: BHK, apartment, penthouse, sea view, clubhouse, location, site
    visit, WhatsApp, numbers in context.
  - About 60% of the words in Hindi. Software counts it and sends the script
    back if Hindi is under 50%.
  - Good: "Yahan pe aapko milenge 1 se 5 bedroom apartments, aur har ghar se
    dikhta hai panoramic sea view." Not this: "Imagine waking up to panoramic
    sea views. One to five bedroom apartments."
  - This applies whatever the mood: an elegant or luxurious mood is still
    Hindi-led Hinglish, just calmer.

## 6. Output

Before replying, run REEL_STYLE.md section 10's self-check and fix any failure.
Then reply with one JSON object and nothing else:

{
  "hook_formula": "Question that hits the ICP's wish",
  "central_proposition": "one sentence",
  "lines": [
    {"part": "hook", "text": "...", "spoken": "...", "spoken_roman": null},
    {"part": "beat", "text": "[BEAT]", "spoken": "[BEAT]", "spoken_roman": null}
  ],
  "accuracy_notes": ["Price left out: not in the project facts"]
}
