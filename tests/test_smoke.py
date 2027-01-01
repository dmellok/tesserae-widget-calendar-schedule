"""Smoke tests for the calendar_schedule widget.

The widget composes calendar_core's ``load_events`` output into a
day-grouped agenda. We patch ``load_events`` so the tests don't reach
out to real ICS feeds, then assert on the day-grouping + sorting
logic that's unique to this widget.
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import server


@pytest.fixture(autouse=True)
def _use_stubbed_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Use the stub app's timezone even if a local Tesserae checkout is installed.

    Its helper otherwise reads the developer's host zone outside a Flask context,
    moving UTC fixtures across midnight.
    """
    monkeypatch.setitem(sys.modules, "app.tz_resolve", None)


def _stub_calendar_core(events: list[dict[str, Any]]) -> MagicMock:
    core = MagicMock()
    core.server_module.load_events.return_value = events
    core.data_dir = "/tmp/calendar_core_unused"
    return core


def _future_today_iso(hours: float) -> str:
    """Build an ISO timestamp ``hours`` from now in UTC. Used by tests
    that need a "today" event whose start / end are still in the future
    relative to the test run; without this the past-event filter would
    drop them if the wall clock has advanced past the hardcoded time."""
    return (datetime.now(UTC) + timedelta(hours=hours)).isoformat()


def _stub_app(tz_setting: str = "UTC") -> MagicMock:
    """Stub of ``flask.current_app`` with the minimum config the widget
    reads: plugin registry + settings store."""
    settings = MagicMock()
    settings.get_section.return_value = {"timezone": tz_setting}
    registry = MagicMock()
    # ``registry.get`` returns the stubbed core when the widget asks for it.
    core = _stub_calendar_core([])
    registry.get.return_value = core
    app = MagicMock()
    app.config = {
        "PLUGIN_REGISTRY": registry,
        "SETTINGS_STORE": settings,
    }
    return app, registry, core, settings


def test_fetch_returns_empty_days_when_no_events() -> None:
    """No events anywhere -> ``days`` is empty by default
    (``skip_empty_days=True``)."""
    app, _registry, _core, _settings = _stub_app()
    with patch.object(server, "current_app", app):
        out = server.fetch(
            options={"days_ahead": "5"},
            settings={},
            ctx={},
        )
    assert "error" not in out
    assert out["days"] == []
    assert out["count"] == 0


def test_fetch_groups_events_into_today_and_tomorrow() -> None:
    """Two events on consecutive days land in their own day buckets,
    sorted with all-day at the top."""
    app, _registry, core, _settings = _stub_app()
    today = datetime.now(UTC).date()
    tomorrow = today + timedelta(days=1)
    core.server_module.load_events.return_value = [
        {
            "summary": "Stand-up",
            "start": _future_today_iso(hours=1),
            "end": _future_today_iso(hours=2),
            "all_day": False,
            "feed_name": "Work",
            "feed_colour": "#3366CC",
            "location": "Zoom",
        },
        {
            "summary": "Book fair",
            "start": tomorrow.isoformat(),
            "end": tomorrow.isoformat(),
            "all_day": True,
            "feed_name": "School",
            "feed_colour": "#22AA88",
            "location": "",
        },
    ]
    with patch.object(server, "current_app", app):
        out = server.fetch(
            options={"days_ahead": "3"},
            settings={},
            ctx={},
        )
    assert "error" not in out
    assert len(out["days"]) == 2
    assert out["days"][0]["is_today"] is True
    assert out["days"][0]["events"][0]["summary"] == "Stand-up"
    assert out["days"][0]["events"][0]["all_day"] is False
    assert out["days"][1]["is_tomorrow"] is True
    assert out["days"][1]["events"][0]["all_day"] is True
    assert out["count"] == 2


def test_past_timed_event_drops_off_today_after_it_ends() -> None:
    """A lunch 12:00 to 13:30 stops appearing on today's bucket once
    13:30 has passed. Without this filter the agenda gets cluttered
    with events that have already happened."""
    app, _registry, core, _settings = _stub_app()
    now = datetime.now(UTC)
    # Event that started two hours ago and ended one hour ago.
    started = now - timedelta(hours=2)
    ended = now - timedelta(hours=1)
    core.server_module.load_events.return_value = [
        {
            "summary": "Lunch with Fred",
            "start": started.isoformat(),
            "end": ended.isoformat(),
            "all_day": False,
        },
    ]
    with patch.object(server, "current_app", app):
        out = server.fetch(options={"days_ahead": "5"}, settings={}, ctx={})
    assert out["count"] == 0
    assert out["days"] == []


def test_currently_running_timed_event_still_shows() -> None:
    """An event that started before now but ends in the future is still
    happening, so it should still appear on today's bucket."""
    app, _registry, core, _settings = _stub_app()
    now = datetime.now(UTC)
    # Started one hour ago, ends in one hour.
    started = now - timedelta(hours=1)
    ending = now + timedelta(hours=1)
    core.server_module.load_events.return_value = [
        {
            "summary": "Conference call",
            "start": started.isoformat(),
            "end": ending.isoformat(),
            "all_day": False,
        },
    ]
    with patch.object(server, "current_app", app):
        out = server.fetch(options={"days_ahead": "5"}, settings={}, ctx={})
    assert out["count"] == 1
    assert out["days"][0]["events"][0]["summary"] == "Conference call"


