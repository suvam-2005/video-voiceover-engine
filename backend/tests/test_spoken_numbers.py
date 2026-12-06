import pytest

from app.pipeline.factcheck import words_to_digits
from app.pipeline.spoken_numbers import HI_0_99, fix_segments, hindi_int, to_spoken
from app.pipeline.script import ScriptIn


def en(text):
    return to_spoken(text, "en", "en")[0]


def hi(text):
    return to_spoken(text, "hi", "hi")[0]


def hinglish(text):  # Hinglish `spoken`: Hindi numbers, English units
    return to_spoken(text, "hi", "en")[0]


# --- English (also Hinglish spoken_roman) -------------------------------------------

@pytest.mark.parametrize("text, spoken", [
    ("Homes from ₹65 lakh", "Homes from sixty-five lakh rupees"),
    ("Just ₹1.2 crore", "Just one point two crore rupees"),
    ("Rs. 45,00,000 onwards", "forty-five lakh rupees onwards"),
    ("₹4,500 per sq ft", "four thousand five hundred rupees per sq ft"),
    ("Starting 45 lakh", "Starting forty-five lakh"),
    ("Possession in December 2028", "Possession in December twenty twenty-eight"),
    ("Ready by 2030.", "Ready by twenty thirty."),
    ("Since 2005", "Since two thousand and five"),
    ("Since 1998", "Since nineteen ninety-eight"),
    ("Spacious 2 BHK homes", "Spacious two BHK homes"),
    ("2 and 3 BHK", "two and three BHK"),
    ("2-3 BHK", "two to three BHK"),
    ("1,250 sq ft", "one thousand two hundred and fifty square feet"),
    ("1250 sq. ft.", "one thousand two hundred and fifty square feet."),
    ("Ready by 2030, and 2, 3 or 4 BHK.", "Ready by twenty thirty, and two, three or four BHK."),
    ("2-3 BHK.", "two to three BHK."),
    ("Just 5 km from the airport", "Just five kilometres from the airport"),
    ("10 mins to the metro", "ten minutes to the metro"),
    ("12 minutes away", "twelve minutes away"),
    ("4.5 acres", "four point five acres"),
    ("A 20:80 plan", "A twenty eighty plan"),
    ("The 1st phase", "The first phase"),
    ("40% open space", "forty percent open space"),
])
def test_english(text, spoken):
    assert en(text) == spoken


@pytest.mark.parametrize("text, spoken", [
    ("Call 9000012345", "Call nine zero zero zero zero, one two three four five"),
    ("WhatsApp 90000 12345", "WhatsApp nine zero zero zero zero, one two three four five"),
    ("Call +91 90000 12345 now", "Call plus nine one, nine zero zero zero zero, one two three four five now"),
    ("Call +91-90000-12345", "Call plus nine one, nine zero zero zero zero, one two three four five"),
])
def test_english_phone_two_groups_of_five(text, spoken):
    assert en(text) == spoken


def test_websites_and_emails_untouched():
    text = "Visit www.tower99.in or write to sales2@abc99.com"
    assert en(text) == text
    assert hi("देखिए www.tower99.in, 2 मिनट में") == "देखिए www.tower99.in, दो मिनट में"


def test_words_already_spoken_are_left_alone():
    text = "Sixty-five lakh, ready by twenty twenty-eight."
    assert to_spoken(text, "en") == (text, [])


# --- Hindi ---------------------------------------------------------------------------

def test_hindi_table_spot_checks():
    assert [HI_0_99[i] for i in (5, 28, 45, 65, 99)] == ["पाँच", "अट्ठाईस", "पैंतालीस", "पैंसठ", "निन्यानबे"]
    assert hindi_int(100) == "एक सौ"
    assert hindi_int(1250) == "एक हज़ार दो सौ पचास"
    assert hindi_int(4500000) == "पैंतालीस लाख"
    assert hindi_int(12000000) == "एक करोड़ बीस लाख"


@pytest.mark.parametrize("text, spoken", [
    ("₹45 लाख से शुरू", "पैंतालीस लाख रुपये से शुरू"),
    ("₹65 lakh से", "पैंसठ लाख रुपये से"),
    ("₹1.5 करोड़", "डेढ़ करोड़ रुपये"),
    ("₹2.5 करोड़", "ढाई करोड़ रुपये"),
    ("₹3.5 करोड़", "साढ़े तीन करोड़ रुपये"),
    ("दिसंबर 2028 तक", "दिसंबर दो हज़ार अट्ठाईस तक"),
    ("२०२८ तक", "दो हज़ार अट्ठाईस तक"),
    ("2 बीएचके", "दो बीएचके"),
    ("1250 sq ft", "एक हज़ार दो सौ पचास स्क्वायर फ़ीट"),
    ("सिर्फ 5 km", "सिर्फ पाँच किलोमीटर"),
    ("10 मिनट", "दस मिनट"),
    ("15 mins", "पंद्रह मिनट"),
    ("40% खुली जगह", "चालीस प्रतिशत खुली जगह"),
    ("कॉल करें +91 90000 12345", "कॉल करें प्लस नौ एक, नौ शून्य शून्य शून्य शून्य, एक दो तीन चार पाँच"),
    ("पहला 1st फेज़", "पहला पहला फेज़"),
])
def test_hindi(text, spoken):
    assert hi(text) == spoken


