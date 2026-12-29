"""Test bootstrap: import this directory as the package ``print_bridge_plugin``."""

from __future__ import annotations

import importlib
import importlib.util
import sys
from pathlib import Path

import pytest

PACKAGE = "print_bridge_plugin"
_ROOT = Path(__file__).resolve().parents[1]
sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != _ROOT]


def _load_plugin_package():
    if PACKAGE in sys.modules:
        return sys.modules[PACKAGE]
    spec = importlib.util.spec_from_file_location(
        PACKAGE, _ROOT / "__init__.py", submodule_search_locations=[str(_ROOT)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[PACKAGE] = module
    spec.loader.exec_module(module)
    return module


plugin = _load_plugin_package()


@pytest.fixture
def plugin_module():
    return plugin


@pytest.fixture(autouse=True)
def clean_settings(monkeypatch):
    importlib.import_module(f"{PACKAGE}").set_settings_provider(None)
    for key in list(importlib.import_module(f"{PACKAGE}")._pending):
        importlib.import_module(f"{PACKAGE}")._pending.pop(key, None)
    monkeypatch.delenv("WEIXIN_HOME_CHANNEL", raising=False)
    yield
    importlib.import_module(f"{PACKAGE}").set_settings_provider(None)
