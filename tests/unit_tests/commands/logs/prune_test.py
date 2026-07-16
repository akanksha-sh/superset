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

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from freezegun import freeze_time


def _run_and_capture_cutoff(retention_period_days: int) -> datetime:
    from superset.commands.logs.prune import LogPruneCommand

    captured: dict[str, datetime] = {}

    def fake_execute(stmt):  # noqa: ANN001
        for param in stmt.compile().params.values():
            if isinstance(param, datetime):
                captured["cutoff"] = param
        result = MagicMock()
        result.scalars.return_value.all.return_value = []
        return result

    session = MagicMock()
    session.execute.side_effect = fake_execute

    with patch("superset.commands.logs.prune.db") as mock_db:
        mock_db.session = session
        LogPruneCommand(retention_period_days=retention_period_days).run()

    return captured["cutoff"]


@freeze_time("2024-01-15 12:00:00")
def test_prune_cutoff_exact_value_is_naive_utc() -> None:
    """
    With time frozen, the cutoff equals the naive UTC ``now`` minus the
    retention period. This pins the migration from ``datetime.utcnow()`` to
    ``datetime.now(timezone.utc).replace(tzinfo=None)`` to identical output.
    """
    cutoff = _run_and_capture_cutoff(30)
    assert cutoff.tzinfo is None
    assert cutoff == datetime(2024, 1, 15, 12, 0, 0) - timedelta(days=30)
    # It must match naive UTC (not local time).
    assert cutoff == datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(
        days=30
    )


def test_prune_cutoff_is_naive_utc() -> None:
    """
    The retention cutoff is a naive UTC datetime matching how Log.dttm is
    stored (datetime.utcnow, no tzinfo). Using a timezone-aware cutoff would
    raise "operator does not exist: timestamp without time zone" on PostgreSQL.
    """
    from superset.commands.logs.prune import LogPruneCommand

    captured: dict[str, datetime] = {}

    def fake_execute(stmt):  # noqa: ANN001
        # Capture the bound cutoff value from the WHERE clause.
        for param in stmt.compile().params.values():
            if isinstance(param, datetime):
                captured["cutoff"] = param
        result = MagicMock()
        result.scalars.return_value.all.return_value = []
        return result

    session = MagicMock()
    session.execute.side_effect = fake_execute

    with patch("superset.commands.logs.prune.db") as mock_db:
        mock_db.session = session
        LogPruneCommand(retention_period_days=30).run()

    cutoff = captured["cutoff"]
    # The cutoff must be timezone-naive to match Log.dttm column type.
    assert cutoff.tzinfo is None

    expected = datetime.utcnow() - timedelta(days=30)
    # Allow a small delta for execution time between computing the two values.
    assert abs((cutoff - expected).total_seconds()) < 60
