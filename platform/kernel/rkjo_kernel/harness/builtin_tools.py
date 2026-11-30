"""Safe, dependency-free tools and the default agent catalog."""

from __future__ import annotations

import ast
import math
import operator
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from rkjo_kernel.harness.agent_loop import AgentSpec
from rkjo_kernel.harness.function_tools import FunctionTool, tool
from rkjo_kernel.harness.runner import AgentCatalog
from rkjo_kernel.tools.context import ToolExecutionContext


@tool
def current_time(timezone_name: str = "Europe/Paris") -> str:
    """Donne la date et l'heure actuelles dans un fuseau IANA (ex. Europe/Paris)."""
    try:
        zone = ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError(f"Unknown timezone '{timezone_name}'.") from None
    return datetime.now(timezone.utc).astimezone(zone).isoformat(timespec="seconds")


_BIN_OPS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY_OPS = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_FUNCS = {"sqrt": math.sqrt, "log": math.log, "exp": math.exp, "abs": abs, "round": round, "min": min, "max": max}
_CONSTS = {"pi": math.pi, "e": math.e}


def _eval(node: ast.AST) -> Any:
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        left, right = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 100:
            raise ValueError("Exponent too large.")
        return _BIN_OPS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return _UNARY_OPS[type(node.op)](_eval(node.operand))
    if isinstance(node, ast.Name) and node.id in _CONSTS:
        return _CONSTS[node.id]
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS and not node.keywords:
        return _FUNCS[node.func.id](*[_eval(a) for a in node.args])
    raise ValueError("Unsupported expression.")


@tool
def calculator(expression: str) -> float:
    """Évalue une expression arithmétique (+ - * / // % **, sqrt, log, exp, abs, round, min, max, pi, e)."""
    if len(expression) > 500:
        raise ValueError("Expression too long.")
    return _eval(ast.parse(expression, mode="eval"))


def search_documents_tool(search_service: Any, *, max_limit: int = 8) -> FunctionTool:
    """RAG retrieval scoped to the run's tenant (never chosen by the model)."""
    from rkjo_kernel.rag.retrieval_filters import RetrievalFilters

    def search_documents(query: str, limit: int = 5, context: ToolExecutionContext | None = None) -> dict:
        """Recherche des passages pertinents dans les documents indexés du tenant. Cite les sources [n] dans ta réponse."""
        execution = context.metadata.get("execution_context") if context is not None else None
        tenant_id = getattr(execution, "tenant_id", None) or (context.tenant_id if context else None)
        if not tenant_id:
            raise PermissionError("Tenant-bound context required for document search.")
        extra = dict(getattr(execution, "metadata", {}).get("rag_filters") or {})
        default_limit = getattr(execution, "metadata", {}).get("rag_limit")
        if default_limit and limit == 5:
            limit = int(default_limit)
        response = search_service.search(
            query,
            limit=max(1, min(int(limit), max_limit)),
            filters=RetrievalFilters(metadata={**extra, "tenant_id": tenant_id}),
        )
        return {
            "results": [
                {
                    "citation": f"[{index}]",
                    "document_id": item.document_id,
                    "chunk_id": item.chunk_id,
                    "score": round(float(item.score), 4),
                    "page_number": (item.metadata or {}).get("page_number"),
                    "filename": (item.metadata or {}).get("original_filename") or None,
                    "content": item.content,
                }
                for index, item in enumerate(response.results, start=1)
            ]
        }

    return FunctionTool.from_callable(search_documents, tags=("rag",))


ASSISTANT_INSTRUCTIONS = (
    "Tu es l'assistant de la plateforme RKJO. Réponds en français, de façon précise et concise. "
    "Utilise les outils quand ils apportent une information fiable (calcul, date, documents) "
    "plutôt que de deviner. Quand tu t'appuies sur des documents, cite les sources [n]. "
    "Si l'information manque, dis-le."
)


def default_catalog(*, search_service: Any | None = None) -> AgentCatalog:
    tools: list[FunctionTool] = [current_time, calculator]
    if search_service is not None:
        tools.append(search_documents_tool(search_service))
    researcher = AgentSpec(
        name="researcher",
        description="Sous-agent qui cherche et synthétise des informations dans les documents du tenant.",
        instructions=(
            "Tu es un sous-agent de recherche. Exécute la tâche reçue avec les outils disponibles, "
            "puis rends une synthèse factuelle avec les sources [n]. Ne pose pas de questions."
        ),
        tools=tuple(tools),
        max_steps=8,
    )
    assistant = AgentSpec(
        name="assistant",
        description="Assistant généraliste avec outils et délégation à un sous-agent de recherche.",
        instructions=ASSISTANT_INSTRUCTIONS,
        tools=tuple(tools),
        subagents=(researcher,) if search_service is not None else (),
        max_steps=12,
    )
    return AgentCatalog([assistant, researcher])
