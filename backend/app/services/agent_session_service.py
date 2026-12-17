"""Agent session 落库、取消、steer 与 HITL 控制面（M0/M1/M2）。"""

from __future__ import annotations

import json
import queue
import threading
import uuid
from typing import Any, Callable

from app.agents.events import AgentEvent, AgentEventType
from app.config import SessionLocal
from app.models.db_models import AgentSessionRecord
from app.models.schemas import AgentSessionResponse, AgentSessionStatus
from app.services.storage_service import init_db

EventListener = Callable[[AgentEvent], None]

_cancel_flags: dict[str, threading.Event] = {}
_cancel_lock = threading.Lock()
_live_recorders: dict[str, "AgentSessionRecorder"] = {}
_live_lock = threading.Lock()


def _new_session_id() -> str:
    return f"sess_{uuid.uuid4().hex[:16]}"


def register_cancel_flag(session_id: str) -> threading.Event:
    flag = threading.Event()
    with _cancel_lock:
        _cancel_flags[session_id] = flag
    return flag


def request_session_cancel(session_id: str) -> bool:
    with _cancel_lock:
        flag = _cancel_flags.get(session_id)
    if flag is None:
        return False
    flag.set()
    # 唤醒可能卡在 HITL wait 上的 loop
    with _live_lock:
        recorder = _live_recorders.get(session_id)
    if recorder is not None:
        recorder.reject_all_pending_confirms()
    return True


def is_session_cancelled(session_id: str) -> bool:
    with _cancel_lock:
        flag = _cancel_flags.get(session_id)
    return bool(flag and flag.is_set())


def clear_cancel_flag(session_id: str) -> None:
    with _cancel_lock:
        _cancel_flags.pop(session_id, None)


def get_live_recorder(session_id: str) -> "AgentSessionRecorder | None":
    with _live_lock:
        return _live_recorders.get(session_id)


def push_session_steer(session_id: str, message: str) -> bool:
    recorder = get_live_recorder(session_id)
    if recorder is None:
        return False
    recorder.push_steer(message)
    return True


def resolve_session_tool_confirm(
    session_id: str,
    tool_call_id: str,
    *,
    approved: bool,
) -> bool:
    recorder = get_live_recorder(session_id)
    if recorder is None:
        return False
    return recorder.resolve_tool_confirm(tool_call_id, approved=approved)