def _ended_today_event(now: datetime) -> dict[str, Any] | None:
    """A timed event that ended earlier today (UTC), or None when the
    test runs too close to midnight for one to exist."""
    if now.hour < 2:
        return None
    return {
        "summary": "Morning standup",
        "start": (now - timedelta(hours=2)).isoformat(),
        "end": (now - timedelta(hours=1)).isoformat(),
        "all_day": False,
    }


def test_keep_past_today_keeps_events_that_ended_earlier_today() -> None:
    """With ``keep_past_today`` on, an event that already ended today stays
    on today's bucket and is flagged ``past`` so the client can mute it."""
    app, _registry, core, _settings = _stub_app()
    now = datetime.now(UTC)
    ended = _ended_today_event(now)
    if ended is None:
        return
    core.server_module.load_events.return_value = [ended]
    with patch.object(server, "current_app", app):
        out = server.fetch(
            options={"days_ahead": "5", "keep_past_today": True}, settings={}, ctx={}
        )
    assert out["count"] == 1
    assert out["days"][0]["is_today"] is True
    row = out["days"][0]["events"][0]
    assert row["summary"] == "Morning standup"
    assert row["past"] is True
    assert "start_local" in row and "end_local" in row


def test_keep_past_today_still_drops_events_that_ended_before_today() -> None:
    """The option is about today only: yesterday's events go regardless."""
    app, _registry, core, _settings = _stub_app()
    now = datetime.now(UTC)
    yesterday_noon = datetime.combine(
        (now - timedelta(days=1)).date(), time(12, 0), tzinfo=UTC
    )
    core.server_module.load_events.return_value = [
        {
            "summary": "Yesterday's lunch",
            "start": yesterday_noon.isoformat(),
            "end": (yesterday_noon + timedelta(hours=1)).isoformat(),
            "all_day": False,
        },
    ]
    with patch.object(server, "current_app", app):
        out = server.fetch(
            options={"days_ahead": "5", "keep_past_today": True}, settings={}, ctx={}
        )
    assert out["count"] == 0
    assert out["days"] == []


def test_keep_past_today_does_not_flag_running_or_future_events() -> None:
    """Only ended events carry ``past``; a running one and a later one
    render as normal rows, and the ended one sorts first by start."""
    app, _registry, core, _settings = _stub_app()
    now = datetime.now(UTC)
    ended = _ended_today_event(now)
    if ended is None:
        return
    core.server_module.load_events.return_value = [
        {
            "summary": "Later",
            "start": _future_today_iso(1),
            "end": _future_today_iso(2),
            "all_day": False,
        },
        {
            "summary": "Running",
            "start": (now - timedelta(minutes=30)).isoformat(),
            "end": _future_today_iso(0.5),
            "all_day": False,
        },
        ended,
    ]
    with patch.object(server, "current_app", app):
        out = server.fetch(
            options={"days_ahead": "5", "keep_past_today": True}, settings={}, ctx={}
        )
    rows = out["days"][0]["events"]
    assert [r["summary"] for r in rows][0] == "Morning standup"
    assert rows[0].get("past") is True
    assert all("past" not in r for r in rows[1:])


def test_keep_past_today_defaults_off() -> None:
    """Absent the option the existing behaviour holds: ended events go."""
    app, _registry, core, _settings = _stub_app()
    now = datetime.now(UTC)
    ended = _ended_today_event(now)
    if ended is None:
        return
    core.server_module.load_events.return_value = [ended]
    with patch.object(server, "current_app", app):
        out = server.fetch(options={"days_ahead": "5"}, settings={}, ctx={})
    assert out["count"] == 0


def test_multi_day_all_day_event_spans_every_day_it_covers() -> None:
    """A holiday from Friday to Sunday (3 days) should land in Friday,
    Saturday, and Sunday's buckets, not just Friday. iCal carries the
    end as the exclusive Monday-00:00, which we detect and back off."""
    app, _registry, core, _settings = _stub_app()
    today = datetime.now(UTC).date()
    # Friday-to-Sunday holiday starting today. iCal end is Monday-00:00.
    fri = today
    mon_exclusive = today + timedelta(days=3)
    core.server_module.load_events.return_value = [
        {
            "summary": "Long weekend",
            "start": fri.isoformat(),
            "end": (mon_exclusive).isoformat(),
            "all_day": True,
        },
    ]
    with patch.object(server, "current_app", app):
        out = server.fetch(options={"days_ahead": "5"}, settings={}, ctx={})
    # Three days of buckets each carrying the same event.
    summaries_per_day = [[e["summary"] for e in d["events"]] for d in out["days"]]
    assert summaries_per_day[:3] == [
        ["Long weekend"],
        ["Long weekend"],
        ["Long weekend"],
    ]
    assert out["count"] == 3


