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
    NO_WATER,
    PipeNode,
    compute_subtree,
    diff,
    snapshot_subtree,
)
from mailer import build_message, make_unsubscribe_url


class StatusService:
    def __init__(
        self,
        pipes: Dict[str, PipeNode],
        subscribers_by_zone: Dict[str, List[str]],
        email_queue: EmailQueue[Tuple[str, str, str]],
        log_entries: List[dict],
        unsubscribe_tokens_by_zone: Optional[Dict[str, Dict[str, str]]] = None,
    ) -> None:
        self.pipes = pipes
        self.subscribers_by_zone = subscribers_by_zone
        self.unsubscribe_tokens_by_zone = (
            unsubscribe_tokens_by_zone
            if unsubscribe_tokens_by_zone is not None
            else {}
        )
        self.email_queue = email_queue
        self.log_entries = log_entries
        self._next_log_id = max(
            (entry["id"] for entry in log_entries), default=0
        ) + 1
        for pipe in pipes.values():
            if pipe.parent is None:
                compute_subtree(pipe, FULL, None)

    def register_subscriber(
        self, purok_id: str, email: str, unsubscribe_token: str
    ) -> None:
        pipe = self.pipes.get(purok_id)
        if pipe is None or pipe.level != LEVEL_2:
            raise ValueError("Only purok pipes can have subscribers")
        email = email.strip().lower()
        subscribers = self.subscribers_by_zone.setdefault(purok_id, [])
        if email in subscribers:
            raise ValueError("Already subscribed to this purok")
        subscribers.append(email)
        self.unsubscribe_tokens_by_zone.setdefault(purok_id, {})[email] = (
            unsubscribe_token
        )

    def replace_subscriber_email(
        self,
        purok_id: str,
        old_email: str,
        new_email: str,
        unsubscribe_token: str,
    ) -> None:
        old_email = old_email.strip().lower()
        new_email = new_email.strip().lower()
        subscribers = self.subscribers_by_zone.setdefault(purok_id, [])
        if new_email != old_email and new_email in subscribers:
            raise ValueError("Already subscribed to this purok")
        if old_email in subscribers:
            subscribers[subscribers.index(old_email)] = new_email
        elif new_email not in subscribers:
            subscribers.append(new_email)
        tokens = self.unsubscribe_tokens_by_zone.setdefault(purok_id, {})
        tokens.pop(old_email, None)
        tokens[new_email] = unsubscribe_token

    def unregister_subscriber(self, purok_id: str, email: str) -> None:
        subscribers = self.subscribers_by_zone.get(purok_id)
        if subscribers is None:
            return
        normalized_email = email.strip().lower()
        if normalized_email in subscribers:
            subscribers.remove(normalized_email)
        tokens = self.unsubscribe_tokens_by_zone.get(purok_id)
        if tokens is not None:
            tokens.pop(normalized_email, None)
            if not tokens:
                self.unsubscribe_tokens_by_zone.pop(purok_id, None)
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
        defer_emails: bool = False,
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
                    raise ValueError("Partial opening requires turns from 1 to 30")
            else:
                target_turns, target_level = self._partial_level(level_or_turns)
                if target_turns == 30:
                    target_state = OPEN
        elif level_or_turns is not None:
            raise ValueError("level_or_turns is only valid for PARTIALLY_OPEN")
        if target_state == OPEN:
            reason = ""
        if pipe.state == SCHEDULED_SHUTDOWN and target_state == OPEN:
            eta = None
            scheduled_start = None
        if (
            target_state == SCHEDULED_SHUTDOWN
            and eta is not None
            and scheduled_start is not None
        ):
            try:
                end_time = datetime.fromisoformat(eta)
                start_time = datetime.fromisoformat(scheduled_start)
            except ValueError as error:
                raise ValueError("Scheduled shutdown times must use ISO 8601 text") from error
            if end_time < start_time:
                raise ValueError(
                    "The expected end must be on or after the planned start"
                )

        current = (
            pipe.state, pipe.partial_level, pipe.turns, pipe.reason, pipe.eta,
            pipe.scheduled_start,
        )
        target = (
            target_state, target_level, target_turns, reason, eta, scheduled_start,
        )
        if current == target:
            return []
        # check the requested step: 30 turns is still a partial opening request
        validate(pipe.state, new_state)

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

        if not defer_emails:
            self.queue_change_emails(pipe_id, from_state, target_state, changes)
        return changes

    def queue_change_emails(
        self,
        pipe_id: str,
        from_state: str,
        target_state: str,
        changes: List[dict],
    ) -> None:
        pipe = self.pipes[pipe_id]
        if target_state == SCHEDULED_SHUTDOWN:
            zone_ids = [node.id for node in self._leaf_pipes(pipe)]
            special_kind = "shutdown_scheduled"
        elif from_state == SCHEDULED_SHUTDOWN and target_state == OPEN:
            zone_ids = [node.id for node in self._leaf_pipes(pipe)]
            special_kind = "shutdown_called_off"
        else:
            zone_ids = [change["purok_id"] for change in changes]
            special_kind = None
        changes_by_zone = {change["purok_id"]: change for change in changes}
        for zone_id in zone_ids:
            change = changes_by_zone.get(zone_id, {})
            cause_id = change.get("cause_pipe_id")
            source = self.pipes[cause_id] if cause_id else pipe
            email_kind = (
                special_kind
                if special_kind is not None
                else self._change_email_kind(change)
            )
            for email in self.subscribers_by_zone.get(zone_id, []):
                token = self.unsubscribe_tokens_by_zone.get(zone_id, {}).get(email)
                if token is None:
                    raise ValueError(
                        f"Missing unsubscribe token for {email} in {zone_id}"
                    )
                subject, body = build_message(email_kind, {
                    "area_name": self._area_name(self.pipes[zone_id]),
                    "purok_name": self.pipes[zone_id].name,
                    "cause_name": source.name,
                    "reason": source.reason,
                    "eta": source.eta,
                    "scheduled_start": source.scheduled_start,
                    "level": self.pipes[zone_id].effective,
                    "unsubscribe_url": make_unsubscribe_url(token),
                })
                self.email_queue.enqueue((email, subject, body))

    @staticmethod
    def _area_name(pipe: PipeNode) -> str:
        names = []
        current = pipe
        while current is not None and current.level > 0:
            names.append(current.name)
            current = current.parent
        return ", ".join(reversed(names))

    @staticmethod
    def _leaf_pipes(pipe: PipeNode) -> List[PipeNode]:
        leaves = []

        def visit(node: PipeNode) -> None:
            if not node.children:
                leaves.append(node)
                return
            for child in node.children:
                visit(child)

        visit(pipe)
        return leaves

    @staticmethod
    def _change_email_kind(change: dict) -> str:
        before = change.get("before")
        after = change.get("after")
        if after is None:
            raise ValueError("A changed purok must have an after status")
        effective = after[0]
        if effective == NO_WATER:
            if before and before[1] == AWAITING_LEAK_TEST and after[1] == UNDER_REPAIR:
                return "leak_test_failed"
            return StatusService._email_kind(after[1])
        if effective in (LEVEL_1, LEVEL_2, LEVEL_3):
            return "partially_open"
        if effective == FULL:
            return "fully_operational"
        raise ValueError(f"Unknown effective water level: {effective}")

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
            or not 1 <= turns <= 30
        ):
            raise ValueError("Partial opening turns must be an integer from 1 to 30")
        if turns == 30:
            return turns, LEVEL_3
        if turns <= 10:
            return turns, LEVEL_1
        if turns <= 20:
            return turns, LEVEL_2
        return turns, LEVEL_3

    @staticmethod
    def _email_kind(state: str) -> str:
        kinds = {
            CLOSED: "closed",
            UNDER_REPAIR: "under_repair",
            AWAITING_LEAK_TEST: "awaiting_leak_test",
            PARTIALLY_OPEN: "partially_open",
            OPEN: "fully_operational",
        }
        try:
            return kinds[state]
        except KeyError as error:
            raise ValueError(f"No email kind for pipe state: {state}") from error
