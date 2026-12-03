"""Smoke tests: every health module imports and states its status."""

import importlib

import pytest

MODULES = [
    "patient",
    "consent",
    "medical_safety",
    "medical_knowledge",
    "data_protection",
    "audit",
]


@pytest.mark.parametrize("name", MODULES)
def test_module_imports_and_is_documented(name):
    module = importlib.import_module(f"rkjo_health.{name}")
    assert module.__doc__ and module.__doc__.strip()
