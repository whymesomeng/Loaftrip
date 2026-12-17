"""四层上下文压缩：L1 落盘、L2 条数归档、L3 缩短、L4 摘要。"""

from __future__ import annotations

import json
import sys
from pathlib import Path


CURRENT_FILE = Path(__file__).resolve()
BACKEND_DIR = CURRENT_FILE.parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.agents.context_policy import ContextPolicy  # noqa: E402


def _policy(tmp_path: Path, **kwargs) -> ContextPolicy:
    defaults = dict(
        archive_dir=tmp_path,
        session_id="test_sess",
        enable_llm_summary=False,
        message_count_trigger=50,
        message_count_target=30,
        keep_head_messages=3,
        soft_total_char_budget=5000,
        layer3_target_ratio=0.8,
        keep_recent_full_messages=3,
        shorten_above_chars=120,
        observation_char_limit=200,
    )
    defaults.update(kwargs)
    return ContextPolicy(**defaults)


def test_l1_persists_large_observation(tmp_path: Path) -> None:
    policy = _policy(tmp_path)
    text = "A" * 1000
    out = policy.truncate_observation(text)
    assert "L1 persisted" in out
    assert "path=" in out
    files = list((tmp_path / "test_sess").glob("observation_*.json"))
    assert len(files) == 1
    payload = json.loads(files[0].read_text(encoding="utf-8"))
    assert payload["payload"] == text


def test_l2_trigger_and_target_separated(tmp_path: Path) -> None:
    policy = _policy(
        tmp_path,
        message_count_trigger=50,
        message_count_target=30,
        keep_head_messages=3,
    )
    # 未达触发：不归档
    small = [{"role": "user", "content": f"m{i}"} for i in range(40)]
    out, changed = policy.compact_messages(small)
    assert changed is False
    assert len(out) == 40

    # 达到触发：完整落盘并裁到约 30
    big = [{"role": "user", "content": f"msg-{i}"} for i in range(50)]
    out2, changed2 = policy.compact_messages(big)
    assert changed2 is True
    assert len(out2) <= 32  # head + marker + recent，允许 tool 对齐微调
    assert any("[归档标记/L2]" in str(m.get("content")) for m in out2)
    assert "已删除中间" in out2[3]["content"]
    hist = list((tmp_path / "test_sess").glob("message_history_*.json"))
    assert hist
    saved = json.loads(hist[0].read_text(encoding="utf-8"))
    assert len(saved["payload"]) == 50

    # 裁剪后远低于触发，再次 compact 不应重复 L2
    out3, changed3 = policy.compact_messages(out2)
    l2 = getattr(policy, "last_compact_layers", {}).get("L2") or {}
    assert l2.get("applied") is False


def test_l3_shortens_old_long_results_with_paths(tmp_path: Path) -> None:
    policy = _policy(
        tmp_path,
        message_count_trigger=1000,
        soft_total_char_budget=200,
        layer3_target_ratio=0.8,
        keep_recent_full_messages=3,
        shorten_above_chars=30,
    )
    messages = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "task"},
        {"role": "tool", "content": "旧结果很长" * 80},
        {"role": "assistant", "content": "中间旁白也很长" * 60},
        {"role": "tool", "content": "recent-1"},
        {"role": "tool", "content": "recent-2"},
        {"role": "assistant", "content": "recent-3"},
    ]
    out, changed = policy.compact_messages(messages)
    assert changed is True
    assert out[-1]["content"] == "recent-3"
    assert any(
        isinstance(m.get("content"), str) and m["content"].startswith("[L3 persisted")
        for m in out[:-3]
    )
    assert list((tmp_path / "test_sess").glob("message_shorten_*.json"))


def test_l4_summary_when_still_over_budget(tmp_path: Path) -> None:
    def fake_summarize(text: str) -> str:
        return "这是测试摘要：保留目的地与关键约束。"

    policy = _policy(
        tmp_path,
        message_count_trigger=1000,
        soft_total_char_budget=300,
        layer3_target_ratio=0.8,
        keep_head_messages=2,
        keep_recent_full_messages=2,
        shorten_above_chars=10_000,  # 故意让 L3 几乎不动
        enable_llm_summary=True,
        summarize_fn=fake_summarize,
    )
    messages = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "task"},
    ]
    for i in range(8):
        messages.append({"role": "assistant", "content": f"中间内容-{i}-" + ("X" * 80)})
    messages.extend(
        [
            {"role": "user", "content": "recent-a"},
            {"role": "assistant", "content": "recent-b"},
        ]
    )
    out, changed = policy.compact_messages(messages)
    assert changed is True
    assert any(
        isinstance(m.get("content"), str) and m["content"].startswith("[L4 summary")
        for m in out
    )
    assert "测试摘要" in "".join(str(m.get("content")) for m in out)
    assert list((tmp_path / "test_sess").glob("llm_summary_source_*.json"))