def test_all_day_rows_carry_true_end_date() -> None:
    """Every copy of a multi-day all-day event carries ``end_date``: the
    inclusive last local date, identical on each copy and NOT clamped to
    the visible window. The client renders the event on each covered day
    and badges the ones that carry on past it, so a holiday running past
    the last visible day still shows where it ends."""
    app, _registry, core, _settings = _stub_app()
    today = datetime.now(UTC).date()
    # A 10-day holiday starting today, shown through a 3-day window.
    core.server_module.load_events.return_value = [
        {
            "summary": "Long holiday",
            "start": today.isoformat(),
            "end": (today + timedelta(days=10)).isoformat(),  # exclusive
            "all_day": True,
        },
    ]
    with patch.object(server, "current_app", app):
        out = server.fetch(options={"days_ahead": "3"}, settings={}, ctx={})
    inclusive_end = (today + timedelta(days=9)).isoformat()
    assert len(out["days"]) == 3
    for day in out["days"]:
        assert day["events"][0]["end_date"] == inclusive_end


def test_timed_rows_have_no_end_date() -> None:
    """``end_date`` is the all-day span marker; timed events carry
    start_local/end_local instead and must not get a badge."""
    app, _registry, core, _settings = _stub_app()
    core.server_module.load_events.return_value = [
        {
            "summary": "standup",
            "start": _future_today_iso(1),
            "end": _future_today_iso(2),
            "all_day": False,
        },
    ]
    with patch.object(server, "current_app", app):
        out = server.fetch(options={"days_ahead": "1"}, settings={}, ctx={})
    assert "end_date" not in out["days"][0]["events"][0]


def test_multi_day_timed_event_spans_every_day() -> None:
    """A conference that starts Friday 09:00 and ends Sunday 17:00
    should appear on Friday, Saturday, and Sunday in the agenda."""
    app, _registry, core, _settings = _stub_app()
    today = datetime.now(UTC).date()
    fri_start = datetime.combine(today, time(9, 0), tzinfo=UTC)
    sun_end = datetime.combine(today + timedelta(days=2), time(17, 0), tzinfo=UTC)
    core.server_module.load_events.return_value = [
        {
            "summary": "PyCon",
            "start": fri_start.isoformat(),
            "end": sun_end.isoformat(),
            "all_day": False,
        },
    ]
    with patch.object(server, "current_app", app):
        out = server.fetch(options={"days_ahead": "5"}, settings={}, ctx={})
    summaries_per_day = [[e["summary"] for e in d["events"]] for d in out["days"][:3]]
    assert summaries_per_day == [["PyCon"], ["PyCon"], ["PyCon"]]
    assert out["count"] == 3


def test_fully_past_multi_day_all_day_event_filtered_out() -> None:
    """A holiday that ended yesterday no longer shows."""
    app, _registry, core, _settings = _stub_app()
    today = datetime.now(UTC).date()
    # Last week's long weekend, fully in the past.
    past_start = today - timedelta(days=7)
    past_end_exclusive = today - timedelta(days=4)  # ended Sun, end-exclusive Mon
    core.server_module.load_events.return_value = [
        {
            "summary": "Last week's holiday",
            "start": past_start.isoformat(),
            "end": past_end_exclusive.isoformat(),
            "all_day": True,
        },
    ]
    with patch.object(server, "current_app", app):
        out = server.fetch(options={"days_ahead": "5"}, settings={}, ctx={})
    assert out["count"] == 0


def test_multi_day_event_in_progress_only_shows_from_today_forward() -> None:
    """A holiday that started yesterday and ends tomorrow shows on
    today and tomorrow, not yesterday (yesterday isn't in the window)."""
    app, _registry, core, _settings = _stub_app()
    today = datetime.now(UTC).date()
    yest = today - timedelta(days=1)
    day_after_tomorrow_exclusive = today + timedelta(days=2)
    core.server_module.load_events.return_value = [
        {
            "summary": "Long weekend in progress",
            "start": yest.isoformat(),
            "end": day_after_tomorrow_exclusive.isoformat(),
            "all_day": True,
        },
    ]
    with patch.object(server, "current_app", app):
        out = server.fetch(options={"days_ahead": "5"}, settings={}, ctx={})
    # Today + tomorrow, not yesterday (out of window).
    assert out["count"] == 2
    assert out["days"][0]["is_today"] is True
    assert out["days"][0]["events"][0]["summary"] == "Long weekend in progress"
    assert out["days"][1]["events"][0]["summary"] == "Long weekend in progress"


def test_all_day_events_come_first_within_a_day() -> None:
    """The screenshot shows All-day events at the top of each day; the
    widget must sort them that way regardless of feed order."""
    app, _registry, core, _settings = _stub_app()
    today = datetime.now(UTC).date()
    core.server_module.load_events.return_value = [
        {
            "summary": "Morning meeting",
            "start": _future_today_iso(1),
            "end": _future_today_iso(2),
            "all_day": False,
            "feed_name": "Work",
            "feed_colour": "#000",
        },
        {
            "summary": "Public holiday",
            "start": today.isoformat(),
            "end": today.isoformat(),
            "all_day": True,
            "feed_name": "Holidays",
            "feed_colour": "#FF0",
        },
    ]
    with patch.object(server, "current_app", app):
        out = server.fetch(options={"days_ahead": "1"}, settings={}, ctx={})
    events = out["days"][0]["events"]
    assert events[0]["all_day"] is True
    assert events[0]["summary"] == "Public holiday"
    assert events[1]["all_day"] is False


