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

"""Tests for the encapsulated WebDriver pool singleton manager."""

from unittest.mock import MagicMock, patch

import superset.mcp_service.screenshot.webdriver_pool as webdriver_pool
from superset.mcp_service.screenshot.webdriver_pool import (
    _WebDriverPoolManager,
    get_webdriver_pool,
    shutdown_webdriver_pool,
)


class _FakeApp:
    config = {"WEBDRIVER_POOL": {"MAX_POOL_SIZE": 3}}


def test_manager_lazily_creates_pool_once():
    """get() creates the pool on first call and reuses it thereafter."""
    manager = _WebDriverPoolManager()
    assert manager._pool is None

    with patch.object(webdriver_pool, "current_app", _FakeApp()):
        pool = manager.get()
        assert pool is manager.get()

    assert pool.max_pool_size == 3


def test_manager_shutdown_clears_pool():
    """shutdown() destroys the pool and resets the reference so it recreates."""
    manager = _WebDriverPoolManager()
    fake_pool = MagicMock()
    manager._pool = fake_pool

    manager.shutdown()

    fake_pool.shutdown.assert_called_once()
    assert manager._pool is None


def test_shutdown_is_noop_when_no_pool():
    """shutdown() on an unused manager does nothing and stays clean."""
    manager = _WebDriverPoolManager()
    manager.shutdown()
    assert manager._pool is None


def test_manager_instances_are_isolated():
    """Two managers hold independent pool state (no shared module global)."""
    manager_a = _WebDriverPoolManager()
    manager_b = _WebDriverPoolManager()

    with patch.object(webdriver_pool, "current_app", _FakeApp()):
        manager_a.get()

    assert manager_a._pool is not None
    assert manager_b._pool is None


def test_module_functions_delegate_to_singleton(monkeypatch):
    """Module-level helpers operate on the _pool_manager singleton."""
    fresh = _WebDriverPoolManager()
    monkeypatch.setattr(webdriver_pool, "_pool_manager", fresh)

    with patch.object(webdriver_pool, "current_app", _FakeApp()):
        pool = get_webdriver_pool()

    assert pool is fresh._pool

    shutdown_webdriver_pool()
    assert fresh._pool is None
