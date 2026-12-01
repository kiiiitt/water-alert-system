from datetime import datetime
from typing import Dict, List, Optional, Tuple

from core.email_queue import EmailQueue
from core.state_machine import (
    AWAITING_LEAK_TEST,
    CLOSED,
    OPEN,
    PARTIALLY_OPEN,
    SCHEDULED_SHUTDOWN,
    UNDER_REPAIR,
    validate,
)
from core.tree import (
    FULL,
    LEVEL_1,
    LEVEL_2,
    LEVEL_3,
    PipeNode,
    compute_subtree,
    diff,
    snapshot_subtree,
)


class StatusService:
    def __init__(
        self,
        pipes: Dict[str, PipeNode],
        subscribers_by_zone: Dict[str, List[str]],
        email_queue: EmailQueue[dict],
        log_entries: List[dict],
    ) -> None:
        self.pipes = pipes
        self.subscribers_by_zone = subscribers_by_zone
        self.email_queue = email_queue
        self.log_entries = log_entries
        self._next_log_id = max(
            (entry["id"] for entry in log_entries), default=0
        ) + 1
        for pipe in pipes.values():
            if pipe.parent is None:
                compute_subtree(pipe, FULL, None)

    def register_subscriber(self, purok_id: str, email: str) -> None:
        pipe = self.pipes.get(purok_id)
        if pipe is None or pipe.level != LEVEL_2:
            raise ValueError("Only purok pipes can have subscribers")
        email = email.strip().lower()
        subscribers = self.subscribers_by_zone.setdefault(purok_id, [])
        if email in subscribers:
            raise ValueError("Already subscribed to this purok")
        subscribers.append(email)

    def unregister_subscriber(self, purok_id: str, email: str) -> None:
        subscribers = self.subscribers_by_zone.get(purok_id)
        if subscribers is None:
            return
        normalized_email = email.strip().lower()
        if normalized_email in subscribers:
            subscribers.remove(normalized_email)
        if not subscribers:
            self.subscribers_by_zone.pop(purok_id, None)

    def change_pipe_status(
        self,
        pipe_id: str,
        new_state: str,
        reason: str,
        eta: Optional[str] = None,
        scheduled_start: Optional[str] = None,
        level_or_turns: Optional[int] = None,
        admin_id: Optional[str] = None,
    ) -> List[dict]:
        pipe = self.pipes.get(pipe_id)
        if pipe is None:
            raise ValueError(f"Unknown pipe id: {pipe_id}")

        target_state = new_state
        target_level = pipe.partial_level
        target_turns = pipe.turns
        if new_state == PARTIALLY_OPEN:
            if level_or_turns is None:
                if pipe.state != PARTIALLY_OPEN:
                    raise ValueError("Partial opening requires turns from 1 to 34")
            else:
                target_turns, target_level = self._partial_level(level_or_turns)
                if target_turns == 34:
                    target_state = OPEN
        elif level_or_turns is not None:
            raise ValueError("level_or_turns is only valid for PARTIALLY_OPEN")
        if pipe.state == SCHEDULED_SHUTDOWN and target_state == OPEN:
            eta = None
            scheduled_start = None

        current = (
            pipe.state, pipe.partial_level, pipe.turns, pipe.reason, pipe.eta,
            pipe.scheduled_start,
        )
        target = (
            target_state, target_level, target_turns, reason, eta, scheduled_start,
        )
        if current == target:
            return []
        validate(pipe.state, target_state)

        from_state = pipe.state
        before = snapshot_subtree(pipe)
        parent = pipe.parent
        inherited_level = FULL if parent is None else parent.effective
        inherited_cause = None if parent is None else parent.cause
        if inherited_level is None:
            raise ValueError(f"Parent status has not been computed for pipe: {pipe_id}")
        timestamp = datetime.now().isoformat(timespec="seconds")
        pipe.state = target_state
        pipe.partial_level = target_level
        pipe.turns = target_turns
        pipe.reason = reason
        pipe.eta = eta
        pipe.scheduled_start = scheduled_start
        if from_state != target_state:
            pipe.since = timestamp

        compute_subtree(pipe, inherited_level, inherited_cause)
        changes = diff(before, snapshot_subtree(pipe), self.pipes)
        self._append_log(pipe, from_state, timestamp, admin_id)

        if target_state == SCHEDULED_SHUTDOWN:
            zone_ids = list(before)
            kind = "shutdown_scheduled"
        elif from_state == SCHEDULED_SHUTDOWN and target_state == OPEN:
            zone_ids = list(before)
            kind = "shutdown_called_off"
        else:
            zone_ids = [change["purok_id"] for change in changes]
            kind = self._email_kind(target_state)
        changes_by_zone = {change["purok_id"]: change for change in changes}
        for zone_id in zone_ids:
            change = changes_by_zone.get(zone_id, {})
            cause_id = change.get("cause_pipe_id")
            source = self.pipes[cause_id] if cause_id else pipe
            for email in self.subscribers_by_zone.get(zone_id, []):
                self.email_queue.enqueue({
                    "to": email,
                    "zone_id": zone_id,
                    "kind": kind,
                    "state": source.state,
                    "reason": source.reason,
                    "eta": source.eta,
                    "scheduled_start": source.scheduled_start,
                    "level": self.pipes[zone_id].effective,
                    "cause_pipe_id": cause_id,
                    "cause_name": source.name if cause_id else None,
                    "before": change.get("before"),
                    "after": change.get("after"),
                })
        return changes

    def _append_log(
        self, pipe: PipeNode, from_state: str, timestamp: str, admin_id: Optional[str]
    ) -> None:
        self.log_entries.append({
            "id": self._next_log_id,
            "timestamp": timestamp,
            "pipe_id": pipe.id,
            "from_state": from_state,
            "to_state": pipe.state,
            "level": pipe.partial_level if pipe.state == PARTIALLY_OPEN else None,
            "reason": pipe.reason,
            "eta": pipe.eta,
            "cause_pipe_id": pipe.cause.id if pipe.cause else None,
            "admin_id": admin_id,
        })
        self._next_log_id += 1

    def clear_log(self) -> None:
        self.log_entries.clear()
        self._next_log_id = 1

    @staticmethod
    def _partial_level(turns: int) -> Tuple[int, int]:
        if (
            not isinstance(turns, int)
            or isinstance(turns, bool)
            or not 1 <= turns <= 34
        ):
            raise ValueError("Partial opening turns must be an integer from 1 to 34")
        if turns == 34:
            return turns, LEVEL_3
        if turns <= 11:
            return turns, LEVEL_1
        if turns <= 23:
            return turns, LEVEL_2
        return turns, LEVEL_3

    @staticmethod
    def _email_kind(state: str) -> str:
        return {
            CLOSED: "closed",
            UNDER_REPAIR: "under_repair",
            AWAITING_LEAK_TEST: "awaiting_leak_test",
            PARTIALLY_OPEN: "partially_open",
            OPEN: "fully_operational",
        }.get(state, "status_update")
