#!/usr/bin/env python
"""Report stance-extraction recall before and after the expanded cue list (#201)."""

from __future__ import annotations

import json

from med_research.pipeline.evidence_workspace.extraction import (
    CONTRADICTION_TERMS,
    LEGACY_CONTRADICTION_TERMS,
)
from med_research.pipeline.evidence_workspace.stance_benchmark import evaluate_stance


def main() -> int:
    report = {
        "legacy_cues": evaluate_stance(cues=LEGACY_CONTRADICTION_TERMS),
        "expanded_cues": evaluate_stance(cues=CONTRADICTION_TERMS),
    }
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
