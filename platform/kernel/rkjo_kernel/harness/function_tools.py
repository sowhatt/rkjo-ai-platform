"""Plain Python functions exposed to the model as tools.

A tool is an ordinary (sync) function with type hints. Its JSON schema is
derived from the signature with pydantic, arguments sent by the model are
validated against it, and execution goes through the existing
``ToolRegistry`` / ``ToolInvoker`` so capability policies and durable human
approval keep applying. MCP stays an optional adapter: an MCP tool can be
wrapped in a function and registered the same way.
"""

from __future__ import annotations

import inspect
import json
from dataclasses import dataclass, field
from typing import Any, Callable, get_type_hints

from pydantic import BaseModel, ConfigDict, ValidationError, create_model

from rkjo_kernel.llm.models import LLMToolSpec
from rkjo_kernel.tools.context import ToolExecutionContext
from rkjo_kernel.tools.descriptor import ToolDescriptor
from rkjo_kernel.tools.registry import ToolRegistry

_CONTEXT_PARAMETER_NAMES = {"context", "tool_context"}


class ToolArgumentError(ValueError):
    """The model sent arguments that do not match the tool schema."""


@dataclass(frozen=True)
class FunctionTool:
    """A Python callable declared to the model."""

    name: str
    description: str
    func: Callable[..., Any]
    arguments_model: type[BaseModel]
    context_parameter: str | None = None
    requires_approval: bool = False
    timeout_ms: int = 30_000
    tags: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_callable(
        cls,
        func: Callable[..., Any],
        *,
        name: str | None = None,
        description: str | None = None,
        requires_approval: bool = False,
        timeout_ms: int = 30_000,
        tags: tuple[str, ...] = (),
        metadata: dict[str, Any] | None = None,
    ) -> "FunctionTool":
        tool_name = (name or func.__name__).strip().lower()
        if not tool_name or " " in tool_name:
            raise ValueError("Tool name must be a non-empty identifier.")
        doc = inspect.getdoc(func) or ""
        tool_description = (description or doc.split("\n\n")[0]).strip()
        if not tool_description:
            raise ValueError(
                f"Tool '{tool_name}' needs a description or a docstring."
            )
        hints = get_type_hints(func)
        fields: dict[str, Any] = {}
        context_parameter: str | None = None
        for parameter in inspect.signature(func).parameters.values():
            if parameter.kind in (
                inspect.Parameter.VAR_POSITIONAL,
                inspect.Parameter.VAR_KEYWORD,
            ):
                raise ValueError("Tools cannot use *args or **kwargs.")
            annotation = hints.get(parameter.name, Any)
            if (
                annotation is ToolExecutionContext
                or parameter.name in _CONTEXT_PARAMETER_NAMES
            ):
                context_parameter = parameter.name
                continue
            default = (
                ...
                if parameter.default is inspect.Parameter.empty
                else parameter.default
            )
            fields[parameter.name] = (annotation, default)
        model = create_model(
            f"{tool_name.title().replace('_', '')}Arguments",
            __config__=ConfigDict(extra="forbid"),
            **fields,
        )
        return cls(
            name=tool_name,
            description=tool_description,
            func=func,
            arguments_model=model,
            context_parameter=context_parameter,
            requires_approval=requires_approval,
            timeout_ms=timeout_ms,
            tags=tuple(tags),
            metadata=dict(metadata or {}),
        )

    @property
    def parameters_schema(self) -> dict[str, Any]:
        schema = self.arguments_model.model_json_schema()
        schema.pop("title", None)
        for prop in schema.get("properties", {}).values():
            if isinstance(prop, dict):
                prop.pop("title", None)
        schema.setdefault("properties", {})
        schema["type"] = "object"
        return schema

    def spec(self) -> LLMToolSpec:
        return LLMToolSpec(
            name=self.name,
            description=self.description,
            parameters=self.parameters_schema,
        )

    def descriptor(self) -> ToolDescriptor:
        return ToolDescriptor(
            name=self.name,
            display_name=self.name.replace("_", " ").title(),
            description=self.description,
            input_schema=self.parameters_schema,
            tags=list(self.tags),
            timeout_ms=self.timeout_ms,
            metadata={
                **self.metadata,
                "kind": "python_function",
                "requires_approval": self.requires_approval,
            },
        )

    def validate(self, arguments: dict[str, Any]) -> dict[str, Any]:
        try:
            parsed = self.arguments_model.model_validate(arguments)
        except ValidationError as exc:
            raise ToolArgumentError(
                f"Invalid arguments for tool '{self.name}': "
                + "; ".join(
                    f"{'.'.join(str(p) for p in err['loc']) or '<root>'}: {err['msg']}"
                    for err in exc.errors()
                )
            ) from exc
        return {key: getattr(parsed, key) for key in self.arguments_model.model_fields}

    def handler(self, payload: dict[str, Any], context: Any) -> Any:
        """ToolRegistry-compatible handler ``(payload, context) -> output``."""
        kwargs = self.validate(payload)
        if self.context_parameter is not None:
            kwargs[self.context_parameter] = context
        return self.func(**kwargs)


def tool(
    func: Callable[..., Any] | None = None,
    *,
    name: str | None = None,
    description: str | None = None,
    requires_approval: bool = False,
    timeout_ms: int = 30_000,
    tags: tuple[str, ...] = (),
) -> Any:
    """Decorator turning a function into a :class:`FunctionTool`.

    Usage::

        @tool
        def get_weather(city: str, unit: str = "celsius") -> dict:
            '''Return the current weather for a city.'''

        @tool(requires_approval=True)
        def send_email(to: str, body: str) -> str:
            '''Send an email.'''
    """

    def wrap(inner: Callable[..., Any]) -> FunctionTool:
        return FunctionTool.from_callable(
            inner,
            name=name,
            description=description,
            requires_approval=requires_approval,
            timeout_ms=timeout_ms,
            tags=tags,
        )

    if func is not None:
        return wrap(func)
    return wrap


def as_function_tool(value: FunctionTool | Callable[..., Any]) -> FunctionTool:
    if isinstance(value, FunctionTool):
        return value
    if callable(value):
        return FunctionTool.from_callable(value)
    raise TypeError(f"Cannot use {value!r} as a tool.")


def register_function_tools(
    registry: ToolRegistry,
    tools: list[FunctionTool] | tuple[FunctionTool, ...],
) -> None:
    for item in tools:
        registry.register(item.descriptor(), item.handler)


def serialize_tool_output(output: Any) -> str:
    """Render a tool output as the text the model reads back."""
    if isinstance(output, str):
        return output or "(empty)"
    if isinstance(output, BaseModel):
        return output.model_dump_json()
    try:
        return json.dumps(output, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return str(output)
