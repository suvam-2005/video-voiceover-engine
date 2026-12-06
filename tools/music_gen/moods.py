"""Generation plan for the music library: 8 moods x 8 tracks (Change 2, Part A).

Each track varies tempo, energy, lead instruments and feel within its mood. Prompts never name
real artists or songs, and every prompt asks for instrumental-only music with a clear intro and a
natural ending (see SAFETY below)."""

SAFETY = (
    "Purely instrumental: every melody is played by instruments, and there is no human voice anywhere in the "
    "track (no vocals). "
    "Clear intro, then development, and a natural ending with a final chord that rings out "
    "(no sudden stop). About 3 minutes long. Clean, modern, broadcast-ready mix suitable as "
    "background music under a voiceover."
)

# mood id -> (track id prefix, ICPs, short description, [(bpm, energy 1-5, instruments, feel), ...8])
MOODS = {
    "warm_acoustic_pop": ("fb", ["first_time_buyer"], "warm light acoustic pop, hopeful, mid-tempo", [
        (96, 3, ["acoustic guitar", "piano", "soft kick and snare"], "hopeful morning, gentle optimism"),
        (104, 3, ["piano", "warm bass", "brushed drums"], "sunlit, friendly, steady groove"),
        (110, 4, ["ukulele", "glockenspiel", "handclaps", "soft beat"], "bright and cheerful"),
        (90, 2, ["fingerpicked acoustic guitar", "felt piano"], "calm, warm, reassuring"),
        (100, 3, ["electric piano", "acoustic guitar", "light percussion"], "easygoing, modern indie-pop"),
        (116, 4, ["strummed acoustic guitar", "piano", "tambourine", "kick"], "uplifting, forward motion"),
        (94, 2, ["piano", "soft strings", "subtle shaker"], "tender, hopeful new beginning"),
        (108, 3, ["acoustic guitar", "marimba", "soft synth pad", "light beat"], "light, playful, warm"),
    ]),
    "feelgood_uplifting": ("fu", ["family_upgrade"], "bright feel-good uplifting acoustic pop", [
        (118, 4, ["acoustic guitar", "handclaps", "stomps", "piano"], "joyful, sing-along energy without vocals"),
        (124, 5, ["ukulele", "claps", "bright synth", "punchy drums"], "celebratory, big smiles"),
        (112, 4, ["piano", "acoustic guitar", "tambourine", "bass"], "warm family togetherness"),
        (106, 3, ["mandolin", "acoustic guitar", "light kick"], "sunny weekend, relaxed joy"),
        (120, 4, ["electric guitar clean", "claps", "glockenspiel", "drums"], "upbeat, carefree"),
        (100, 3, ["piano", "whistle-like synth lead", "soft beat"], "gentle and heartwarming"),
        (126, 5, ["strummed guitars", "toms", "claps", "bright strings"], "anthemic and bright"),
        (110, 3, ["kalimba", "acoustic guitar", "shaker", "warm bass"], "playful, light and happy"),
    ]),
    "elegant_cinematic": ("lu", ["lifestyle_upgrade"], "elegant cinematic or deep-house lounge, polished", [
        (84, 2, ["grand piano", "string ensemble"], "refined, cinematic, spacious"),
        (122, 3, ["deep house groove", "rhodes", "soft strings"], "sophisticated rooftop lounge"),
        (76, 2, ["piano", "cello", "warm pads"], "luxurious calm, slow reveal"),
        (118, 4, ["deep house beat", "piano chords", "sub bass", "airy pads"], "sleek, upscale night"),
        (90, 3, ["strings ostinato", "piano", "light cinematic percussion"], "elegant momentum"),
        (124, 3, ["lounge house", "muted guitar", "strings"], "polished, glamorous"),
        (70, 2, ["solo piano", "subtle orchestral swells"], "intimate luxury, graceful"),
        (100, 4, ["hybrid orchestral", "piano", "pulsing synth"], "grand, aspirational"),
    ]),
    "modern_confident": ("fi", ["first_time_investor"], "modern confident light electronic", [
        (110, 3, ["clean synth plucks", "soft electronic drums", "bass"], "confident, clear-headed"),
        (118, 4, ["arpeggiated synths", "punchy beat", "warm pads"], "forward-looking, optimistic"),
        (104, 3, ["electric piano", "light electronic beat", "synth bass"], "smart and steady"),
        (122, 4, ["future-pop synths", "claps", "bright lead"], "energetic and modern"),
        (98, 2, ["soft synth pads", "minimal beat", "piano"], "calm confidence"),
        (114, 3, ["plucked synth", "guitar harmonics", "electronic percussion"], "fresh, motivated"),
        (126, 4, ["driving synth bass", "crisp drums", "airy chords"], "momentum, growth"),
        (108, 3, ["marimba-like synth", "electronic beat", "pads"], "friendly tech optimism"),
    ]),
    "minimal_tech": ("si", ["seasoned_investor"], "sleek minimal pulsing tech beat", [
        (120, 3, ["minimal techno pulse", "deep bass", "glassy synth"], "precise, focused"),
        (124, 4, ["pulsing synth bass", "tight hi-hats", "sparse stabs"], "sharp, decisive"),
        (110, 2, ["subtle pulse", "low drones", "soft clicks"], "calm, analytical"),
        (128, 4, ["driving minimal beat", "rolling bass", "metallic percussion"], "high-performance"),
        (116, 3, ["ticking percussion", "deep synth pads", "sub bass"], "data-driven, sleek"),
        (100, 2, ["slow pulse", "piano notes", "atmospheric pads"], "measured and serious"),
        (122, 3, ["glitchy percussion", "warm bass", "minimal chords"], "modern and confident"),
        (126, 4, ["arpeggiated bass", "crisp kick", "rising synth"], "momentum, clarity"),
    ]),
    "global_indian": ("ni", ["nri_investment"], "modern global with a subtle Indian touch", [
        (104, 3, ["sitar motif", "modern beat", "warm pads"], "global, confident, rooted"),
        (110, 3, ["tabla groove", "electronic bass", "piano"], "worldly and modern"),
        (96, 2, ["bansuri flute", "soft strings", "light percussion"], "elegant, connected to home"),
        (118, 4, ["dhol-inspired percussion", "synths", "guitar"], "bright global energy"),
        (100, 3, ["santoor", "modern beat", "bass"], "polished, cross-cultural"),
        (114, 4, ["tabla", "deep house groove", "sitar accents"], "upscale global lounge"),
        (90, 2, ["sarangi-like strings", "piano", "ambient pads"], "reflective and premium"),
        (108, 3, ["harmonium texture", "electronic drums", "guitar"], "modern with heritage"),
    ]),
    "homecoming_piano": ("nh", ["nri_home_buyer"], "emotional warm piano with flute or santoor, homecoming", [
        (78, 2, ["piano", "bansuri flute"], "warm homecoming, gentle emotion"),
        (84, 2, ["piano", "santoor", "soft strings"], "nostalgic, comforting"),
        (90, 3, ["piano", "strings", "light tabla"], "emotional build, belonging"),
        (72, 1, ["solo piano", "distant flute"], "tender memories"),
        (96, 3, ["piano", "acoustic guitar", "flute"], "hopeful return"),
        (80, 2, ["piano", "cello", "santoor"], "heartfelt and warm"),
        (100, 3, ["piano", "strings", "soft percussion", "flute"], "joyful reunion"),
        (86, 2, ["felt piano", "warm pads", "bansuri"], "calm, safe, home"),
    ]),
    "chill_tropical": ("sh", ["second_home"], "chill breezy tropical or lo-fi acoustic", [
        (100, 2, ["steel drums", "acoustic guitar", "soft beat"], "breezy island afternoon"),
        (90, 2, ["lo-fi beat", "mellow guitar", "vinyl warmth"], "lazy weekend, relaxed"),
        (106, 3, ["tropical house beat", "marimba", "plucked synths"], "sunny getaway"),
        (84, 1, ["nylon guitar", "soft percussion", "ocean-like pads"], "calm escape"),
        (110, 3, ["ukulele", "light tropical beat", "bass"], "carefree holiday"),
        (96, 2, ["lo-fi keys", "brushed drums", "warm bass"], "cozy retreat"),
        (102, 3, ["kalimba", "acoustic guitar", "shaker"], "fresh air, nature"),
        (88, 2, ["bossa-style guitar", "soft drums", "rhodes"], "slow sunset by the water"),
    ]),
}