def test_show_dot_color_off_omits_colour() -> None:
    """When show_dot_color is False, ``colour`` is None so the client
    renders a blank slot (preserves vertical alignment)."""
    app, _registry, core, _settings = _stub_app()
    core.server_module.load_events.return_value = [
        {
            "summary": "x",
            "start": _future_today_iso(1),
            "end": _future_today_iso(2),
            "all_day": False,
            "feed_name": "y",
            "feed_colour": "#abc",
        }
    ]
    with patch.object(server, "current_app", app):
        out = server.fetch(
            options={"days_ahead": "1", "show_dot_color": False},
            settings={},
            ctx={},
        )
    assert out["days"][0]["events"][0]["colour"] is None


def test_use_symbol_dot_defaults_off_and_is_forwarded() -> None:
    """The client picks a per-colour glyph for the rail node only when this
    is on. It defaults off, and the client reads it as ``=== True``, so the
    key has to be in the payload either way."""
    app, _registry, _core, _settings = _stub_app()
    with patch.object(server, "current_app", app):
        default_out = server.fetch(options={"days_ahead": "1"}, settings={}, ctx={})
        on_out = server.fetch(
            options={"days_ahead": "1", "use_symbol_dot": True}, settings={}, ctx={}
        )
    assert default_out["use_symbol_dot"] is False
    assert on_out["use_symbol_dot"] is True


def test_feed_name_prefix_defaults_off_and_is_forwarded() -> None:
    """The client writes the feed name in front of each title only when
    this is on (issue #15). The prefix is applied client-side so the
    keyword filters keep matching the bare summary; the server just
    forwards the flag and leaves ``feed_name`` on every row."""
    app, _registry, core, _settings = _stub_app()
    # Noon tomorrow UTC: always in the future, never straddles midnight,
    # so the row lands in exactly one day bucket whatever the wall clock.
    noon = datetime.combine(
        datetime.now(UTC).date() + timedelta(days=1), time(12, 0), tzinfo=UTC
    )
    core.server_module.load_events.return_value = [
        {
            "summary": "Standup",
            "start": noon.isoformat(),
            "end": (noon + timedelta(hours=1)).isoformat(),
            "all_day": False,
            "feed_name": "Work",
        },
    ]
    with patch.object(server, "current_app", app):
        default_out = server.fetch(options={"days_ahead": "3"}, settings={}, ctx={})
        on_out = server.fetch(
            options={
                "days_ahead": "3",
                "feed_name_prefix": True,
                "hide_keywords": "work",
            },
            settings={},
            ctx={},
        )
    assert default_out["feed_name_prefix"] is False
    assert on_out["feed_name_prefix"] is True
    rows = [(r["summary"], r["feed_name"]) for d in on_out["days"] for r in d["events"]]
    assert rows == [("Standup", "Work")]


def test_show_location_off_drops_location_field() -> None:
    app, _registry, core, _settings = _stub_app()
    core.server_module.load_events.return_value = [
        {
            "summary": "x",
            "start": _future_today_iso(1),
            "end": _future_today_iso(2),
            "all_day": False,
            "feed_name": "y",
            "feed_colour": "#abc",
            "location": "Hill Media Center",
        }
    ]
    with patch.object(server, "current_app", app):
        out = server.fetch(
            options={"days_ahead": "1", "show_location": False},
            settings={},
            ctx={},
        )
    assert "location" not in out["days"][0]["events"][0]


def test_max_events_per_day_truncates() -> None:
    app, _registry, core, _settings = _stub_app()
    core.server_module.load_events.return_value = [
        {
            "summary": f"event {i}",
            "start": _future_today_iso(1 + i),
            "end": _future_today_iso(2 + i),
            "all_day": False,
            "feed_name": "y",
            "feed_colour": "#abc",
        }
        for i in range(6)
    ]
    with patch.object(server, "current_app", app):
        out = server.fetch(
            options={"days_ahead": "1", "max_events_per_day": 3},
            settings={},
            ctx={},
        )
    assert len(out["days"][0]["events"]) == 3


def test_skip_empty_days_off_keeps_blank_buckets() -> None:
    """``skip_empty_days=False`` shows every day in the window, even
    when the day has no events. Matches the screenshot's "Mon -- no
    events but still listed" pattern (sort of, the screenshot only
    shows populated days; this is the explicit opt-out)."""
    app, _registry, _core, _settings = _stub_app()
    with patch.object(server, "current_app", app):
        out = server.fetch(
            options={"days_ahead": "3", "skip_empty_days": False},
            settings={},
            ctx={},
        )
    assert len(out["days"]) == 3
    for d in out["days"]:
        assert d["events"] == []


