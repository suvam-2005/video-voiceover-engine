from datetime import date

from app.facts import REQUIRED_KEYS, validate_new_facts
from app.icps import ICPS_BY_ID
from app.pipeline.knowledge import render_knowledge_md

DAY = date(2026, 12, 4)
REQUIRED = {k: f"value for {k}" for k in REQUIRED_KEYS}


def render(raw, icp="first_time_buyer"):
    return render_knowledge_md(validate_new_facts(raw, ICPS_BY_ID[icp]), DAY)


def test_uses_schema_headings_and_required_values():
    md = render({**REQUIRED, "possession": "value for possession"})
    assert md.startswith("# VIDEO GENERATION KNOWLEDGE FILE")
    assert "# 1. PROJECT IDENTITY AND OVERVIEW" in md
    assert "- Project Name: value for project_name" in md
    assert "- Locality and City: value for location" in md
    assert "- Possession Status / Expected Possession: value for possession" in md
    assert "- Highlights to Mention: value for highlights" in md
    assert md.rstrip().endswith("# END OF VIDEO GENERATION KNOWLEDGE FILE")


def test_skipped_optional_written_as_not_available():
    md = render(REQUIRED)
    assert "- RERA Registration Number: Not Available" in md
    assert "- Starting Price and Payment Plan: Not Available" in md


def test_never_asked_extras_are_left_out():
    md = render(REQUIRED, icp="first_time_buyer")
    assert "Rental / Demand Data" not in md
    assert "NRI Support" not in md
    assert "13. VIEWS" not in md


def test_icp_extra_included_when_asked():
    md = render({**REQUIRED, "views": "Hill views"}, icp="second_home")
    assert "# 13. VIEWS AND LIFESTYLE ADVANTAGES" in md
    assert "- Views and Natural Surroundings: Hill views" in md


def test_source_block_marks_everything_as_advertised_claim():
    md = render({**REQUIRED, "track_record": "20 years"})
    assert "Verification Status: Advertised Claim" in md
    assert "Extraction Date: 2026-12-04" in md
    assert "- Previous Project Delivery Record: Claim Type: Developer Claim" in md
    assert "- Highlights to Mention: Claim Type: Marketing Claim" in md
    # skipped fields get no claim line
    assert "RERA Registration Number: Claim Type" not in md


def test_marketer_instructions_only_when_given():
    assert "MARKETER INSTRUCTIONS" not in render(REQUIRED)
    md = render({**REQUIRED, "must_not_say": "No price"})
    assert "# MARKETER INSTRUCTIONS" in md
    assert "- The script must not say: No price" in md


def test_pronunciation_is_not_part_of_the_file():
    # It's a project setting now; an old form answer is ignored by the form and the file.
    md = render({**REQUIRED, "pronunciation": "AH-bc"})
    assert "AH-bc" not in md and "pronounce" not in md.lower()


def test_multiline_answers_stay_inside_their_bullet():
    md = render({**REQUIRED, "highlights": "Metro nearby\nRooftop pool"})
    assert "- Highlights to Mention: Metro nearby\n  Rooftop pool" in md
