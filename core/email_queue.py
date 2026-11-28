from typing import Generic, Optional, TypeVar


T = TypeVar("T")


class _Node(Generic[T]):
    def __init__(self, item: T) -> None:
        self.item = item
        self.next: Optional["_Node[T]"] = None


class EmailQueue(Generic[T]):
    def __init__(self) -> None:
        self._head: Optional[_Node[T]] = None
        self._tail: Optional[_Node[T]] = None

    def enqueue(self, item: T) -> None:
        node = _Node(item)
        if self._tail is None:
            self._head = node
        else:
            self._tail.next = node
        self._tail = node

    def dequeue(self) -> T:
        if self._head is None:
            raise IndexError("dequeue from empty queue")
        node = self._head
        self._head = node.next
        if self._head is None:
            self._tail = None
        return node.item

    def is_empty(self) -> bool:
        return self._head is None