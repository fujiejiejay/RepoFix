"""Only routing identifiers belong in graph state; the durable record owns task content."""
from typing import TypedDict


class GraphState(TypedDict):
    run_id: str
    next_node: str