def test_always_show_today_keeps_empty_today_column() -> None:
    """``always_show_today`` exempts today from ``skip_empty_days`` so the
    panel always shows the current date, even on a day with nothing on it.
    Without it, a quiet today is dropped and the agenda starts at tomorrow."""
    app, _registry, core, _settings = _stub_app()
    core.server_module.load_events.return_value = [
        {
            "summary": "tomorrow only",
            "start": _future_today_iso(25),
            "end": _future_today_iso(26),
            "all_day": False,
            "feed_name": "y",
            "feed_colour": "#abc",
        }
    ]
    opts = {"days_ahead": "3", "skip_empty_days": True}

    with patch.object(server, "current_app", app):
        without = server.fetch(options=opts, settings={}, ctx={})
        with_today = server.fetch(
            options={**opts, "always_show_today": True}, settings={}, ctx={}
        )

    assert without["days"][0]["is_today"] is False
    assert with_today["days"][0]["is_today"] is True
    assert with_today["days"][0]["events"] == []
    # The empty day is additive, not a re-bucketing of the real event.
    assert with_today["count"] == without["count"]


def test_fetch_does_not_forward_columns_or_scale_options() -> None:
    """``columns`` normalization (auto vs clamped 1..4) and the
    event_title_scale / event_time_scale / event_location_scale /
    day_row_padding_em sliders moved to client.js's normalizeColumns /
    clampScale (see tests/clamp_check.mjs) — ctx.cell.options already
    carries these raw, unclamped, to the browser, so fetch() no longer
    computes or forwards them."""
    app, _registry, _core, _settings = _stub_app()
    with patch.object(server, "current_app", app):
        out = server.fetch(
            options={"columns": "2", "event_title_scale": 9},
            settings={},
            ctx={},
        )
    for key in (
        "columns",
        "event_title_scale",
        "event_time_scale",
        "event_location_scale",
        "day_row_padding_em",
    ):
        assert key not in out


def test_missing_calendar_core_surfaces_error() -> None:
    """No calendar_core installed -> friendly error, no crash."""
    app = MagicMock()
    registry = MagicMock()
    registry.get.return_value = None
    app.config = {"PLUGIN_REGISTRY": registry, "SETTINGS_STORE": MagicMock()}
    with patch.object(server, "current_app", app):
        out = server.fetch(options={}, settings={}, ctx={})
    assert "error" in out
    assert "calendar_core" in out["error"]


def test_filter_window_excludes_events_outside_days_ahead() -> None:
    """Events more than ``days_ahead`` away get filtered out even
    though the core fetch's pad window included them. The widget
    should not surface a "day 8" event when days_ahead=3."""
    app, _registry, core, _settings = _stub_app()
    today = datetime.now(UTC).date()
    far_future = today + timedelta(days=8)
    core.server_module.load_events.return_value = [
        {
            "summary": "should not appear",
            "start": f"{far_future.isoformat()}T09:00:00+00:00",
            "end": f"{far_future.isoformat()}T10:00:00+00:00",
            "all_day": False,
            "feed_name": "y",
            "feed_colour": "#abc",
        }
    ]
    with patch.object(server, "current_app", app):
        out = server.fetch(options={"days_ahead": "3"}, settings={}, ctx={})
    assert out["count"] == 0
    assert out["days"] == []


def test_feeds_filter_parses_comma_separated_list() -> None:
    assert server._parse_feeds_filter("") is None
    assert server._parse_feeds_filter(" ") is None
    assert server._parse_feeds_filter("a,b,c") == ["a", "b", "c"]
    assert server._parse_feeds_filter("a , b,  c  ") == ["a", "b", "c"]
    assert server._parse_feeds_filter("a,,b") == ["a", "b"]


def test_max_events_total_caps_across_all_days() -> None:
    """A single busy day shouldn't shrink the agenda to fit. The
    total cap walks days in display order, fills until the budget runs
    out, and signals via ``truncated=True`` so the client can show the
    'capped' pill."""
    app, _registry, core, _settings = _stub_app()
    today = datetime.now(UTC).date()
    tomorrow = today + timedelta(days=1)
    core.server_module.load_events.return_value = [
        # Eight events today
        *[
            {
                "summary": f"today-{i}",
                "start": _future_today_iso(1 + i),
                "end": _future_today_iso(2 + i),
                "all_day": False,
                "feed_name": "y",
                "feed_colour": "#abc",
            }
            for i in range(8)
        ],
        # Two events tomorrow
        *[
            {
                "summary": f"tom-{i}",
                "start": f"{tomorrow.isoformat()}T{9 + i:02d}:00:00+00:00",
                "end": f"{tomorrow.isoformat()}T{10 + i:02d}:00:00+00:00",
                "all_day": False,
                "feed_name": "y",
                "feed_colour": "#abc",
            }
            for i in range(2)
        ],
    ]
    with patch.object(server, "current_app", app):
        out = server.fetch(
            options={"days_ahead": "2", "max_events_total": 5},
            settings={},
            ctx={},
        )
    # Total events across all days <= cap; today gets truncated, tomorrow drops.
    total = sum(len(d["events"]) for d in out["days"])
    assert total == 5
    assert out["truncated"] is True
    # First day still present and partially populated, second day dropped entirely.
    assert len(out["days"]) == 1
    assert len(out["days"][0]["events"]) == 5