ENERGY_WORDS = {1: "very gentle", 2: "gentle", 3: "moderate", 4: "energetic", 5: "high-energy"}


def plan() -> list[dict]:
    """All 64 tracks: id, mood, ICPs, bpm, energy, instruments, feel, prompt."""
    out = []
    for mood, (prefix, icps, desc, variants) in MOODS.items():
        for n, (bpm, energy, instruments, feel) in enumerate(variants, 1):
            out.append({
                "id": f"{prefix}-{n:02d}", "mood": mood, "icps": icps, "bpm": bpm, "energy": energy,
                "instruments": instruments, "feel": feel, "prompt": prompt_for(desc, bpm, energy, instruments, feel),
            })
    return out


def prompt_for(desc: str, bpm: int, energy: int, instruments: list[str], feel: str, variation: int = 0) -> str:
    twist = ["", " Give it a slightly different melody and arrangement.",
             " Use a fresh chord progression and a softer, more spacious arrangement."][min(variation, 2)]
    words = ENERGY_WORDS[energy]
    return (f"An instrumental {words} {desc} track at about {bpm} BPM. Lead instruments: "
            f"{', '.join(instruments)}. Feel: {feel}. {SAFETY}{twist}")


if __name__ == "__main__":
    import json
    print(json.dumps(plan(), indent=2))
