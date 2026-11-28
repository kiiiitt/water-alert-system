from typing import Any, Dict, List, Optional, Sequence


def _bound(
    entries: Sequence[Dict[str, Any]], timestamp: Any, upper: bool
) -> int:
    low, high = 0, len(entries)
    while low < high:
        middle = (low + high) // 2
        current = entries[middle]["timestamp"]
        if current < timestamp or (upper and current == timestamp):
            low = middle + 1
        else:
            high = middle
    return low


def range_query(
    entries: Sequence[Dict[str, Any]],
    start_ts: Optional[Any],
    end_ts: Optional[Any],
) -> List[Dict[str, Any]]:
    if start_ts is not None and end_ts is not None and start_ts > end_ts:
        return []
    start = _bound(entries, start_ts, False) if start_ts is not None else 0
    end = _bound(entries, end_ts, True) if end_ts is not None else len(entries)
    return list(entries[start:end])