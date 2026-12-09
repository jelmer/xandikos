# Xandikos
# Copyright (C) 2026 Jelmer Vernooĳ <jelmer@jelmer.uk>, et al.
#
# This program is free software; you can redistribute it and/or
# modify it under the terms of the GNU General Public License
# as published by the Free Software Foundation; version 3
# of the License or (at your option) any later version of
# the License.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston,
# MA  02110-1301, USA.

"""Prometheus metrics.

prometheus_client is an optional dependency. Without it the metrics defined
here accept updates and discard them.
"""

from . import version_string

try:
    from prometheus_client import Counter, Gauge, Histogram
except ModuleNotFoundError:

    class _NoopMetric:
        def __init__(self, *args, **kwargs) -> None:
            pass

        def labels(self, *args, **kwargs) -> "_NoopMetric":
            return self

        def inc(self, amount: float = 1) -> None:
            pass

        def set(self, value: float) -> None:
            pass

        def observe(self, amount: float) -> None:
            pass

    Counter = Gauge = Histogram = _NoopMetric  # type: ignore[assignment,misc]


# Label value used for request methods and REPORT types that the server does
# not know about. These are chosen by the client, so using them as label
# values verbatim would allow unbounded label cardinality.
OTHER = "other"

build_info = Gauge("xandikos_build_info", "Xandikos version", ["version"])
build_info.labels(version_string).set(1)

dav_request_duration = Histogram(
    "xandikos_dav_request_duration_seconds",
    "Time spent handling DAV requests",
    ["method"],
)

dav_reports = Counter(
    "xandikos_dav_reports_total",
    "Number of REPORT requests, by report type",
    ["report"],
)

store_filter_queries = Counter(
    "xandikos_store_filter_queries_total",
    "Number of filtered store queries, by whether the index could be used",
    ["strategy"],
)

index_lookups = Counter(
    "xandikos_index_lookups_total",
    "Number of per-item index lookups during filtered store queries",
    ["result"],
)

collection_changes = Counter(
    "xandikos_collection_changes_total",
    "Number of changes made to collections",
    ["kind"],
)

auth_failures = Counter(
    "xandikos_auth_failures_total",
    "Number of requests rejected by HTTP Basic authentication",
)

itip_deliveries = Counter(
    "xandikos_itip_deliveries_total",
    "Number of iTIP messages delivered, by transport and outcome",
    ["transport", "result"],
)

push_notifications = Counter(
    "xandikos_push_notifications_total",
    "Number of WebDAV-Push notifications sent, by outcome",
    ["result"],
)
