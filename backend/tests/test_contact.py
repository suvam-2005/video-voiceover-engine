import pytest

from app.facts import contact_problem, has_indian_mobile


@pytest.mark.parametrize("contact", [
    "9000012345", "90000 12345", "+91 90000 12345", "+91-90000-12345", "+919000012345",
    "919000012345", "09000012345", "WhatsApp: 90000 12345", "Call (+91) 90000-12345 or visit abc.in",
])
def test_mobile_numbers_accepted(contact):
    assert has_indian_mobile(contact)


@pytest.mark.parametrize("contact", [
    "phone", "12345", "90000 1234", "1234567890",  # too short / starts with 1
    "033 2345 6789",  # landline, not a mobile
    "+1 415 555 0100",
])
def test_not_mobile_numbers(contact):
    assert not has_indian_mobile(contact)


def test_word_phone_rejected_for_every_cta():
    for cta in ("whatsapp", "site_visit", "brochure", "pricing"):
        assert contact_problem("phone", cta) is not None


def test_whatsapp_and_site_visit_need_a_mobile():
    assert "WhatsApp enquiry needs a mobile number" in contact_problem("www.sample.in", "whatsapp")
    assert "Site visit needs a mobile number" in contact_problem("sales@sample.in", "site_visit")
    assert contact_problem("+91 90000 12345", "whatsapp") is None
    assert contact_problem("Call 90000 12345 or www.sample.in", "site_visit") is None


def test_brochure_and_pricing_accept_phone_website_or_email():
    for contact in ("90000 12345", "www.sample.in", "sample.co.in/brochure", "https://sample.in", "sales@sample.in"):
        assert contact_problem(contact, "brochure") is None
        assert contact_problem(contact, "pricing") is None
    assert contact_problem("our office", "pricing").startswith("Enter a 10-digit mobile number")
