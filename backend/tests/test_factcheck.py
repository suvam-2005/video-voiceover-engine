from app.pipeline.factcheck import extract_numbers, fact_values, unverified_numbers

FACTS = fact_values([
    "- Starting Price and Payment Plan: ₹65 lakh onwards, 20:80 plan\n"
    "- Property Type and Configurations: 2 and 3 BHK apartments\n"
    "- Possession: December 2028\n"
    "- Location: 10 minutes from the metro, 4.5 acres",
    "+91 90000 12345",
])


def values(text):
    return [f.value for f in extract_numbers(text)]


# --- digits -------------------------------------------------------------------------

def test_digits_always_count():
    assert values("2 and 3 BHK, ready in 2028") == ["2", "3", "2028"]


def test_commas_and_decimals_normalised():
    assert values("1,250 sq ft on 4.50 acres") == ["1250", "4.5"]


def test_devanagari_digits_converted():
    assert values("२ बीएचके, २०२८ तक") == ["2", "2028"]


def test_known_numbers_pass():
    assert unverified_numbers("2 and 3 BHK homes from ₹65 lakh, ready by 2028.", FACTS) == []


def test_unknown_digit_flagged():
    assert unverified_numbers("Just 5 minutes from the airport.", FACTS) == ["5"]


# --- phone numbers, websites, emails ------------------------------------------------

def test_phone_matches_with_or_without_country_code():
    assert unverified_numbers("WhatsApp 90000 12345 today", FACTS) == []
    assert unverified_numbers("Call +91-90000-12345", FACTS) == []


def test_wrong_phone_flagged():
    assert unverified_numbers("Call 90000 99999", FACTS) == ["90000 99999"]


def test_websites_and_emails_ignored():
    assert unverified_numbers("Visit www.tower99.in or mail sales2@abc99.com", FACTS) == []


# --- number words: only with a unit or countable thing ------------------------------

def test_ordinary_number_words_not_flagged():
    text = "One of the first homes you'll love. Once you see it, you'll know. Be the first one in."
    assert extract_numbers(text) == []
    assert unverified_numbers(text, FACTS) == []


def test_first_home_not_flagged():
    assert unverified_numbers("Your first home, one step closer.", FACTS) == []


def test_number_words_with_units_are_checked():
    assert values("sixty-five lakh") == ["65"]
    assert values("two BHK and three BHK") == ["2", "3"]
    assert values("ten minutes from the metro") == ["10"]
    assert values("twenty five percent") == ["25"]
    assert values("two hundred sq ft") == ["200"]
    assert values("one crore") == ["1"]
    assert values("forty floors and two towers") == ["40", "2"]


def test_numbers_joined_by_and_share_the_unit():
    assert values("two and three BHK") == ["2", "3"]
    assert values("do aur teen BHK") == ["2", "3"]
    assert values("दो या तीन बीएचके") == ["2", "3"]
    assert values("two and a half") == []  # no unit


def test_number_words_with_units_flagged_when_unknown():
    assert unverified_numbers("Only five minutes away, on twelve acres.", FACTS) == ["five minutes", "twelve acres"]
    assert unverified_numbers("Sixty-five lakh, ten minutes to the metro.", FACTS) == []


def test_hindi_number_words():
    assert values("दो बीएचके, दस मिनट") == ["2", "10"]
    assert values("ढाई करोड़") == ["2.5"]
    assert values("एक बार देखिए, एक नया घर") == []  # no unit → not a number


def test_roman_hindi_number_words():
    assert values("do BHK aur teen BHK") == ["2", "3"]
    assert values("bas das minute door") == ["10"]
    assert values("do baar socho") == []  # "do" not followed by a unit
