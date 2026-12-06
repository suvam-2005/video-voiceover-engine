from app.pipeline.claims import allowed_groups, facts_values_text, unsupported_claims
from app.pipeline.script import ScriptIn, check_reply
from app.ai.json_call import ReplyError

FACTS_PLAIN = [
    "- Project Name: Sample Residency\n- Highlights to Mention: Rooftop pool; kids play area\n"
    "- Previous Project Delivery Record: Not Available"
]
NONE = allowed_groups(FACTS_PLAIN)


def test_plain_facts_allow_no_claim_words():
    assert NONE == set()


# --- English ------------------------------------------------------------------------

def test_english_claim_words_found():
    text = "A trusted developer brings you premium, world-class homes in a prime location. Guaranteed."
    assert unsupported_claims(text, NONE) == ["trusted", "premium", "world-class", "prime", "Guaranteed"]


def test_word_variants():
    assert unsupported_claims("A reputable builder, world class design, the finest homes", NONE) == [
        "reputable", "world class", "finest",
    ]
    assert unsupported_claims("Kolkata's number one address", NONE) == ["number one"]


def test_leading_as_verb_is_fine():
    assert unsupported_claims("A tree-lined path leading to the clubhouse", NONE) == []
    assert unsupported_claims("From a leading developer", NONE) == ["leading"]


def test_no_false_hits_inside_other_words():
    assert unsupported_claims("Primely? No: primer, bestow, premiums aside, trustee.", NONE) == []


# --- Hindi and Hinglish -------------------------------------------------------------

def test_hindi_claim_words_found():
    text = "भरोसेमंद डेवलपर का प्रतिष्ठित प्रोजेक्ट, बेस्ट लोकेशन पर।"
    assert unsupported_claims(text, NONE) == ["भरोसेमंद", "प्रतिष्ठित", "बेस्ट"]


def test_hindi_no_false_hit_inside_word():
    assert unsupported_claims("बदनामी नहीं, सिर्फ सच्चाई।", NONE) == []  # contains नामी


def test_hinglish_claim_words_found():
    assert unsupported_claims("Ek bharosemand builder ka behtareen project", NONE) == ["bharosemand", "behtareen"]


# --- allowed when the facts state it ------------------------------------------------

def test_word_stated_in_facts_is_allowed_in_any_language():
    allowed = allowed_groups(["- Highlights to Mention: Premium finishes; trusted by 5,000 families"])
    assert allowed == {"premium", "trusted"}
    assert unsupported_claims("प्रीमियम फिनिश, भरोसेमंद डेवलपर", allowed) == []
    assert unsupported_claims("Premium finishes in a prime spot", allowed) == ["prime"]


def test_schema_labels_do_not_unlock_words():
    md = "# 17. SPECIAL PROJECT DIFFERENTIATORS\n- Premium Units: Not Available\n- Premium Location:\n- Landmark Address: Not Applicable"
    assert facts_values_text([md]) == ""
    assert allowed_groups([md]) == set()


# --- triggers the retry with the exact reason ---------------------------------------

def _script(text, spoken):
    seg = lambda c, s, e, t, sp: {"component": c, "start": s, "end": e, "scene": "", "text": t, "spoken": sp, "spoken_roman": None}
    return ScriptIn.model_validate({"hook_category": "x", "segments": [
        seg("hook", 0.3, 4, text, spoken), seg("call_to_action", 4, 8, "Call now", "Call now"),
    ]})


def test_claim_word_triggers_retry_with_reason():
    try:
        check_reply(_script("From a trusted developer", "From a trusted developer"),
                    language="english", project_name=None, pronunciation=None, allowed_claims=NONE)
    except ReplyError as e:
        assert e.problems == [
            'Segment 1: "trusted" is a quality or reputation word that the project facts don\'t state. '
            "Remove it from text and spoken."
        ]
    else:
        raise AssertionError("expected ReplyError")


def test_claim_word_allowed_by_facts_passes():
    check_reply(_script("Premium finishes", "Premium finishes"), language="english",
                project_name=None, pronunciation=None, allowed_claims={"premium"})
