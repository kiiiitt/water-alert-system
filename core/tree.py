from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from core.state_machine import (
    OPEN,
    SCHEDULED_SHUTDOWN,
    PARTIALLY_OPEN,
    blocks,
)


NO_WATER = 0
LEVEL_1 = 1
LEVEL_2 = 2
LEVEL_3 = 3
FULL = 4


@dataclass
class PipeNode:
    id: str
    name: str
    level: int
    parent_id: Optional[str] = None
    state: str = OPEN
    partial_level: int = LEVEL_1
    turns: Optional[int] = None
    reason: Optional[str] = None
    eta: Optional[str] = None
    scheduled_start: Optional[str] = None
    since: Optional[str] = None
    coordinates: List[list] = field(default_factory=list)
    valve_coordinates: Optional[List[float]] = None
    parent: Optional["PipeNode"] = field(default=None, repr=False)
    children: List["PipeNode"] = field(default_factory=list, repr=False)
    effective: Optional[int] = None
    cause: Optional["PipeNode"] = field(default=None, repr=False)


def build_tree(records: List[dict]) -> Dict[str, PipeNode]:
    pipes = {}
    for record in records:
        pipe_id = record["id"]
        if pipe_id in pipes:
            raise ValueError(f"Duplicate pipe id: {pipe_id}")
        pipes[pipe_id] = PipeNode(
            id=pipe_id,
            name=record["name"],
            level=record["level"],
            parent_id=record.get("parent_id", record.get("parentId")),
            state=record.get("state", OPEN),
            partial_level=record.get("partial_level", LEVEL_1),
            turns=record.get("turns"),
            reason=record.get("reason"),
            eta=record.get("eta"),
            scheduled_start=record.get("scheduled_start"),
            since=record.get("since"),
            coordinates=record.get("coordinates", []),
            valve_coordinates=record.get("valve_coordinates"),
        )
    for pipe in pipes.values():
        if pipe.parent_id is not None:
            parent = pipes.get(pipe.parent_id)
            if parent is None:
                raise ValueError(f"Unknown parent pipe id: {pipe.parent_id}")
            pipe.parent = parent
            parent.children.append(pipe)
    visited = set()
    roots = [pipe for pipe in pipes.values() if pipe.parent is None]
    pending = list(roots)
    while pending:
        pipe = pending.pop()
        if pipe.id not in visited:
            visited.add(pipe.id)
            pending.extend(pipe.children)
    if len(visited) != len(pipes):
        raise ValueError("Pipe hierarchy contains a cycle")
    return pipes


def level_of(pipe: PipeNode) -> int:
    if pipe.state in (OPEN, SCHEDULED_SHUTDOWN):
        return FULL
    if pipe.state == PARTIALLY_OPEN:
        if pipe.partial_level not in (LEVEL_1, LEVEL_2, LEVEL_3):
            raise ValueError(f"Invalid partial level: {pipe.partial_level}")
        return pipe.partial_level
    if blocks(pipe.state):
        return NO_WATER
    raise ValueError(f"Unknown pipe state: {pipe.state}")


def compute_subtree(
    node: PipeNode, inherited_level: int, inherited_cause: Optional[PipeNode]
) -> None:
    if inherited_cause is not None:
        node.effective, node.cause = NO_WATER, inherited_cause
        child_level, child_cause = NO_WATER, inherited_cause
    elif blocks(node.state):
        node.effective, node.cause = NO_WATER, node
        child_level, child_cause = NO_WATER, node
    else:
        node.effective = min(inherited_level, level_of(node))
        node.cause = None
        child_level, child_cause = node.effective, None
    for child in node.children:
        compute_subtree(child, child_level, child_cause)


def snapshot_subtree(node: PipeNode) -> Dict[str, Tuple[Optional[int], Optional[str], Optional[str]]]:
    snapshot = {}

    def visit(pipe: PipeNode) -> None:
        if not pipe.children:
            cause = pipe.cause
            snapshot[pipe.id] = (
                pipe.effective,
                cause.state if cause else None,
                cause.eta if cause else None,
            )
        for child in pipe.children:
            visit(child)

    visit(node)
    return snapshot


def diff(
    before: Dict[str, Tuple[Optional[int], Optional[str], Optional[str]]],
    after: Dict[str, Tuple[Optional[int], Optional[str], Optional[str]]],
    pipes: Dict[str, PipeNode],
) -> List[dict]:
    changes = []
    for zone_id, after_status in after.items():
        before_status = before.get(zone_id)
        if before_status != after_status:
            cause = pipes[zone_id].cause
            changes.append({
                "purok_id": zone_id,
                "before": before_status,
                "after": after_status,
                "cause_pipe_id": cause.id if cause else None,
            })
    return changes
