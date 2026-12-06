"""Phase 6 downloads: file names and the script text file."""

import re
import unicodedata

ICP_SHORT = {
    "first_time_buyer": "FirstTimeBuyer",
    "family_upgrade": "FamilyUpgrade",
    "lifestyle_upgrade": "LifestyleUpgrade",
    "first_time_investor": "FirstTimeInvestor",
    "seasoned_investor": "SeasonedInvestor",
    "nri_investment": "NRIInvestment",
    "nri_home_buyer": "NRIHomeBuyer",
    "second_home": "SecondHome",
}
LANGUAGE_NAME = {"english": "English", "hindi": "Hindi", "hinglish": "Hinglish"}


def safe_part(text: str) -> str:
    """Project name → one filename-safe word: punctuation and spaces dropped, letters in any script kept.
    'Seabreeze Heights (Phase 2)' → 'SeabreezeHeightsPhase2'."""
    # Letters, combining marks (Hindi vowel signs are marks, not "word" characters) and digits make words;
    # everything else separates them.
    words: list[str] = []
    current = ""
    for ch in unicodedata.normalize("NFC", text or ""):
        if unicodedata.category(ch)[0] in "LMN":
            current += ch
        elif current:
            words.append(current)
            current = ""
    if current:
        words.append(current)
    joined = "".join(w[:1].upper() + w[1:] for w in words)
    return joined[:60] or "Project"


def ascii_fallback(name: str) -> str:
    """For the plain `filename=` of Content-Disposition (browsers that ignore `filename*`)."""
    folded = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    stem, dot, ext = folded.rpartition(".")
    stem = re.sub(r"[^A-Za-z0-9_-]+", "", stem) or "video"
    return f"{stem}{dot}{ext}" if dot else stem


def file_base(project_name: str, icp: str, language: str, version: int,
              *, voice: str, form: str, keep_original: bool, clash: bool, mood: str | None = None) -> str:
    """'Seabreeze_FirstTimeBuyer_Hindi_v6'; with a chosen Mood: 'Seabreeze_SecondHome_English_Luxurious_v1'.
    When that version already has an output, the voice and sound setting are added so names don't clash:
    'Seabreeze_FirstTimeBuyer_Hindi_v6_Puck_VoiceOnly'."""
    mood_part = f"_{safe_part(mood.title())}" if mood and mood != "auto" else ""
    base = (f"{safe_part(project_name)}_{ICP_SHORT.get(icp, safe_part(icp))}_{LANGUAGE_NAME.get(language, language)}"
            f"{mood_part}_v{version}")
    if form == "spoken_roman":
        base += "_Roman"
    if clash:
        base += f"_{voice}_{'WithOriginalSound' if keep_original else 'VoiceOnly'}"
    return base


def timestamp(seconds: float) -> str:
    m, s = divmod(max(0.0, seconds), 60)
    return f"{int(m):02d}:{s:04.1f}"


def script_text(*, project_name: str, icp_name: str, language: str, version: int, voice: str,
                form_label: str | None, duration_s: float, segments: list[dict]) -> str:
    """Clean text file: header, then each line's timestamps and written form (the exact wording voiced)."""
    m, s = divmod(round(duration_s), 60)
    voice_line = f"Voice: {voice}" + (f" ({form_label})" if form_label else "")
    lines = [
        f"{project_name} — {icp_name} — {LANGUAGE_NAME.get(language, language)} — version {version}",
        f"{voice_line} · Video length {m}:{s:02d}",
        "",
    ]
    for seg in sorted(segments, key=lambda x: x["start"]):
        end = seg["start"] + seg.get("final_s", seg["end"] - seg["start"])
        lines += [f"[{timestamp(seg['start'])} – {timestamp(end)}]", seg["text"].strip(), ""]
    return "\n".join(lines).rstrip() + "\n"
