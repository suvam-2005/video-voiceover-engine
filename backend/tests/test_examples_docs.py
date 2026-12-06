"""Examples, optional-field defaults, Swagger and the console form's API parity. No paid calls."""

import json
from pathlib import Path

import pytest

from app.main import app
from app.v1.examples import EXAMPLES, FILES
from app.v1.request import validate
from tests.test_api_v1 import body
from tests.test_review import run


def v(b, caller="tester"):
    """Validate with a clean DB pool per event loop (the upload lookup touches the database)."""
    return run(validate(b, caller))

EXAMPLES_DIR = Path("/examples")


def test_example_files_match_the_examples_module():
    """examples/*.json are written from app.v1.examples (python -m app.v1.examples); they must not drift."""
    if not EXAMPLES_DIR.exists():
        pytest.skip("examples/ is not mounted")
    for name, ex in EXAMPLES.items():
        on_disk = json.loads((EXAMPLES_DIR / FILES[name]).read_text(encoding="utf-8"))
        assert on_disk == ex["body"], f"{FILES[name]} is out of date: rerun python -m app.v1.examples"


@pytest.mark.parametrize("name", list(EXAMPLES))
def test_every_example_is_valid_apart_from_the_upload_placeholder(name):
    _, errors = v(EXAMPLES[name]["body"])
    assert set(errors) == {"upload_id"}, errors  # the placeholder upload id is the only thing to replace


def test_examples_recommend_hindi_or_hinglish():
    langs = {ex["body"]["language"] for ex in EXAMPLES.values()}
    assert langs <= {"hindi", "hinglish"} and "hinglish" == EXAMPLES["minimal"]["body"]["language"]


def test_full_example_uses_every_field():
    from app.v1.request import TOP_FIELDS
    full = EXAMPLES["full"]["body"]
    assert set(full) | {"video_url"} == TOP_FIELDS  # one video source: upload_id here


OPTIONAL_DEFAULTS = {
    "voice": None, "pronunciation": None, "instruction": None, "callback_url": None, "client_reference": None,
    "idempotency_key": None, "style": "reel", "mood": "auto", "music": "auto", "keep_original_audio": False,
}


@pytest.mark.parametrize("field", list(OPTIONAL_DEFAULTS))
def test_optional_fields_left_out_or_null_use_the_default(field):
    left_out = {k: x for k, x in body().items() if k != field}
    req, errors = v(left_out)
    assert not errors, errors
    req_null, errors = v({**left_out, field: None})
    assert not errors, errors
    for r in (req, req_null):
        assert getattr(r, field) == OPTIONAL_DEFAULTS[field]


def test_music_and_sound_defaults_follow_the_style():
    req, _ = v(body(style="synced", music=None, keep_original_audio=None))
    assert (req.music, req.keep_original_audio) == ("none", True)


@pytest.mark.parametrize("field", ["icp", "language", "cta", "contact", "project"])
def test_required_fields_are_really_required(field):
    _, errors = v({k: x for k, x in body().items() if k != field})
    assert field in errors


def test_unknown_or_misspelled_fields_are_refused():
    _, errors = v(body(moood="calm", project={"facts": {**body()["project"]["facts"], "developr": "X"}}))
    assert "Unknown field" in errors["moood"] and "Unknown fact" in errors["project.facts.developr"]


def test_swagger_has_the_key_box_and_the_examples():
    spec = app.openapi()
    assert spec["components"]["securitySchemes"]["APIKeyHeader"] == {
        "type": "apiKey", "in": "header", "name": "X-API-Key",
        "description": "Your API key (one of the keys in API_KEYS on the server)."}
    post = spec["paths"]["/v1/voiceovers"]["post"]
    assert post["security"] == [{"APIKeyHeader": []}]
    content = post["requestBody"]["content"]["application/json"]
    assert set(content["examples"]) == set(EXAMPLES) and "mood" in content["schema"]["properties"]


def test_console_form_saves_voice_and_instruction(tmp_path):
    from tests.test_review import cleanup, client, make_job, run

    async def go():
        pid, jid = await make_job(tmp_path)
        try:
            c = await client()
            base = {"icp": "first_time_buyer", "language": "hinglish", "cta": "site_visit",
                    "contact": "+91 90000 00000", "style": "reel", "music": "auto", "mood": "warm"}
            r = await c.post(f"/jobs/{jid}/inputs", json={**base, "voice": "Puck", "instruction": "Pools early."})
            assert r.status_code == 200 and (r.json()["voice_override"], r.json()["instruction"]) == ("Puck",
                                                                                                    "Pools early.")
            r = await c.post(f"/jobs/{jid}/inputs", json={**base, "voice": "Nobody"})
            assert r.status_code == 422 and "voice" in r.json()["detail"]["fields"]
            r = await c.post(f"/jobs/{jid}/inputs", json=base)  # left out = default voice, no direction
            assert (r.json()["voice_override"], r.json()["instruction"]) == (None, None)
        finally:
            await cleanup(pid, jid)

    run(go())


# --- possession is optional --------------------------------------------------------------------

def _facts(**over):
    f = {k: x for k, x in body()["project"]["facts"].items() if k != "possession"}
    return {**f, **over}


@pytest.mark.parametrize("facts", [_facts(), _facts(possession=None), _facts(possession=""), _facts(possession="  ")])
def test_possession_left_out_null_or_blank_is_fine(facts):
    req, errors = v(body(project={"facts": facts}))
    assert not errors, errors
    assert req.facts["possession"] is None  # nothing about possession goes into the script


def test_possession_still_used_when_given():
    req, _ = v(body(project={"facts": _facts(possession="Ready to move")}))
    assert req.facts["possession"] == "Ready to move"


def test_possession_is_optional_in_the_console_form_tool_definitions_and_file_check():
    from app.facts import CHECKED_KEYS, FIELDS_BY_KEY, OPTIONAL_KEYS, REQUIRED_KEYS, validate_new_facts
    from app.icps import ICPS_BY_ID
    from app.pipeline import filecheck
    from app.pipeline.knowledge import render_knowledge_md
    from app.v1.tool_defs import request_schema

    assert FIELDS_BY_KEY["possession"]["group"] == "optional" and "possession" in OPTIONAL_KEYS
    assert "possession" not in REQUIRED_KEYS and len(REQUIRED_KEYS) == 5
    facts = validate_new_facts(_facts(), ICPS_BY_ID["second_home"])  # the console form's check
    assert facts["possession"] is None
    assert "Possession Status / Expected Possession: Not Available" in render_knowledge_md(facts)
    schema = request_schema()["properties"]["project"]["properties"]["facts"]
    assert "possession" not in schema["required"] and schema["properties"]["possession"]["type"] == ["string", "null"]
    # Uploaded files: possession is read when present but never counted as missing.
    assert "possession" in CHECKED_KEYS
    found = {k: "x" for k in REQUIRED_KEYS} | {"possession": None}
    assert filecheck.result_for("md", found)["missing"] == []
