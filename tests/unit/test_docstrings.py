"""Documentation gate: every public module, class, method, and function has a docstring.

Constitution Principle III requires modular, documented code. This test imports each
public module in ``domain``, ``services``, and ``ui`` and inspects its public objects.
"""

from __future__ import annotations

import importlib
import inspect
import pkgutil

import pytest

PACKAGES = (
    "mobile_data_monitor.domain",
    "mobile_data_monitor.services",
    "mobile_data_monitor.ui",
)


def _public_modules() -> list[str]:
    names: list[str] = []
    for package_name in PACKAGES:
        package = importlib.import_module(package_name)
        for info in pkgutil.iter_modules(package.__path__):
            if info.name.startswith("_"):
                continue
            names.append(f"{package_name}.{info.name}")
    return names


def _public_members(module) -> list[tuple[str, object]]:
    members: list[tuple[str, object]] = []
    for name, obj in vars(module).items():
        if name.startswith("_"):
            continue
        if inspect.isclass(obj) and obj.__module__ == module.__name__:
            members.append((name, obj))
            for attribute_name, attribute in vars(obj).items():
                if attribute_name.startswith("_"):
                    continue
                if inspect.isfunction(attribute):
                    members.append((f"{name}.{attribute_name}", attribute))
        elif inspect.isfunction(obj) and obj.__module__ == module.__name__:
            members.append((name, obj))
    return members


@pytest.mark.parametrize("module_name", _public_modules())
def test_public_objects_have_docstrings(module_name: str) -> None:
    module = importlib.import_module(module_name)
    assert inspect.getdoc(module), f"{module_name} has no module docstring"
    missing = [
        f"{module_name}.{member_name}"
        for member_name, member in _public_members(module)
        if not inspect.getdoc(member)
    ]
    assert missing == []
