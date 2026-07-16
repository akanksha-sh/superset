# Licensed to the Apache Software Foundation (ASF) under one
# or more contributor license agreements.  See the NOTICE file
# distributed with this work for additional information
# regarding copyright ownership.  The ASF licenses this file
# to you under the Apache License, Version 2.0 (the
# "License"); you may not use this file except in compliance
# with the License.  You may obtain a copy of the License at
#
#   http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing,
# software distributed under the License is distributed on an
# "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY
# KIND, either express or implied.  See the License for the
# specific language governing permissions and limitations
# under the License.

"""
ChartTypeRegistry — central registry mapping chart_type strings to plugins.

Replaces the four previously-scattered dispatch locations:
  - schema_validator.py: chart_type_validators dict
  - dataset_validator.py: isinstance branches in _extract_column_references()
  - chart_utils.py: if/elif chain in map_config_to_form_data()
  - dataset_validator.py: isinstance branches in normalize_column_names()

Usage::

    from superset.mcp_service.chart.registry import get_registry

    plugin = get_registry().get("xy")
    if plugin is None:
        raise ValueError("Unknown chart type: xy")
    form_data = plugin.to_form_data(config, dataset_id)
"""

from __future__ import annotations

import logging
import sys
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from superset.mcp_service.chart.plugin import ChartTypePlugin

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Plugin filter — replaced atomically by configure() at app startup.
# Default: all registered plugins visible (no disabled set, no callable).
# ---------------------------------------------------------------------------

PluginEnabledFunc = Callable[[str], bool]


@dataclass(frozen=True)
class _PluginFilterConfig:
    disabled_plugins: frozenset[str] = field(default_factory=frozenset)
    enabled_func: PluginEnabledFunc | None = None


class _ChartTypeRegistry:
    """Encapsulated chart type plugin registry.

    Holds all mutable state (registered plugins, lazy-load flags, and the
    runtime filter config) as instance attributes guarded by a re-entrant lock.
    Keeping the state on an object rather than in module-level globals avoids
    the ``global`` mutation that PLW0603 flags as a thread-safety and
    testability hazard, while preserving the module-level function API below.
    """

    def __init__(self) -> None:
        self._plugins: dict[str, "ChartTypePlugin"] = {}
        self._plugins_loaded = False
        self._plugins_load_failed = False
        self._filter_config = _PluginFilterConfig()
        self._lock = threading.RLock()

    def _ensure_plugins_loaded(self) -> None:
        """Lazily import the plugins package to populate the registry.

        Called before every registry lookup so the registry is always populated,
        even when callers (tests, chart_utils, validators) import this module
        directly without first importing app.py.
        """
        if self._plugins_loaded or self._plugins_load_failed:
            return
        with self._lock:
            if not self._plugins_loaded and not self._plugins_load_failed:
                registry_before_import = dict(self._plugins)
                try:
                    import superset.mcp_service.chart.plugins  # noqa: F401

                    self._plugins_loaded = True
                except Exception:  # noqa: BLE001 — plugin import may raise anything
                    self._plugins.clear()
                    self._plugins.update(registry_before_import)
                    self._plugins_load_failed = True
                    logger.exception(
                        "Failed to load built-in chart type plugins; "
                        "further lookups will return None"
                    )

    def configure(
        self,
        disabled: Iterable[str] | None = None,
        enabled_func: PluginEnabledFunc | None = None,
    ) -> None:
        """Set runtime plugin filters. Called once during app initialization.

        Replaces the filter config atomically with a single assignment so
        concurrent readers always observe a consistent
        (disabled_plugins, enabled_func) pair.

        Args:
            disabled: chart_type strings to suppress. Accepts any iterable (set,
                frozenset, list, tuple). Ignored when enabled_func is provided.
            enabled_func: callable(chart_type) -> bool.  When set, overrides
                ``disabled``.  Must be cheap and in-process — no network I/O per
                call.  On exception the registry fails *closed* (plugin hidden).
        """
        if enabled_func is not None and not callable(enabled_func):
            raise TypeError("enabled_func must be callable or None")

        new_config = _PluginFilterConfig(
            disabled_plugins=frozenset(disabled or ()),
            enabled_func=enabled_func,
        )
        self._filter_config = new_config

        if new_config.disabled_plugins:
            logger.info(
                "MCP chart plugins disabled: %s", sorted(new_config.disabled_plugins)
            )
        if new_config.enabled_func is not None:
            logger.info(
                "MCP chart plugin dynamic filter configured: %r",
                new_config.enabled_func,
            )

    def _is_plugin_enabled(self, chart_type: str) -> bool:
        """Return True if the plugin is currently enabled (not filtered out)."""
        config = self._filter_config  # read once — atomic reference in CPython
        if config.enabled_func is not None:
            try:
                return bool(config.enabled_func(chart_type))
            except Exception:  # noqa: BLE001 — operator callable may raise anything
                logger.warning(
                    "MCP_CHART_PLUGIN_ENABLED_FUNC raised for chart_type=%r; "
                    "failing closed (plugin hidden)",
                    chart_type,
                    exc_info=True,
                )
                return False
        return chart_type not in config.disabled_plugins

    def register(self, plugin: "ChartTypePlugin") -> None:
        """Register a chart type plugin in the registry."""
        if not plugin.chart_type:
            raise ValueError(
                f"{type(plugin).__name__} must define a non-empty chart_type"
            )
        with self._lock:
            if plugin.chart_type in self._plugins:
                logger.warning(
                    "Overwriting existing plugin for chart_type=%r", plugin.chart_type
                )
            for existing in self._plugins.values():
                if existing.chart_type == plugin.chart_type:
                    continue
                colliding = plugin.native_viz_types.keys() & existing.native_viz_types
                if colliding:
                    # display_name_for_viz_type() resolves to the first plugin in
                    # iteration order, making the later registration unreachable.
                    logger.warning(
                        "Plugin %r declares native_viz_types %s already claimed by "
                        "plugin %r; viz_type display-name lookups will resolve to "
                        "the earlier registration",
                        plugin.chart_type,
                        sorted(colliding),
                        existing.chart_type,
                    )
            self._plugins[plugin.chart_type] = plugin
        logger.debug("Registered chart plugin: %r", plugin.chart_type)

    def get(self, chart_type: str) -> "ChartTypePlugin | None":
        """Return the plugin for chart_type, or None if unknown or disabled."""
        self._ensure_plugins_loaded()
        if chart_type not in self._plugins or not self._is_plugin_enabled(chart_type):
            return None
        return self._plugins[chart_type]

    def all_types(self) -> list[str]:
        """Return enabled registered chart type strings in insertion order."""
        self._ensure_plugins_loaded()
        return [ct for ct in self._plugins if self._is_plugin_enabled(ct)]

    def is_registered(self, chart_type: str) -> bool:
        """Return True if chart_type has a registered plugin, regardless of state.

        Use this to distinguish an unknown chart type from a disabled one.
        Use is_enabled() to check whether the plugin is currently available.
        """
        self._ensure_plugins_loaded()
        return chart_type in self._plugins

    def is_enabled(self, chart_type: str) -> bool:
        """Return True if chart_type is registered AND currently enabled."""
        self._ensure_plugins_loaded()
        return chart_type in self._plugins and self._is_plugin_enabled(chart_type)

    def display_name_for_viz_type(self, viz_type: str) -> str | None:
        """Return the user-facing display name for a Superset-internal viz_type.

        Searches every registered plugin's ``native_viz_types`` mapping.
        Returns None if no plugin recognises the viz_type.

        Example::

            display_name_for_viz_type("echarts_timeseries_line")  # "Line Chart"
            display_name_for_viz_type("pivot_table_v2")           # "Pivot Table"
            display_name_for_viz_type("unknown_type")             # None
        """
        self._ensure_plugins_loaded()
        for plugin in self._plugins.values():
            name = plugin.native_viz_types.get(viz_type)
            if name is not None:
                return name
        return None

    def reset(self) -> None:
        """Reset all registry state to defaults.

        Only for use in tests that need a clean slate.  Calling this in
        production will discard all registered plugins and any runtime filter
        configuration.  Mutating the encapsulated instance keeps the reset
        contained to this object; it also pops
        ``superset.mcp_service.chart.plugins`` from ``sys.modules`` so lazy
        loading can re-run registration.
        """
        with self._lock:
            self._plugins = {}
            self._plugins_loaded = False
            self._plugins_load_failed = False
            self._filter_config = _PluginFilterConfig()
            sys.modules.pop("superset.mcp_service.chart.plugins", None)