class AgentSessionRecorder:
    """内存事件缓冲 + SQLite 持久化 + steer/HITL 控制。"""

    def __init__(
        self,
        *,
        kind: str,
        destination: str | None = None,
        request_payload: dict[str, Any] | None = None,
        session_id: str | None = None,
        auto_start: bool = True,
    ) -> None:
        self.session_id = session_id or _new_session_id()
        self.kind = kind
        self.destination = destination
        self.request_payload = request_payload or {}
        self.events: list[AgentEvent] = []
        self.status = AgentSessionStatus.RUNNING
        self.trip_id: str | None = None
        self.token_usage: dict[str, Any] | None = None
        self.iterations = 0
        self.error_message: str | None = None
        self._listeners: list[EventListener] = []
        self._listener_lock = threading.Lock()
        self.cancel_flag = register_cancel_flag(self.session_id)
        self._steer_queue: queue.Queue[str] = queue.Queue()
        self._pending_confirms: dict[str, dict[str, Any]] = {}
        self._confirm_lock = threading.Lock()
        self._create_record()
        with _live_lock:
            _live_recorders[self.session_id] = self
        if auto_start:
            self.start()

    def start(self) -> None:
        self.emit(
            AgentEvent(
                type=AgentEventType.SESSION_START,
                data={"kind": self.kind, "destination": self.destination},
            )
        )

    def add_listener(self, listener: EventListener) -> None:
        with self._listener_lock:
            self._listeners.append(listener)

    def should_cancel(self) -> bool:
        return self.cancel_flag.is_set()

    def push_steer(self, message: str) -> None:
        text = (message or "").strip()
        if not text:
            return
        self._steer_queue.put(text)
        self.emit(
            AgentEvent(
                type=AgentEventType.STEER_RECEIVED,
                reason=text[:200],
                data={"queued": True},
            )
        )

    def drain_steers(self) -> list[str]:
        items: list[str] = []
        while True:
            try:
                items.append(self._steer_queue.get_nowait())
            except queue.Empty:
                break
        return items

    def request_tool_confirm(
        self,
        *,
        tool_name: str,
        tool_call_id: str,
        args_summary: str,
        reason: str | None = None,
        iteration: int | None = None,
        timeout_seconds: float = 300.0,
    ) -> bool:
        """阻塞等待前端确认；超时或取消视为拒绝。"""
        ready = threading.Event()
        with self._confirm_lock:
            self._pending_confirms[tool_call_id] = {
                "event": ready,
                "approved": None,
                "tool_name": tool_name,
            }
        self.emit(
            AgentEvent(
                type=AgentEventType.TOOL_CONFIRM_REQUIRED,
                iteration=iteration,
                tool_name=tool_name,
                tool_call_id=tool_call_id,
                args_summary=args_summary,
                reason=reason,
                data={"timeout_seconds": timeout_seconds},
            )
        )
        while not ready.wait(timeout=0.5):
            if self.should_cancel():
                self.resolve_tool_confirm(tool_call_id, approved=False)
                break
            if timeout_seconds <= 0:
                break
            timeout_seconds -= 0.5
        with self._confirm_lock:
            payload = self._pending_confirms.pop(tool_call_id, None)
        if payload is None:
            return False
        return bool(payload.get("approved"))

    def resolve_tool_confirm(self, tool_call_id: str, *, approved: bool) -> bool:
        with self._confirm_lock:
            payload = self._pending_confirms.get(tool_call_id)
            if payload is None:
                return False
            payload["approved"] = approved
            event = payload["event"]
        event.set()
        return True

    def reject_all_pending_confirms(self) -> None:
        with self._confirm_lock:
            items = list(self._pending_confirms.items())
        for tool_call_id, _payload in items:
            self.resolve_tool_confirm(tool_call_id, approved=False)

    def _unregister(self) -> None:
        clear_cancel_flag(self.session_id)
        with _live_lock:
            _live_recorders.pop(self.session_id, None)
        self.reject_all_pending_confirms()

    def _create_record(self) -> None:
        init_db()
        db = SessionLocal()
        try:
            db.add(
                AgentSessionRecord(
                    session_id=self.session_id,
                    kind=self.kind,
                    status=self.status.value,
                    destination=self.destination,
                    request_json=json.dumps(self.request_payload, ensure_ascii=False),
                    events_json="[]",
                    iterations=0,
                )
            )
            db.commit()
        finally:
            db.close()

    def _persist(self) -> None:
        init_db()
        db = SessionLocal()
        try:
            record = (
                db.query(AgentSessionRecord)
                .filter(AgentSessionRecord.session_id == self.session_id)
                .first()
            )
            if record is None:
                return
            record.status = self.status.value
            record.destination = self.destination
            record.trip_id = self.trip_id
            record.events_json = json.dumps(
                [event.model_dump(mode="json") for event in self.events],
                ensure_ascii=False,
            )
            record.token_usage_json = (
                json.dumps(self.token_usage, ensure_ascii=False)
                if self.token_usage is not None
                else None
            )
            record.iterations = self.iterations
            record.error_message = self.error_message
            db.commit()
        finally:
            db.close()

    def emit(self, event: AgentEvent) -> None:
        if event.iteration is not None:
            self.iterations = max(self.iterations, event.iteration)
        self.events.append(event)
        print(
            f"[agent_session] {self.session_id} {event.type.value}"
            + (f" tool={event.tool_name}" if event.tool_name else "")
            + (f" iter={event.iteration}" if event.iteration is not None else "")
        )
        self._persist()
        with self._listener_lock:
            listeners = list(self._listeners)
        for listener in listeners:
            try:
                listener(event)
            except Exception as exc:
                print(
                    f"[agent_session] listener 失败: {type(exc).__name__}: {exc}"
                )

    def complete(
        self,
        *,
        trip_id: str | None = None,
        token_usage: dict[str, Any] | None = None,
    ) -> None:
        self.status = AgentSessionStatus.COMPLETED
        self.trip_id = trip_id
        self.token_usage = token_usage
        self.emit(
            AgentEvent(
                type=AgentEventType.SESSION_END,
                iteration=self.iterations or None,
                data={
                    "status": self.status.value,
                    "trip_id": trip_id,
                    "token_usage": token_usage or {},
                    "event_count": len(self.events) + 1,
                },
            )
        )
        self._unregister()

    def fail(self, message: str) -> None:
        self.status = AgentSessionStatus.FAILED
        self.error_message = message
        self.emit(
            AgentEvent(
                type=AgentEventType.ERROR,
                reason=message,
                data={"status": self.status.value},
            )
        )
        self.emit(
            AgentEvent(
                type=AgentEventType.SESSION_END,
                iteration=self.iterations or None,
                reason=message,
                data={"status": self.status.value, "trip_id": self.trip_id},
            )
        )
        self._unregister()

    def cancel(self, message: str = "用户取消了本次生成") -> None:
        self.status = AgentSessionStatus.CANCELLED
        self.error_message = message
        self.emit(
            AgentEvent(
                type=AgentEventType.ERROR,
                reason=message,
                data={"status": self.status.value, "cancelled": True},
            )
        )
        self.emit(
            AgentEvent(
                type=AgentEventType.SESSION_END,
                iteration=self.iterations or None,
                reason=message,
                data={"status": self.status.value, "trip_id": self.trip_id},
            )
        )
        self._unregister()


def get_agent_session(session_id: str) -> AgentSessionResponse | None:
    init_db()
    db = SessionLocal()
    try:
        record = (
            db.query(AgentSessionRecord)
            .filter(AgentSessionRecord.session_id == session_id)
            .first()
        )
        if record is None:
            return None

        raw_events = json.loads(record.events_json or "[]")
        events = [AgentEvent.model_validate(item) for item in raw_events]
        token_usage = (
            json.loads(record.token_usage_json)
            if record.token_usage_json
            else None
        )
        request_payload = json.loads(record.request_json or "{}")

        return AgentSessionResponse(
            session_id=record.session_id,
            kind=record.kind,
            status=AgentSessionStatus(record.status),
            destination=record.destination,
            trip_id=record.trip_id,
            request=request_payload,
            events=events,
            token_usage=token_usage,
            iterations=record.iterations,
            error_message=record.error_message,
            created_at=record.created_at,
            updated_at=record.updated_at,
        )
    finally:
        db.close()
