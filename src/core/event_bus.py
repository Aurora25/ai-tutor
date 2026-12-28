"""Thread-safe domain event bus with SSE subscriber support."""

from __future__ import annotations

import queue
import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass(frozen=True)
class DomainEvent:
    event_type: str
    payload: dict[str, Any]
    session_id: str | None = None
    timestamp: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_type": self.event_type,
            "session_id": self.session_id,
            "timestamp": self.timestamp,
            "payload": self.payload,
        }


EventHandler = Callable[[DomainEvent], None]


class EventBus:
    """Decoupled publish/subscribe bus for core tutor events and SSE streams."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._handlers: dict[str, list[EventHandler]] = defaultdict(list)
        self._session_queues: dict[str, list[queue.Queue[DomainEvent]]] = defaultdict(list)
        self._history: list[DomainEvent] = []

    def subscribe(self, event_type: str, handler: EventHandler) -> None:
        with self._lock:
            self._handlers[event_type].append(handler)

    def subscribe_session(self, session_id: str) -> queue.Queue[DomainEvent]:
        q: queue.Queue[DomainEvent] = queue.Queue(maxsize=64)
        with self._lock:
            self._session_queues[session_id].append(q)
        return q

    def unsubscribe_session(self, session_id: str, q: queue.Queue[DomainEvent]) -> None:
        with self._lock:
            queues = self._session_queues.get(session_id)
            if queues and q in queues:
                queues.remove(q)
                if not queues:
                    self._session_queues.pop(session_id, None)

    def publish(
        self,
        event_type: str,
        payload: dict[str, Any],
        session_id: str | None = None,
    ) -> DomainEvent:
        event = DomainEvent(event_type=event_type, payload=payload, session_id=session_id)
        with self._lock:
            self._history.append(event)
            if len(self._history) > 500:
                self._history = self._history[-500:]
            handlers = list(self._handlers.get(event_type, [])) + list(self._handlers.get("*", []))
            session_queues = list(self._session_queues.get(session_id, [])) if session_id else []

        for handler in handlers:
            try:
                handler(event)
            except Exception:
                # Never let one listener break event delivery
                pass

        for q in session_queues:
            try:
                q.put_nowait(event)
            except queue.Full:
                pass

        return event

    def recent_events(self, session_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            items = [
                e for e in self._history
                if session_id is None or e.session_id == session_id
            ]
            return [e.to_dict() for e in items[-limit:]]
