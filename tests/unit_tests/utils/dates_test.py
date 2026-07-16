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

from datetime import datetime, timezone

from freezegun import freeze_time

from superset.utils.dates import datetime_to_epoch, EPOCH, now_as_float


def test_epoch_is_naive() -> None:
    # EPOCH stays timezone-naive so datetime_to_epoch can subtract it from
    # naive datetimes and pass it to pytz.utc.localize.
    assert EPOCH.tzinfo is None
    assert EPOCH == datetime(1970, 1, 1)


@freeze_time("2024-01-15 12:00:00")
def test_now_as_float_matches_naive_utc() -> None:
    # now_as_float must produce the same epoch-millis as the naive UTC clock,
    # unchanged by the datetime.utcnow() -> datetime.now(timezone.utc) migration.
    expected = datetime_to_epoch(datetime.now(timezone.utc).replace(tzinfo=None))
    assert now_as_float() == expected
    assert now_as_float() == datetime_to_epoch(datetime(2024, 1, 15, 12, 0, 0))


def test_datetime_to_epoch_naive_and_aware_agree() -> None:
    # A naive UTC datetime and its timezone-aware counterpart map to the same
    # epoch, so mixing the two representations does not change serialized output.
    naive = datetime(2024, 1, 15, 12, 0, 0)
    aware = naive.replace(tzinfo=timezone.utc)
    assert datetime_to_epoch(naive) == datetime_to_epoch(aware)
