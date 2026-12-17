"""M3：Research / Plan / Verify 多角色编排。"""

from pathlib import Path
import sys

CURRENT_FILE = Path(__file__).resolve()
BACKEND_DIR = CURRENT_FILE.parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.agents.agent_loop import ToolDef  # noqa: E402
from app.agents.events import AgentEventType  # noqa: E402
from app.agents.phases import AgentPhase, MultiPhaseOrchestrator, PhaseSpec  # noqa: E402
from app.agents.tools.planner_tools import (  # noqa: E402
    make_check_itinerary_constraints_tool,
)


def test_check_itinerary_constraints_detects_duplicates() -> None:
    import json

    tool = make_check_itinerary_constraints_tool(day_count=2)
    result = tool.handler(
        days=[
            {
                "day_index": 1,
                "spot_poi_id": "s1",
                "meal_poi_id": "m1",
            },
            {
                "day_index": 2,
                "spot_poi_id": "s1",
                "meal_poi_id": "m2",
            },
        ]
    )
    payload = json.loads(result)
    assert payload["ok"] is False
    assert any("重复景点" in issue for issue in payload["issues"])


def test_multiphase_verify_retry_then_pass(monkeypatch) -> None:
    events = []
    calls = {"n": 0}

    class FakeLoop:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        def run(self, **kwargs):
            calls["n"] += 1
            usage = {"prompt_tokens": 1, "completion_tokens": 1}
            submit = kwargs["submit_tool_name"]
            if submit == "submit_research_brief":
                return {
                    "findings_summary": "ok",
                    "place_hints": [{"name": "A", "category": "spot"}],
                }, usage
            if submit == "submit_dynamic_itinerary":
                return {
                    "summary": "s",
                    "tips": ["t"],
                    "hotel_poi_id": "h1",
                    "days": [
                        {
                            "day_index": 1,
                            "theme": "t",
                            "spot_poi_id": "s1",
                            "spot_reason": "r",
                            "meal_poi_id": "m1",
                            "meal_notes": "n",
                            "daily_note": "d",
                        }
                    ],
                }, usage
            if submit == "submit_verify_result":
                # 第一次失败，第二次通过
                if calls["n"] <= 3:
                    return {
                        "passed": False,
                        "issues": ["景点重复"],
                        "feedback_for_plan": "换一个景点",
                    }, usage
                return {
                    "passed": True,
                    "issues": [],
                    "feedback_for_plan": "",
                }, usage
            return None, usage

    monkeypatch.setattr("app.agents.phases.AgentLoop", FakeLoop)

    orch = MultiPhaseOrchestrator(
        on_event=events.append,
        max_verify_retries=2,
    )

    research = PhaseSpec(
        phase=AgentPhase.RESEARCH,
        system_prompt="r",
        task_prompt="t",
        tools=[
            ToolDef(
                name="submit_research_brief",
                description="x",
                parameters={"type": "object", "properties": {}},
                handler=lambda **kw: kw,
            )
        ],
        submit_tool_name="submit_research_brief",
        max_iterations=2,
    )

    def build_plan(research_payload, feedback):
        return PhaseSpec(
            phase=AgentPhase.PLAN,
            system_prompt="p",
            task_prompt=f"feedback={feedback}",
            tools=[
                ToolDef(
                    name="submit_dynamic_itinerary",
                    description="x",
                    parameters={"type": "object", "properties": {}},
                    handler=lambda **kw: kw,
                )
            ],
            submit_tool_name="submit_dynamic_itinerary",
            max_iterations=2,
        )

    def build_verify(plan_payload):
        return PhaseSpec(
            phase=AgentPhase.VERIFY,
            system_prompt="v",
            task_prompt="t",
            tools=[
                ToolDef(
                    name="submit_verify_result",
                    description="x",
                    parameters={"type": "object", "properties": {}},
                    handler=lambda **kw: kw,
                )
            ],
            submit_tool_name="submit_verify_result",
            max_iterations=2,
        )

    plan, usage, meta = orch.run_research_plan_verify(
        research=research,
        build_plan=build_plan,
        build_verify=build_verify,
        verify_passed=lambda p: bool(p and p.get("passed")),
        extract_verify_feedback=lambda p: str((p or {}).get("feedback_for_plan") or ""),
    )

    assert plan is not None
    assert plan["hotel_poi_id"] == "h1"
    assert usage["prompt_tokens"] >= 4
    assert meta["verify_passed"] is True
    assert meta["verify_retries"] >= 1
    assert any(e.type == AgentEventType.PHASE_START for e in events)
    assert any(e.type == AgentEventType.VERIFY_RETRY for e in events)
    assert any(
        e.type == AgentEventType.PHASE_START and e.data.get("phase") == "research"
        for e in events
    )
