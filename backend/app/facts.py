"""Project-facts question form: field list and validation (BUILD_SPEC.md →
"Project facts: file first, questions only if needed").

Stored shape (`projects.facts`): {field_key: str | None}.
- key present with a string → answered
- key present with None     → asked and skipped
- key absent                → never asked (only happens for ICP extra fields)
"""

import re

REQUIRED, OPTIONAL, EXTRA = "required", "optional", "extra"

FIELDS: list[dict] = [
    # Required
    {"key": "project_name", "group": REQUIRED, "label": "Project name",
     "placeholder": "e.g. Green Meadows"},
    {"key": "developer", "group": REQUIRED, "label": "Developer / builder name",
     "placeholder": "e.g. ABC Developers"},
    {"key": "location", "group": REQUIRED, "label": "Location (locality and city)",
     "placeholder": "e.g. Rajarhat, Kolkata"},
    {"key": "property_type", "group": REQUIRED, "label": "Property type and configurations",
     "placeholder": "e.g. 2 and 3 BHK apartments"},
    {"key": "highlights", "group": REQUIRED, "label": "Two or three highlights to mention",
     "placeholder": "e.g. 5 min from the metro, rooftop pool, large windows", "multiline": True},
    # Optional (each has a Skip button). Possession is optional: left out, the script says nothing about it.
    {"key": "possession", "group": OPTIONAL, "label": "Possession status or expected possession date",
     "placeholder": "e.g. Ready to move, or December 2028"},
    {"key": "price_payment", "group": OPTIONAL, "label": "Starting price and payment plan",
     "placeholder": "e.g. From ₹65 lakh, 20:80 plan", "multiline": True},
    {"key": "rera", "group": OPTIONAL, "label": "RERA registration number",
     "placeholder": "e.g. WBRERA/P/KOL/2025/001234"},
    {"key": "track_record", "group": OPTIONAL, "label": "Developer track record",
     "placeholder": "e.g. 25 years, 40 projects delivered", "multiline": True},
    {"key": "must_not_say", "group": OPTIONAL, "label": "Anything the script must not say",
     "placeholder": "e.g. Don't mention the price", "multiline": True},
    # "How to pronounce the project name" is a project setting (projects.pronunciation), not a fact.
    # Extra optional field by ICP
    {"key": "demand_data", "group": EXTRA, "label": "Documented rental or demand data",
     "placeholder": "Leave blank and the script will say nothing about returns", "multiline": True},
    {"key": "nri_support", "group": EXTRA, "label": "NRI support offered",
     "placeholder": "e.g. Remote booking, NRI home loans", "multiline": True},
    {"key": "views", "group": EXTRA, "label": "Views or natural surroundings",
     "placeholder": "e.g. Lake-facing towers, hill views from upper floors", "multiline": True},
]

FIELDS_BY_KEY = {f["key"]: f for f in FIELDS}
REQUIRED_KEYS = [f["key"] for f in FIELDS if f["group"] == REQUIRED]
# What the uploaded-file check reads: the required facts plus possession (read if present, never asked for).
CHECKED_KEYS = REQUIRED_KEYS + ["possession"]
OPTIONAL_KEYS = [f["key"] for f in FIELDS if f["group"] == OPTIONAL]
EXTRA_KEYS = [f["key"] for f in FIELDS if f["group"] == EXTRA]

LANGUAGES = {"english": "English", "hindi": "Hindi", "hinglish": "Hinglish"}

CTAS = {
    "whatsapp": "WhatsApp enquiry",
    "site_visit": "Site visit",
    "brochure": "Brochure",
    "pricing": "Pricing enquiry",
}

MAX_LEN = 2000

# --- Contact ---------------------------------------------------------------------------

CTAS_NEEDING_PHONE = {"whatsapp", "site_visit"}
_PHONE_RUN = re.compile(r"\+?\d[\d\s()-]{8,}\d")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_WEBSITE = re.compile(r"(?:https?://)?(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}(?:/\S*)?", re.IGNORECASE)


def has_indian_mobile(contact: str) -> bool:
    """A 10-digit Indian mobile number (starts 6–9), with or without +91 / 91 / 0."""
    for run in _PHONE_RUN.findall(contact):
        d = re.sub(r"\D", "", run)
        if len(d) == 12 and d.startswith("91"):
            d = d[2:]
        elif len(d) == 11 and d.startswith("0"):
            d = d[1:]
        if len(d) == 10 and d[0] in "6789":
            return True
    return False


def contact_problem(contact: str | None, cta: str | None) -> str | None:
    """None if the contact suits the call to action; otherwise a message for the field."""
    contact = contact or ""
    phone = has_indian_mobile(contact)
    if cta in CTAS_NEEDING_PHONE and not phone:
        return (
            f"{CTAS[cta]} needs a mobile number: 10 digits, with or without +91 "
            "(for example +91 90000 00000)."
        )
    if not (phone or _EMAIL.search(contact) or _WEBSITE.search(contact)):
        return "Enter a 10-digit mobile number (with or without +91), a website, or an email."
    return None


class FactsError(Exception):
    """Validation failed. `fields` maps field key → message for the user."""

    def __init__(self, fields: dict[str, str]):
        super().__init__("Some answers need attention.")
        self.fields = fields


def clean(value) -> str | None:
    if value is None:
        return None
    text = str(value).replace("\r\n", "\n").strip()
    return text or None


def _check(keys_required: list[str], keys_optional: list[str], raw: dict) -> dict:
    raw = raw or {}
    out: dict[str, str | None] = {}
    errors: dict[str, str] = {}
    for key in keys_required + keys_optional:
        value = clean(raw.get(key))
        if value and len(value) > MAX_LEN:
            errors[key] = f"Please keep this under {MAX_LEN} characters."
        elif key in keys_required and not value:
            errors[key] = "Please fill this in."
        out[key] = value
    if errors:
        raise FactsError(errors)
    return out


def validate_new_facts(raw: dict, icp: dict) -> dict:
    """First time the form is filled for a project: required + optional + this ICP's extras."""
    return _check(REQUIRED_KEYS, OPTIONAL_KEYS + list(icp["extra_fields"]), raw)


def missing_extras(existing: dict, icp: dict) -> list[str]:
    """ICP extra fields never asked for this project."""
    return [k for k in icp["extra_fields"] if k not in existing]


def merge_extras(existing: dict, raw: dict, icp: dict) -> tuple[dict, bool]:
    """Add this ICP's never-asked extra fields (answered or skipped). Returns (facts, changed)."""
    keys = missing_extras(existing, icp)
    if not keys:
        return existing, False
    added = _check([], keys, raw)
    return {**existing, **added}, True


def validate_supplement(raw: dict, missing: list[str]) -> dict:
    """Uploaded file missing some required facts: those fields only, all required."""
    return _check(list(missing), [], raw)


def validate_edit(raw: dict, existing: dict) -> dict:
    """'Edit project facts': same form, limited to fields already asked for this project."""
    asked_extras = [k for k in EXTRA_KEYS if k in existing]
    return _check(REQUIRED_KEYS, OPTIONAL_KEYS + asked_extras, raw)
