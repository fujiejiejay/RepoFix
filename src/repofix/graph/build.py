"""Register nodes and edges only. Runtime logic lives in separate node files."""
from langgraph.graph import END, START, StateGraph

from ..services.execution import Execution
from .nodes.collect_context import collect_context
from .nodes.analyze_failure import analyze_failure
from .nodes.retrieve_context import retrieve_context
from .nodes.plan_repair import plan_repair
from .nodes.reflect_failure import reflect_failure
from .nodes.decide_action import decide_action
from .nodes.execute_action import execute_action
from .nodes.prepare_workspace import prepare_workspace
from .nodes.reproduce_failure import reproduce_failure
from .nodes.review_verification import review_verification
from .nodes.validate_patch import validate_patch
from .nodes.verify_patch import verify_patch
from .nodes.write_report import write_report
from .state import GraphState


def build_graph():
    graph = StateGraph(GraphState, context_schema=Execution)
    nodes = (prepare_workspace, reproduce_failure, analyze_failure, retrieve_context, plan_repair,
             collect_context, decide_action, execute_action, validate_patch, verify_patch,
             review_verification, reflect_failure, write_report)
    routes = {node.__name__: node.__name__ for node in nodes}
    routes["end"] = END
    graph.add_conditional_edges(START, lambda state: state["next_node"], routes)
    for node in nodes:
        graph.add_node(node.__name__, node)
        graph.add_conditional_edges(node.__name__, lambda state: state["next_node"], routes)
    return graph.compile()
