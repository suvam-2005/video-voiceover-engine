import pytest

from app.facts import (
    EXTRA_KEYS,
    OPTIONAL_KEYS,
    REQUIRED_KEYS,
    FactsError,
    merge_extras,
    missing_extras,
    validate_edit,
    validate_new_facts,
)
from app.icps import ICPS, ICPS_BY_ID

REQUIRED = {k: f"value for {k}" for k in REQUIRED_KEYS}


def test_eight_icps_with_focus_hints():
    assert [i["number"] for i in ICPS] == list(range(1, 9))
    assert all(i["focus"] for i in ICPS)
    for icp in ICPS:
        assert set(icp["extra_fields"]) <= set(EXTRA_KEYS)


def test_icp_extra_fields_match_spec():
    extras = {i["number"]: set(i["extra_fields"]) for i in ICPS}
    assert extras[4] == extras[5] == {"demand_data"}
    assert extras[6] == {"demand_data", "nri_support"}
    assert extras[7] == {"nri_support"}
    assert extras[8] == {"views"}
    assert extras[1] == extras[2] == extras[3] == set()


def test_new_facts_requires_all_required_fields():
    raw = {**REQUIRED, "developer": "   ", "location": None}
    with pytest.raises(FactsError) as e:
        validate_new_facts(raw, ICPS_BY_ID["first_time_buyer"])
    assert set(e.value.fields) == {"developer", "location"}


def test_new_facts_marks_skipped_optional_and_icp_extras_as_asked():
    facts = validate_new_facts({**REQUIRED, "rera": " ABC123 "}, ICPS_BY_ID["nri_investment"])
    assert facts["rera"] == "ABC123"
    for k in OPTIONAL_KEYS:
        assert k in facts  # asked, even if skipped
    assert facts["price_payment"] is None
    assert "demand_data" in facts and "nri_support" in facts
    assert "views" not in facts  # never asked for this ICP


def test_too_long_answer_rejected():
    with pytest.raises(FactsError) as e:
        validate_new_facts({**REQUIRED, "highlights": "x" * 2001}, ICPS_BY_ID["first_time_buyer"])
    assert "highlights" in e.value.fields


def test_only_missing_icp_extra_is_asked_later():
    facts = validate_new_facts(REQUIRED, ICPS_BY_ID["first_time_investor"])  # asks demand_data
    assert missing_extras(facts, ICPS_BY_ID["seasoned_investor"]) == []
    assert missing_extras(facts, ICPS_BY_ID["nri_investment"]) == ["nri_support"]

    merged, changed = merge_extras(facts, {"nri_support": "Remote booking"}, ICPS_BY_ID["nri_investment"])
    assert changed and merged["nri_support"] == "Remote booking"
    _, changed_again = merge_extras(merged, {}, ICPS_BY_ID["nri_investment"])
    assert not changed_again


def test_skipping_a_later_extra_still_counts_as_asked():
    facts = validate_new_facts(REQUIRED, ICPS_BY_ID["first_time_buyer"])
    merged, changed = merge_extras(facts, {}, ICPS_BY_ID["second_home"])
    assert changed and "views" in merged and merged["views"] is None
    assert missing_extras(merged, ICPS_BY_ID["second_home"]) == []


def test_edit_keeps_asked_extras_only_and_rechecks_required():
    facts = validate_new_facts(REQUIRED, ICPS_BY_ID["second_home"])
    edited = validate_edit({**REQUIRED, "views": "Lake", "nri_support": "ignored"}, facts)
    assert edited["views"] == "Lake"
    assert "nri_support" not in edited
    with pytest.raises(FactsError):
        validate_edit({**REQUIRED, "project_name": ""}, facts)
