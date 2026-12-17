"""评测中台：目录、用例形态、离线 gate。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest


CURRENT_FILE = Path(__file__).resolve()
BACKEND_DIR = CURRENT_FILE.parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.eval_hub.catalog import LAYERS, PROFILES, resolve_layers  # noqa: E402
from app.eval_hub.hub import run_eval_hub  # noqa: E402
from app.eval_hub.paths import TRIP_LIVE_CASES  # noqa: E402
from app.eval_hub.runners.trip_live import build_trip_request  # noqa: E402


def test_catalog_profiles_reference_known_layers() -> None:
    assert set(PROFILES) >= {"gate", "quality", "effect", "full"}
    for profile, layers in PROFILES.items():
        for layer_id in layers:
            assert layer_id in LAYERS, f"{profile} -> {layer_id}"


def test_resolve_layers_prefers_explicit_list() -> None:
    assert resolve_layers("gate", ["trip_live"]) == ["trip_live"]
    assert resolve_layers("gate", None) == ["rag_structure", "trip_golden"]


def test_trip_live_cases_are_well_formed() -> None:
    cases = json.loads(TRIP_LIVE_CASES.read_text(encoding="utf-8"))
    assert isinstance(cases, list)
    assert len(cases) >= 2
    ids = [case["id"] for case in cases]
    assert len(ids) == len(set(ids))
    for case in cases:
        assert case.get("mode") == "live"
        assert case.get("type") in {"curated", "dynamic"}
        assert isinstance(case.get("request"), dict)
        assert case["request"].get("destination")
        assert case["request"].get("days") or case.get("expect", {}).get("day_count")
        assert isinstance(case.get("expect"), dict)
        assert case["expect"].get("day_count")
        req = build_trip_request(case)
        assert req.destination
        assert (req.end_date - req.start_date).days + 1 == int(case["expect"]["day_count"])


def test_eval_hub_gate_profile_passes() -> None:
    report = run_eval_hub(profile="gate", layers=["trip_golden"])
    assert "trip_golden" in report.layers
    assert report.layers["trip_golden"].passed is True
    assert report.passed is True