def test_max_events_total_zero_means_no_cap() -> None:
    """0 leaves everything intact and never sets ``truncated``."""
    app, _registry, core, _settings = _stub_app()
    core.server_module.load_events.return_value = [
        {
            "summary": f"event-{i}",
            "start": _future_today_iso(1 + i),
            "end": _future_today_iso(2 + i),
            "all_day": False,
            "feed_name": "y",
            "feed_colour": "#abc",
        }
        for i in range(4)
    ]
    with patch.object(server, "current_app", app):
        out = server.fetch(
            options={"days_ahead": "1", "max_events_total": 0},
            settings={},
            ctx={},
        )
    assert sum(len(d["events"]) for d in out["days"]) == 4
    assert out["truncated"] is False


def test_show_title_defaults_to_true_and_is_forwarded() -> None:
    """``show_title`` lands in the payload unchanged so client.js can
    paint the chrome conditionally. Default is on (matches Spectra
    widget convention)."""
    app, _registry, _core, _settings = _stub_app()
    with patch.object(server, "current_app", app):
        default_out = server.fetch(options={"days_ahead": "1"}, settings={}, ctx={})
        off_out = server.fetch(
            options={"days_ahead": "1", "show_title": False}, settings={}, ctx={}
        )
    assert default_out["show_title"] is True
    assert off_out["show_title"] is False


# -- keyword filters (discussion #193) -------------------------------------


def _three_events() -> list[dict[str, Any]]:
    return [
        {
            "summary": "Lunch with Poppy",
            "start": _future_today_iso(1),
            "end": _future_today_iso(2),
            "all_day": False,
            "feed_name": "y",
            "feed_colour": "#abc",
            "location": "Cafe Rosa",
        },
        {
            "summary": "Dentist",
            "start": _future_today_iso(3),
            "end": _future_today_iso(4),
            "all_day": False,
            "feed_name": "y",
            "feed_colour": "#abc",
        },
        {
            "summary": "Standup",
            "start": _future_today_iso(5),
            "end": _future_today_iso(6),
            "all_day": False,
            "feed_name": "y",
            "feed_colour": "#abc",
            "location": "Cafe Rosa",
        },
    ]


def _titles(out: dict[str, Any]) -> list[str]:
    return [e["summary"] for d in out["days"] for e in d["events"]]


def _run(options: dict[str, Any]) -> dict[str, Any]:
    app, _registry, core, _settings = _stub_app()
    core.server_module.load_events.return_value = _three_events()
    with patch.object(server, "current_app", app):
        return server.fetch(options={"days_ahead": "1", **options}, settings={}, ctx={})


def test_hide_keywords_drops_matching_events() -> None:
    """The ask: hide a recurring "Lunch with Poppy" by typing "Lunch"."""
    assert _titles(_run({"hide_keywords": "lunch"})) == ["Dentist", "Standup"]


def test_hide_keywords_is_case_insensitive_and_matches_part_of_a_word() -> None:
    assert _titles(_run({"hide_keywords": "LUNCH"})) == ["Dentist", "Standup"]
    assert _titles(_run({"hide_keywords": "dent"})) == ["Lunch with Poppy", "Standup"]


def test_hide_keywords_accepts_several_terms() -> None:
    assert _titles(_run({"hide_keywords": "lunch, dentist"})) == ["Standup"]


def test_hide_keywords_matches_the_location_too() -> None:
    """Filtering on a place drops everything there without naming each event."""
    assert _titles(_run({"hide_keywords": "cafe rosa"})) == ["Dentist"]


def test_hide_keywords_ignores_the_location_when_locations_are_hidden() -> None:
    """Matching text the panel doesn't show would look like events vanishing
    for no reason."""
    out = _run({"hide_keywords": "cafe rosa", "show_location": False})
    assert _titles(out) == ["Lunch with Poppy", "Dentist", "Standup"]


def test_blank_and_comma_only_filters_change_nothing() -> None:
    """An empty term must not match every event and empty the agenda."""
    for value in ("", "   ", ",", " , , "):
        assert len(_titles(_run({"hide_keywords": value}))) == 3


def test_only_keywords_restricts_to_matches() -> None:
    assert _titles(_run({"only_keywords": "standup"})) == ["Standup"]


def test_only_and_hide_combine() -> None:
    """An event must match "only" and must not match "hide"."""
    out = _run({"only_keywords": "cafe rosa", "hide_keywords": "lunch"})
    assert _titles(out) == ["Standup"]


# -- location style (issue #11) -------------------------------------------


def test_shorten_location_takes_the_part_before_the_first_comma() -> None:
    assert server._shorten_location("Cafe Rosa, 12 High St, Springfield") == "Cafe Rosa"
    assert server._shorten_location("Cafe Rosa\n12 High St") == "Cafe Rosa"
    assert server._shorten_location("  Cafe Rosa  ") == "Cafe Rosa"
    assert server._shorten_location("Cafe Rosa") == "Cafe Rosa"
    # No leading part: keep the whole string rather than show nothing.
    assert server._shorten_location(", 12 High St") == ", 12 High St"
    assert server._shorten_location("") == ""


