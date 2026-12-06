"""Ready example requests (one source for Swagger, the console's API tester and examples/*.json).

    docker compose exec -T api python -m app.v1.examples    # rewrites examples/*.json (run from the host)

The project is Seabreeze Residences by Example Developers in Goa: a FICTIONAL sample, not a real
project or developer. Possession is left out (it is optional), so the script says nothing about it.
The contact is a placeholder number: replace it with your own before any real use.
"""

import copy
import json
import sys
from pathlib import Path

UPLOAD_PLACEHOLDER = "upl_REPLACE_WITH_YOUR_UPLOAD_ID"
TEST_CONTACT = "+91 90000 00000"

FACTS = {
    "project_name": "Seabreeze Residences",
    "developer": "Example Developers",
    "location": "Candolim, Goa",
    "property_type": "2 and 3 BHK apartments and 4 BHK penthouses with private pools, 180 homes "
                     "across three mid-rise buildings",
    "highlights": "Sea views from every home; rooftop infinity pool; the beach a short walk away; clubhouse with "
                  "gym and co-working space; the first sea-facing project by Example Developers in Goa "
                  "(developer's own claim)",
}

MINIMAL = {
    "upload_id": UPLOAD_PLACEHOLDER,
    "icp": "second_home",
    "language": "hinglish",
    "project": {"facts": FACTS},
    "cta": "whatsapp",
    "contact": TEST_CONTACT,
}

FULL = {
    "upload_id": UPLOAD_PLACEHOLDER,
    "icp": "lifestyle_upgrade",
    "language": "hinglish",
    "project": {
        "name": "Seabreeze",
        "facts": {**FACTS, "possession": None, "price_payment": None, "rera": None, "track_record": None, "must_not_say": None,
                  "views": None},
    },
    "cta": "whatsapp",
    "contact": TEST_CONTACT,
    "voice": "Kore",
    "pronunciation": 'Candolim = "kan-DOH-lim"',
    "style": "reel",
    "mood": "luxurious",
    "hinglish_style": "devanagari_mix",
    "music": "auto",
    "mode": "final",
    "keep_original_audio": False,
    "instruction": "Mention the private pools early.",
    "callback_url": "https://example.com/hooks/voiceover",
    "client_reference": "seabreeze/full-example",
    "idempotency_key": "seabreeze-full-example-001",
}


def _with(base: dict, **changes) -> dict:
    out = copy.deepcopy(base)
    out.update(changes)
    return out


EXAMPLES: dict[str, dict] = {
    "minimal": {"label": "Minimal request (only the required fields)", "body": MINIMAL},
    "full": {"label": "Full request (every field)", "body": FULL},
    "hindi": {"label": "Hindi reel, warm mood", "body": _with(MINIMAL, language="hindi", icp="nri_home_buyer",
                                                              mood="warm")},
    "hinglish": {"label": "Hinglish reel, luxurious mood", "body": _with(MINIMAL, icp="lifestyle_upgrade",
                                                                         mood="luxurious",
                                                                         pronunciation='Candolim = "kan-DOH-lim"')},
    "music_off": {"label": "Music off (voice only, original sound kept)", "body": _with(MINIMAL, music="none",
                                                                                         mood="calm")},
    "preview": {"label": "Preview first (listen, then approve or regenerate)",
                "body": _with(MINIMAL, mode="preview", mood="luxurious", icp="lifestyle_upgrade")},
    "synced": {"label": "Synced style (line by line, no music)", "body": _with(MINIMAL, style="synced")},
}

FILES = {name: f"request_{name}.json" for name in EXAMPLES}


def write(folder: Path) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    for name, ex in EXAMPLES.items():
        path = folder / FILES[name]
        path.write_text(json.dumps(ex["body"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        out.append(path)
    return out


if __name__ == "__main__":
    # Print one example (python -m app.v1.examples minimal) or all as {file: body} JSON.
    if len(sys.argv) > 1:
        print(json.dumps(EXAMPLES[sys.argv[1]]["body"], ensure_ascii=False, indent=2))
    else:
        print(json.dumps({FILES[n]: e["body"] for n, e in EXAMPLES.items()}, ensure_ascii=False, indent=2))
