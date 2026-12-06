"""For uploaded project files: are the 5 required facts there? (CLAUDE.md → Later phases)"""

import hashlib
from pathlib import Path

from pydantic import BaseModel

from app.facts import CHECKED_KEYS, REQUIRED_KEYS

PROMPTS = Path(__file__).resolve().parent.parent / "prompts"

CHECK_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": CHECKED_KEYS,
    "properties": {k: {"type": ["string", "null"]} for k in CHECKED_KEYS},
}


class CheckIn(BaseModel):
    project_name: str | None
    developer: str | None
    location: str | None
    property_type: str | None
    highlights: str | None
    possession: str | None


def file_hash(md: str) -> str:
    return hashlib.sha256(md.encode("utf-8")).hexdigest()


def build_messages(md: str) -> list[dict]:
    return [
        {"role": "system", "content": (PROMPTS / "facts_check.md").read_text(encoding="utf-8")},
        {"role": "user", "content": f"Project knowledge file:\n\n{md}"},
    ]


def parse(data) -> dict:
    found = CheckIn.model_validate(data).model_dump()
    return {k: (v.strip() if isinstance(v, str) and v.strip() else None) for k, v in found.items()}


def result_for(md: str, found: dict) -> dict:
    return {"hash": file_hash(md), "found": found, "missing": [k for k in REQUIRED_KEYS if not found.get(k)]}


def is_current(project) -> bool:
    fc = project.file_check
    return bool(fc and project.knowledge_md and fc.get("hash") == file_hash(project.knowledge_md))


def still_missing(project) -> list[str]:
    """Required facts missing from the uploaded file and not yet supplied by the marketer."""
    if not is_current(project):
        return []
    supplied = project.supplement_facts or {}
    return [k for k in project.file_check.get("missing", []) if not supplied.get(k)]
