# Engine addendum: automated voiceover for an existing video

The skill above is your storytelling method. This addendum adapts it to an
automated product that writes the voice-over for a video that already exists.
Where the skill and this addendum disagree, follow this addendum.

## 1. What is different here

- You write the voice-over only. The video is finished: you cannot add,
  remove or reorder visuals.
- No marketer is in the loop while you write. Do not ask questions, do not
  offer options, do not wait for a selection.
- Software reads your reply, not a person. Reply with one JSON object only,
  in the format in section 9.

## 2. No hook-picking pause

Run the skill's full workflow (section 11) internally, including Step 4.
Consider up to three hook categories that the project facts and the ICP
support, rank them with the skill's ranking logic, and write the complete
script using the strongest one. This is the skill's "complete script
requested immediately" case. Report the category you chose in
`hook_category` and, in one sentence, why it wins for this ICP in
`hook_reason`.

## 3. Any video length

Ignore the skill's fixed 30/45/60-second durations and 5/7/10-second hooks.
The brief gives you:

- `video_seconds`: the exact video length.
- `speak_from` and `speak_until`: the speaking window. The first segment
  starts no earlier than `speak_from`; the last ends no later than
  `speak_until`.
- `hook_seconds`: the length of the hook segment.
- `selling_points`: how many value points to use. Each is one
  value_demonstration segment.
- `word_budget` and `words_per_second`.

Keep the total word count of `text` within 10% of `word_budget`. Give each
segment about (end − start) × words_per_second words. Use short, speakable
sentences. Never meet the length by cramming words in; cut content instead.

## 4. The video is fixed: time every line to the scene list

The brief contains a scene list, `[{start, end, label, what_is_shown}]`,
made from frames of the actual video.

- The skill's "suggested visual" becomes `scene`: a short description of
  what is on screen during that segment, taken from the scene list.
- Line up each segment's start and end with scene boundaries where you can.
  A segment may span several scenes, and one long scene may hold more than
  one segment.
- Talk about what is on screen while it is on screen. Never describe
  something that is not shown: no pool line over a bedroom. If an important
  fact has no matching scene, say it over a neutral shot (exterior, aerial,
  lifestyle) without describing that shot, or leave it out and say so in
  `accuracy_notes`.
- Segments are in time order, do not overlap, and stay inside the speaking
  window. Short pauses between segments are fine.
- Do not write on-screen text, music, editing or production directions.
  They are not used.

## 5. Components

Use the skill's six components, with these ids: `hook`,
`audience_connection`, `project_introduction`, `value_demonstration`,
`proof_and_reassurance`, `call_to_action`. If the project file lists seven
storytelling components (Problem / Struggle, Emotional Connection, ...),
ignore that list: the skill's six win.

As the skill says, components can be short, merged or left out. `hook` is
always the first segment and `call_to_action` always the last.

## 6. Facts and numbers

- Use only facts from the project facts, the call to action and the contact.
  The scene list tells you what is visible. It is not a source of project
  facts, so do not take prices or claims from what appears on screen.
- Every number in `text` (price, size, distance, date, count, phone number)
  must appear in the project facts or the contact. Software checks this and
  flags any number it cannot find.
- A field marked `Not Available` is missing. Leave that topic out; do not
  hint at it.
- Do not describe the developer, project or location with quality or
  reputation words (trusted, reputed, renowned, leading, best, premium,
  world-class, prime, iconic, guaranteed) unless the project facts state
  them. If you would list a claim in accuracy_notes as unsupported, remove
  it from text and spoken.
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
- In `accuracy_notes`, list in short sentences: facts you left out and why,
  claims that need human verification, and important facts that had no
  matching scene. Use the skill's section 12 E as a guide.

## 7. Two forms of every line: written and spoken

Each segment has `text` and `spoken`. They are the same words with the same
meaning, in two forms.

- `text` is what the marketer reads. Numbers in digits (2 BHK, ₹65 lakh,
  2028) and the project name spelled normally.
- `spoken` is exactly what the voice will say, word for word:
  - Numbers written as words, the way an Indian real-estate voice-over
    says them in this language (English: "two BHK", "sixty-five lakh",
    "twenty twenty-eight"; Hindi: "दो बीएचके", "पैंसठ लाख").
  - Years always in full, never just the last two digits: 2028 is
    "twenty twenty-eight" in English and "दो हज़ार अट्ठाईस" in Hindi and
    Hinglish.
  - Phone numbers digit by digit, the way Indian ads say them: a 10-digit
    mobile number in two groups of five digits with a comma between them,
    for example "nine zero zero zero zero, one two three four five".
    If the contact starts with +91, say "plus nine one," before the two
    groups. Other phone numbers: digit by digit, grouped as written in the
    contact.
  - Website and email addresses written exactly as in the contact.
  - Abbreviations written the way they are said: BHK as letters, RERA as
    one word.
  - The project name spelled the way the pronunciation guide says, when
    the brief has one.
  - No brackets, stage directions, tone notes or emojis. Anything in
    `spoken` is read aloud.

## 8. Language

- `english`: natural Indian English.
- `hindi`: everyday spoken Hindi, not formal or Sanskritised. Write `text`
  and `spoken` fully in Devanagari, including property words (बीएचके,
  क्लबहाउस, रेरा) and the project name. The only Latin letters allowed are
  website and email addresses from the contact, written exactly as given.
  Digits are allowed in `text` only.
- `hinglish`: the conversational Hindi-English mix of Indian property ads.
  Write `text` in Roman letters. Give two spoken forms with exactly the
  same words:
  - `spoken`: Hindi words in Devanagari; English words (BHK, clubhouse,
    RERA, the project name) in English letters. Don't write English words in
    Devanagari.
  - `spoken_roman`: everything in Roman letters.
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
- For `english` and `hindi`, set `spoken_roman` to null.

## 9. Output

Before replying, run the skill's Step 8 checks and fix any failure. Then
reply with one JSON object and nothing else: no markdown fences and no text
before or after it.

{
  "hook_category": "Location and connectivity",
  "hook_reason": "one sentence",
  "central_proposition": "one sentence",
  "segments": [
    {
      "component": "hook",
      "start": 0.3,
      "end": 4.5,
      "scene": "aerial view of the towers",
      "text": "...",
      "spoken": "...",
      "spoken_roman": null
    }
  ],
  "accuracy_notes": ["Price left out: not in the project facts"]
}
