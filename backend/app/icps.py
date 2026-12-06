"""The 8 residential ICPs (BUILD_SPEC.md → ICP list), stored as a fixed list."""

import json
from pathlib import Path

_PATH = Path(__file__).parent / "prompts" / "icps.json"

ICPS: list[dict] = json.loads(_PATH.read_text(encoding="utf-8"))
ICPS_BY_ID: dict[str, dict] = {icp["id"]: icp for icp in ICPS}