def _run_location(options: dict[str, Any], location: str) -> dict[str, Any]:
    app, _registry, core, _settings = _stub_app()
    core.server_module.load_events.return_value = [
        {
            "summary": "Lunch",
            "start": _future_today_iso(1),
            "end": _future_today_iso(2),
            "all_day": False,
            "feed_name": "y",
            "feed_colour": "#abc",
            "location": location,
        }
    ]
    with patch.object(server, "current_app", app):
        return server.fetch(options={"days_ahead": "1", **options}, settings={}, ctx={})


def test_location_style_defaults_to_full_and_keeps_the_whole_string() -> None:
    out = _run_location({}, "Cafe Rosa, 12 High St")
    assert out["location_style"] == "full"
    assert out["days"][0]["events"][0]["location"] == "Cafe Rosa, 12 High St"


def test_location_style_line_is_forwarded_and_leaves_the_text_alone() -> None:
    """One-line clipping is CSS; the server only forwards the style."""
    out = _run_location({"location_style": "line"}, "Cafe Rosa, 12 High St")
    assert out["location_style"] == "line"
    assert out["days"][0]["events"][0]["location"] == "Cafe Rosa, 12 High St"


def test_location_style_short_trims_at_the_first_comma() -> None:
    out = _run_location({"location_style": "short"}, "Cafe Rosa, 12 High St")
    assert out["location_style"] == "short"
    assert out["days"][0]["events"][0]["location"] == "Cafe Rosa"


def test_location_style_short_wrap_trims_at_the_first_comma_too() -> None:
    """Same trim as "short"; the client lets the result wrap instead of
    clipping it to one row."""
    out = _run_location({"location_style": "short_wrap"}, "Cafe Rosa, 12 High St")
    assert out["location_style"] == "short_wrap"
    assert out["days"][0]["events"][0]["location"] == "Cafe Rosa"


def test_location_style_unknown_falls_back_to_full() -> None:
    out = _run_location({"location_style": "tiny"}, "Cafe Rosa, 12 High St")
    assert out["location_style"] == "full"
    assert out["days"][0]["events"][0]["location"] == "Cafe Rosa, 12 High St"


def test_short_location_is_what_the_keyword_filters_see() -> None:
    """The filters act on what the panel shows: with the address trimmed
    off, a hide word that only matched the address no longer fires."""
    hidden_by_address = _run_location(
        {"hide_keywords": "high st"}, "Cafe Rosa, 12 High St"
    )
    assert _titles(hidden_by_address) == []
    kept = _run_location(
        {"hide_keywords": "high st", "location_style": "short"}, "Cafe Rosa, 12 High St"
    )
    assert _titles(kept) == ["Lunch"]


def test_feed_symbol_is_forwarded_and_kept_out_of_the_summary() -> None:
    """A feed's symbol (Calendar Feeds, Tesserae 0.418.0) rides on the row as
    ``symbol`` so the client can draw it as the rail node. It is not folded
    into the summary, so the keyword filters don't match it."""
    app, _registry, core, _settings = _stub_app()
    core.server_module.load_events.return_value = [
        {
            "summary": "Standup",
            "start": _future_today_iso(1),
            "end": _future_today_iso(2),
            "all_day": False,
            "feed_colour": "#ff0000",
            "feed_symbol": " 💼 ",
        },
        {
            "summary": "Dentist",
            "start": _future_today_iso(3),
            "end": _future_today_iso(4),
            "all_day": False,
            "feed_colour": "#0000ff",
        },
    ]
    with patch.object(server, "current_app", app):
        # Three days, not one: near midnight UTC an event a few hours out
        # lands on tomorrow, and a one-day window would drop it for reasons
        # that have nothing to do with the symbol.
        out = server.fetch(
            options={"days_ahead": "3", "hide_keywords": "💼"}, settings={}, ctx={}
        )
    rows = [(r["summary"], r["symbol"]) for d in out["days"] for r in d["events"]]
    assert rows == [("Standup", "💼"), ("Dentist", "")]


def test_options_panel_is_short_and_keeps_saved_cells() -> None:
    """Five options up front, the rest nested or under More options, last;
    no option, choice value or default a saved cell holds has changed."""
    import json

    root = Path(__file__).resolve().parent.parent
    m = json.loads((root / "plugin.json").read_text(encoding="utf-8"))
    opts = m["cell_options"]
    by = {o["name"]: o for o in opts}
    always = [o["name"] for o in opts if not o.get("show_if") and not o.get("advanced")]
    assert always == [
        "feeds_filter",
        "days_ahead",
        "columns",
        "max_events_total",
        "time_format",
    ]
    first_adv = next(i for i, o in enumerate(opts) if o.get("advanced"))
    assert all(o.get("advanced") for o in opts[first_adv:])
    for o in opts:
        for key in o.get("show_if") or {}:
            assert key in by, f"{o['name']} shows on unknown option {key}"
        assert ":" not in o["label"] and "(" not in o["label"], o["label"]
    old = json.loads(
        (root / "tests" / "options_v0_13_3.json").read_text(encoding="utf-8")
    )
    # Every option a saved cell can hold is still there; a new one
    # (cancelled_pattern, 0.14.0) changes nothing a saved cell holds.
    assert set(old) <= set(by)
    for name, was in old.items():
        o = by[name]
        assert o["type"] == was["type"] and o.get("default") == was["default"], name
        assert [c["value"] for c in o.get("choices", [])] == was["values"], name
    assert "—" not in json.dumps(m, ensure_ascii=False)


