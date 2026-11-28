import pytest

from rkjo_kernel.harness.builtin_tools import calculator, current_time
from rkjo_kernel.harness.function_tools import FunctionTool, ToolArgumentError, tool


def test_schema_from_signature_and_docstring():
    @tool
    def search(query: str, limit: int = 5, tags: list[str] | None = None) -> list:
        """Search things.

        Longer explanation that is not part of the description."""
        return []

    assert search.name == "search"
    assert search.description == "Search things."
    schema = search.parameters_schema
    assert schema["required"] == ["query"]
    assert schema["properties"]["limit"] == {"default": 5, "type": "integer"}
    assert schema["additionalProperties"] is False


def test_validation_coerces_and_rejects():
    @tool(name="add_numbers")
    def add(a: int, b: int) -> int:
        """Add."""
        return a + b

    assert add.handler({"a": "2", "b": 3}, None) == 5
    with pytest.raises(ToolArgumentError):
        add.handler({"a": 1}, None)
    with pytest.raises(ToolArgumentError):
        add.handler({"a": 1, "b": 2, "c": 3}, None)


def test_descriptor_carries_approval_flag():
    @tool(requires_approval=True)
    def pay(amount: float) -> str:
        """Pay."""
        return "ok"

    descriptor = pay.descriptor()
    assert descriptor.metadata["requires_approval"] is True
    assert descriptor.input_schema["properties"]["amount"]["type"] == "number"


def test_missing_description_is_rejected():
    def nodoc(x: int) -> int:
        return x

    with pytest.raises(ValueError):
        FunctionTool.from_callable(nodoc)


def test_calculator_is_safe():
    assert calculator.handler({"expression": "(2+3)*4"}, None) == 20
    with pytest.raises(ValueError):
        calculator.handler({"expression": "__import__('os').system('ls')"}, None)
    with pytest.raises(ValueError):
        calculator.handler({"expression": "9**99999"}, None)


def test_current_time_rejects_unknown_zone():
    assert "T" in current_time.handler({}, None)
    with pytest.raises(ValueError):
        current_time.handler({"timezone_name": "Mars/Olympus"}, None)