# --- Hinglish ------------------------------------------------------------------------

def test_hinglish_spoken_hindi_numbers_english_units():
    assert hinglish("दो aur 3 BHK, ₹45 lakh से शुरू") == "दो aur तीन BHK, पैंतालीस लाख रुपये से शुरू"
    assert hinglish("Metro से 5 km, 10 mins") == "Metro से पाँच kilometres, दस minutes"
    assert hinglish("1250 sq ft") == "एक हज़ार दो सौ पचास square feet"
    assert hinglish("December 2028 तक ready") == "December दो हज़ार अट्ठाईस तक ready"


def test_hinglish_spoken_phone_numbers_in_english():
    # Hinglish says phone numbers in English (two groups of five); Hindi scripts keep Hindi digits.
    assert to_spoken("कॉल करें +91 90000 12345", "hi", "en", "en")[0] == (
        "कॉल करें plus nine one, nine zero zero zero zero, one two three four five"
    )
    s = ScriptIn.model_validate({"hook_category": "x", "segments": [
        _seg("कॉल करें 90000 12345, ₹45 लाख", "Call karein 90000 12345"), _seg("x", "x"),
    ]})
    fix_segments(s.segments, "hinglish")
    assert s.segments[0].spoken == "कॉल करें nine zero zero zero zero, one two three four five, पैंतालीस लाख रुपये"
    assert s.segments[0].spoken_roman == "Call karein nine zero zero zero zero, one two three four five"
    h = ScriptIn.model_validate({"hook_category": "x", "segments": [_seg("कॉल करें 90000 12345"), _seg("x")]})
    fix_segments(h.segments, "hindi")
    assert h.segments[0].spoken == "कॉल करें नौ शून्य शून्य शून्य शून्य, एक दो तीन चार पाँच"


def test_hinglish_roman_is_english():
    roman = to_spoken("Do BHK, ₹45 lakh se shuru, December 2028 tak, 5 km door", "en", "en")[0]
    assert roman == "Do BHK, forty-five lakh rupees se shuru, December twenty twenty-eight tak, five kilometres door"


# --- `text`: number words → digits --------------------------------------------------

@pytest.mark.parametrize("text, fixed", [
    ("Spacious two BHK homes", "Spacious 2 BHK homes"),
    ("Do aur teen BHK apartments", "2 aur 3 BHK apartments"),
    ("Starting sixty-five lakh", "Starting 65 lakh"),
    ("Chaalis paanch lakh se", "Chaalis 5 lakh se"),  # "chaalis" isn't in the word list; flagged by the number check
    ("दो बीएचके, दस मिनट दूर", "2 बीएचके, 10 मिनट दूर"),
    ("ढाई करोड़ से शुरू", "2.5 करोड़ से शुरू"),
    ("Ten minutes to the metro, twelve acres", "10 minutes to the metro, 12 acres"),
])
def test_text_number_words_become_digits(text, fixed):
    assert words_to_digits(text)[0] == fixed


@pytest.mark.parametrize("text, fixed", [
    ("call karein plus nine one, nine zero zero zero zero, zero zero zero zero zero.",
     "call karein +91 90000 00000."),
    ("WhatsApp nine zero zero zero zero zero zero zero zero zero", "WhatsApp 90000 00000"),
    ("Dial nine-zero-zero-zero-zero, zero-zero-zero-zero-zero now", "Dial 90000 00000 now"),
])
def test_text_phone_said_as_words_becomes_digits(text, fixed):
    assert words_to_digits(text)[0] == fixed


def test_text_short_digit_word_runs_untouched():
    text = "One, two, three bedrooms and one two three steps"  # fewer than 7 digit words in a row
    assert words_to_digits(text)[0] == text


def test_text_ordinary_words_untouched():
    for text in ("One of the first homes", "Your first home, one step closer", "Ek baar dekhiye", "do baar socho"):
        assert words_to_digits(text) == (text, [])


# --- applied to a script ------------------------------------------------------------

def _seg(spoken, roman=None, text="x"):
    return {"component": "hook", "start": 0.3, "end": 4, "scene": "", "text": text, "spoken": spoken, "spoken_roman": roman}


def test_fix_segments_converts_and_reports():
    s = ScriptIn.model_validate({"hook_category": "x", "segments": [
        _seg("2 BHK, ₹45 लाख", "2 BHK, ₹45 lakh", text="Do BHK, ₹45 lakh"), _seg("Call now", "Call now"),
    ]})
    notes = fix_segments(s.segments, "hinglish")
    assert s.segments[0].text == "2 BHK, ₹45 lakh"
    assert s.segments[0].spoken == "दो BHK, पैंतालीस लाख रुपये"
    assert s.segments[0].spoken_roman == "two BHK, forty-five lakh rupees"
    assert sorted(notes) == sorted([
        'Segment 1 text: "Do" → "2"',
        'Segment 1 spoken: "2" → "दो"',
        'Segment 1 spoken: "₹45 लाख" → "पैंतालीस लाख रुपये"',
        'Segment 1 spoken_roman: "2" → "two"',
        'Segment 1 spoken_roman: "₹45 lakh" → "forty-five lakh rupees"',
    ])
    assert fix_segments(s.segments, "hinglish") == []  # nothing left to fix