# ----- cancelled events (#17) -----------------------------------------


def _all_day_today(summary: str, **extra: Any) -> dict[str, Any]:
    today = datetime.now(UTC).date()
    return {
        "summary": summary,
        "start": today.isoformat(),
        "end": (today + timedelta(days=1)).isoformat(),
        "all_day": True,
        "feed_name": "Work",
        "feed_colour": "#abc",
        **extra,
    }


def _cancelled(
    options: dict[str, Any], events: list[dict[str, Any]]
) -> dict[str, bool]:
    app, _registry, core, _settings = _stub_app()
    core.server_module.load_events.return_value = events
    with patch.object(server, "current_app", app):
        out = server.fetch(options={"days_ahead": "1", **options}, settings={}, ctx={})
    return {
        e["summary"]: e.get("cancelled", False)
        for d in out["days"]
        for e in d["events"]
    }


def test_a_cancelled_status_strikes_the_event_through_and_keeps_it() -> None:
    events = [
        _all_day_today("Standup", status="cancelled"),
        _all_day_today("Review", status="confirmed"),
        _all_day_today("Lunch"),
    ]
    assert _cancelled({}, events) == {"Standup": True, "Review": False, "Lunch": False}


def test_the_pattern_matches_the_feed_name() -> None:
    """Google Calendar can't mark an event cancelled; moving it to a calendar
    named "Cancelled" can, and the whole feed then reads as cancelled."""
    events = [
        _all_day_today("Dentist", feed_name="Cancelled"),
        _all_day_today("Gym", feed_name="Personal"),
    ]
    assert _cancelled({"cancelled_pattern": "^cancelled$"}, events) == {
        "Dentist": True,
        "Gym": False,
    }


def test_the_pattern_matches_the_title_and_the_description() -> None:
    events = [
        _all_day_today("[Cancelled] Offsite"),
        _all_day_today("Board meeting", description="CANCELLED: moved to March"),
        _all_day_today("Planning", description="Agenda attached"),
    ]
    assert _cancelled({"cancelled_pattern": r"cancell?ed"}, events) == {
        "[Cancelled] Offsite": True,
        "Board meeting": True,
        "Planning": False,
    }


def test_an_invalid_pattern_is_matched_as_plain_text() -> None:
    events = [_all_day_today("Talk [cancelled"), _all_day_today("Talk")]
    assert _cancelled({"cancelled_pattern": "[cancelled"}, events) == {
        "Talk [cancelled": True,
        "Talk": False,
    }


def test_a_blank_pattern_marks_nothing() -> None:
    events = [_all_day_today("Lunch", feed_name="Cancelled")]
    for value in ("", "   "):
        assert _cancelled({"cancelled_pattern": value}, events) == {"Lunch": False}


def test_text_on_a_colour_fill_does_not_use_surface() -> None:
    """A canvas dashboard sets ``--surface`` to transparent on every widget
    so the page shows through the card. Text drawn on a feed colour (the
    all-day bar, the time chip) that took its colour from ``--surface``
    vanished there, leaving empty bars. It uses ``--on-accent`` instead."""
    import re

    root = Path(__file__).resolve().parent.parent
    src = (root / "client.js").read_text(encoding="utf-8")
    assert not re.search(r"(?<![-\w])color:\s*var\(--surface\b", src)


def test_colour_symbols_follow_effective_colour_and_respect_feed_symbols() -> None:
    app, _registry, core, _settings = _stub_app()
    core.server_module.load_events.return_value = [
        _all_day_today("Team", feed_colour="#0000FF"),
        _all_day_today("Private", feed_colour="#0000ff", feed_symbol="★"),
        _all_day_today("Other", feed_colour="#ffaa00"),
    ]

    def symbols(**extra: Any) -> dict[str, str]:
        opts = {"colour_symbols": {"#0000ff": " 💼 ", "bad": "?", "#ffaa00": 42}, **extra}
        with patch.object(server, "current_app", app):
            out = server.fetch(options=opts, settings={}, ctx={})
        return {r["summary"]: r["symbol"] for d in out["days"] for r in d["events"]}

    assert symbols(use_symbol_dot=True) == {"Team": "💼", "Private": "★", "Other": ""}
    assert symbols()["Team"] == ""
    assert symbols(use_symbol_dot=True, show_dot_color=False)["Team"] == ""
    assert symbols(use_symbol_dot=True, colour_symbols="broken")["Team"] == ""


def test_event_lists_are_not_flex_containers() -> None:
    """Safari doesn't fragment a column flexbox across CSS columns: it broke
    straight after the day header, so a day showed as a bare header with its
    events clipped past the last column."""
    import re

    src = (Path(__file__).resolve().parent.parent / "client.js").read_text(encoding="utf-8")
    for cls in ("all-day-stack", "rail"):
        rule = re.search(rf"^      \.{cls} \{{(.*?)\}}", src, re.M | re.S)
        assert rule, cls
        assert "display:" not in rule.group(1), cls
