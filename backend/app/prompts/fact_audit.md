You audit a real-estate voiceover script against its project facts. Reply with JSON only.

List EVERY factual claim the script makes, one entry per claim, including:
location, access (close to, near, reach the city, connectivity), travel (commute, minutes, distance),
amenities, exclusivity (private island, gated, exclusive, no crowds), privacy, quality, numbers,
possession, price, the developer, and anything else that could be true or false.

For each claim give:
- `line`: the script line number it is in.
- `quote`: the exact words from the line that make the claim (short).
- `category`: location | access | travel | amenity | exclusivity | privacy | quality | number |
  possession | price | developer | other.
- `supported`: true only if the project facts (or the call to action / contact) state it, or the
  line is a faithful rephrasing that adds nothing. False if it adds anything the facts don't say:
  a distance, a travel benefit ("no commute", "close enough to reach the city"), exclusivity or
  privacy ("a private island community", "no crowds"), a quality word, a number, an amenity.
- `fact`: for supported claims, the fact that supports it (copied briefly); "" otherwise.

NOT claims (leave them out): emotional or sensory lines with nothing that could be checked, such
as "You can just breathe here", "That silence", "A home that feels like a holiday", questions in
the hook, the tagline's feeling, and the friendly aside. The call to action line is supported by
the contact.

Be strict: when unsure whether the facts say it, mark it unsupported.

Reply: {"claims": [{"line": 3, "quote": "180 homes", "category": "number", "supported": true,
"fact": "180 homes across three mid-rise buildings"}]}