# Process-wide registry singleton. The module-level functions below delegate to
# it so existing imports (``from ...registry import get``) keep working.
_registry = _ChartTypeRegistry()


def _ensure_plugins_loaded() -> None:
    """Lazily import the plugins package to populate the registry."""
    _registry._ensure_plugins_loaded()


def configure(
    disabled: Iterable[str] | None = None,
    enabled_func: PluginEnabledFunc | None = None,
) -> None:
    """Set runtime plugin filters. Called once during app initialization."""
    _registry.configure(disabled=disabled, enabled_func=enabled_func)


def register(plugin: "ChartTypePlugin") -> None:
    """Register a chart type plugin in the registry."""
    _registry.register(plugin)


def get(chart_type: str) -> "ChartTypePlugin | None":
    """Return the plugin for chart_type, or None if unknown or disabled."""
    return _registry.get(chart_type)


def all_types() -> list[str]:
    """Return enabled registered chart type strings in insertion order."""
    return _registry.all_types()


def is_registered(chart_type: str) -> bool:
    """Return True if chart_type has a registered plugin, regardless of state."""
    return _registry.is_registered(chart_type)


def is_enabled(chart_type: str) -> bool:
    """Return True if chart_type is registered AND currently enabled."""
    return _registry.is_enabled(chart_type)


def display_name_for_viz_type(viz_type: str) -> str | None:
    """Return the user-facing display name for a Superset-internal viz_type."""
    return _registry.display_name_for_viz_type(viz_type)


def _reset_for_testing() -> None:
    """Reset all registry state to defaults (test helper).

    Delegates to the encapsulated singleton's ``reset()``.  Because state now
    lives on the ``_registry`` instance, tests can also isolate themselves by
    swapping ``_registry`` for a fresh ``_ChartTypeRegistry`` via
    ``monkeypatch.setattr``.  See ``test_registry.py``.
    """
    _registry.reset()


class _RegistryProxy:
    """Thin proxy exposing registry functions as instance methods."""

    def get(self, chart_type: str) -> "ChartTypePlugin | None":
        return get(chart_type)

    def all_types(self) -> list[str]:
        return all_types()

    def is_registered(self, chart_type: str) -> bool:
        return is_registered(chart_type)

    def is_enabled(self, chart_type: str) -> bool:
        return is_enabled(chart_type)

    def display_name_for_viz_type(self, viz_type: str) -> str | None:
        return display_name_for_viz_type(viz_type)


_PROXY = _RegistryProxy()


def get_registry() -> "_RegistryProxy":
    """Return the module-level registry proxy (convenience wrapper)."""
    return _PROXY
