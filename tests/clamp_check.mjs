// Plain-node self-check for clampScale + normalizeColumns (no test
// framework in this repo). Run: node tests/clamp_check.mjs
// Mirrors the cases previously covered by test_smoke.py's
// test_columns_defaults_to_auto_and_survives_round_trip and
// test_columns_clamped_to_one_to_four before the columns/scale
// handling moved from server.py to client.js.
import assert from "node:assert/strict";
import render, {
  FALLBACK_SYMBOL,
  SYMBOL_TABLE,
  allDayEndBadge,
  allDayTitle,
  eventTitle,
  inkOn,
  clampScale,
  colorBucket,
  colorToSymbol,
  nodeFor,
  normalizeColumns,
  readOptions,
  renderDay,
  styleShortLabel,
} from "../client.js";

// normalizeColumns
assert.equal(normalizeColumns(undefined), "auto", "missing defaults to auto");
assert.equal(normalizeColumns(null), "auto", "null defaults to auto");
assert.equal(normalizeColumns("auto"), "auto");
assert.equal(normalizeColumns("AUTO"), "auto", "case-insensitive");
assert.equal(normalizeColumns("2"), 2);
assert.equal(normalizeColumns(4), 4);
assert.equal(normalizeColumns("9"), 4, "above max clamps down");
assert.equal(normalizeColumns("0"), 1, "below min clamps up");
assert.equal(normalizeColumns("lots"), 1, "unparsable falls back to 1");

// clampScale
assert.equal(clampScale(undefined, 1.0, 0.7, 1.5), 1.0, "missing falls back to default");
assert.equal(clampScale(9, 1.0, 0.7, 1.5), 1.5, "above max clamps down");
assert.equal(clampScale(0.01, 0.9, 0.6, 1.3), 0.6, "below min clamps up");
assert.equal(clampScale("not-a-number", 0.5, 0.0, 1.5), 0.5, "unparsable falls back to default");

// readOptions must pull from ctx.cell.options (the real ctx shape the
// composer sends) — not top-level ctx.options, which doesn't exist and
// would silently no-op every option this file reads from it (columns,
// date_label_style, all four scale sliders). show_location/time_format/
// etc. are server.py-side options, unaffected either way.
assert.deepEqual(
  readOptions({ cell: { options: { columns: "2" } } }),
  { columns: "2" },
  "reads from ctx.cell.options"
);
assert.deepEqual(readOptions({ options: { columns: "2" } }), {}, "ignores top-level ctx.options");
assert.deepEqual(readOptions({}), {}, "missing cell falls back to {}");

// date_label_style: short (server's as-sent label) / minimal (1-2 chars) / full.
const DOW_MINIMAL = { TUE: "TU", THU: "TH" };
const DOW_FULL = { TUE: "Tuesday" };
assert.equal(styleShortLabel("TUE", "short", DOW_MINIMAL), "TUE", "short passes the server label through unchanged");
assert.equal(styleShortLabel("TUE", "minimal", DOW_MINIMAL), "TU", "minimal uses the disambiguation map");
assert.equal(styleShortLabel("ZZZ", "minimal", {}), "ZZ", "unmapped label falls back to first 2 chars");
assert.equal(styleShortLabel("TUE", "full", DOW_MINIMAL, DOW_FULL), "Tuesday", "full looks up the whole word");
assert.equal(styleShortLabel("ZZZ", "full", {}, {}), "ZZZ", "unmapped full falls back to the short label as-is");

// -- symbol dots -----------------------------------------------------------
// The whole point of the option is that two feeds never share a glyph, so
// the table has to cover every bucket colorBucket can return, with no
// repeats. A short table (18 symbols for 19 buckets) sent vivid pinks to
// the same bullet as black; a repeated glyph did the same to grey and pale
// red. Both are silent failures on the panel, so assert the invariant.
const { symbols, names } = SYMBOL_TABLE;
assert.equal(symbols.length, 19, "one symbol per bucket");
assert.equal(names.length, symbols.length, "every bucket is named");
assert.equal(new Set(symbols).size, symbols.length, "no two buckets share a symbol");

// Bucket layout: 0-2 greyscale by lightness, 3-10 low-saturation hues,
// 11-18 the same hues at high saturation.
assert.equal(colorBucket("#000000"), 0, "black is the darkest greyscale bucket");
assert.equal(colorBucket("#808080"), 1, "mid grey");
assert.equal(colorBucket("#FFFFFF"), 2, "white is the lightest greyscale bucket");
assert.equal(colorBucket("#FF0000"), 11, "vivid red is a high-saturation bucket");
assert.ok(colorBucket("#E91E63") <= 18, "vivid pink stays inside the table");
assert.notEqual(colorBucket("#E91E63"), colorBucket("#000000"), "vivid pink is not black");
assert.notEqual(colorToSymbol("#E91E63"), colorToSymbol("#000000"), "and does not share its glyph");
assert.notEqual(colorToSymbol("#808080"), colorToSymbol("#FF8080"), "grey and pale red differ");

// Known limit, worth pinning so a future change to the bucket maths shows
// up as a diff here: 8 even hue slices mean 0-45 degrees covers red through
// orange to yellow, so Google Calendar's Tomato, Tangerine and Banana all
// land on one glyph. Feeds whose colours sit close together need to be
// pulled apart by hand. Saturation still separates the pale variants.
const GCAL = {
  Tomato: "#D50000",
  Flamingo: "#E67C73",
  Tangerine: "#F4511E",
  Banana: "#F6BF26",
  Sage: "#33B679",
  Basil: "#0B8043",
  Peacock: "#039BE5",
  Blueberry: "#3F51B5",
  Lavender: "#7986CB",
  Grape: "#8E24AA",
  Graphite: "#616161",
};
const distinct = new Set(Object.values(GCAL).map(colorToSymbol));
assert.equal(distinct.size, 8, "the 11 stock Google colours resolve to 8 distinct glyphs");
assert.notEqual(colorToSymbol(GCAL.Flamingo), colorToSymbol(GCAL.Tomato), "saturation splits the reds");
assert.notEqual(colorToSymbol(GCAL.Lavender), colorToSymbol(GCAL.Blueberry), "saturation splits the blues");
assert.notEqual(colorToSymbol(GCAL.Graphite), colorToSymbol(GCAL.Basil), "greyscale is not a hue");
assert.equal(
  colorToSymbol(GCAL.Tomato),
  colorToSymbol(GCAL.Banana),
  "documented limit: red and yellow share the 0-45 degree slice"
);

// Every bucket is reachable and in range across the hue wheel.
for (let deg = 0; deg < 360; deg += 5) {
  for (const sat of [0.3, 1]) {
    const hex = hsvToHex(deg, sat, 1);
    const bucket = colorBucket(hex);
    assert.ok(
      Number.isInteger(bucket) && bucket >= 0 && bucket < symbols.length,
      `bucket for ${hex} (h=${deg} s=${sat}) is in range, got ${bucket}`
    );
    assert.ok(symbols.includes(colorToSymbol(hex)), `${hex} maps to a real symbol`);
  }
}

// calendar_core validates feed colours as #rrggbb, but a hand-edited feed
// store can carry anything. Anything else must fall back rather than
// parsing to NaN and rendering the string "undefined" into the rail.
for (const bad of ["#abc", "red", "", "#12345g", "rgb(1,2,3)", undefined, null, 42]) {
  assert.equal(colorToSymbol(bad), FALLBACK_SYMBOL, `unusable colour ${String(bad)} falls back`);
}

function hsvToHex(h, s, v) {
  const c = v * s;
  const x = c * (1 - Math.abs(((h / 60) % 2) - 1));
  const m = v - c;
  const seg = Math.floor(h / 60) % 6;
  const [r, g, b] = [
    [c, x, 0], [x, c, 0], [0, c, x], [0, x, c], [x, 0, c], [c, 0, x],
  ][seg];
  const to8 = (n) => Math.round((n + m) * 255).toString(16).padStart(2, "0");
  return `#${to8(r)}${to8(g)}${to8(b)}`;
}

// allDayEndBadge: a multi-day all-day event is rendered on every day the
// server bucketed it into; the badge marks the copies that carry on past
// the day they sit under. It must NOT hide those copies (the bug where a
// holiday showed only on its first day and left the rest blank).
const T = (_key, fallback) => fallback;
const holiday = { summary: "Holiday", end_date: "2026-08-20" };
assert.equal(allDayEndBadge(holiday, "2026-08-18"), "AUG 20", "first day badges the end");
assert.equal(allDayEndBadge(holiday, "2026-08-19"), "AUG 20", "middle day still badges the end");
assert.equal(allDayEndBadge(holiday, "2026-08-20"), "", "last day of the span has nothing left to point at");
assert.equal(allDayEndBadge(holiday, "2026-08-21"), "", "past the end (shouldn't happen) stays quiet");
assert.equal(
  allDayEndBadge({ summary: "Holiday", end_date: "2026-09-02" }, "2026-08-31"),
  "SEP 2",
  "crosses a month boundary"
);
assert.equal(allDayEndBadge({ summary: "Bin day" }, "2026-08-18"), "", "single-day event: no end_date, no badge");
assert.equal(allDayEndBadge({ end_date: "" }, "2026-08-18"), "", "blank end_date");
assert.equal(allDayEndBadge({ end_date: "junk" }, "2026-08-18"), "", "unparsable end_date");
assert.equal(allDayEndBadge({ end_date: "2026-08-20" }, ""), "", "missing day date");
assert.equal(allDayEndBadge(holiday, "2026-08-18", "fr"), "AOÛ 20", "badge month follows the panel locale");
assert.equal(allDayEndBadge(holiday, "2026-08-18", "de"), "AUG 20", "German short month");

// renderDay must paint an all-day bar on EVERY day the server bucketed
// the event into — never the "(no events)" placeholder. The placeholder
// showing up on a day that carries an all-day copy is the exact symptom
// the span-dedupe caused.
const middleDay = {
  date_iso: "2026-08-19", day_of_month: 19, day_of_week_short: "WED", month_short: "AUG",
  is_today: false,
  events: [{ summary: "Public Holiday", all_day: true, colour: "#36c", end_date: "2026-08-20" }],
};
const middleHtml = renderDay(middleDay, "24h", true, false, "short", T, "en");
assert.match(middleHtml, /all-day-title">Public Holiday</, "middle day of a span still paints the bar");
assert.match(middleHtml, /all-day-span">&rarr; AUG 20</, "and badges where it ends");
assert.doesNotMatch(middleHtml, /day-empty/, "a day carrying an all-day event is never '(no events)'");

const lastDayHtml = renderDay({ ...middleDay, date_iso: "2026-08-20" }, "24h", true, false, "short", T, "en");
assert.match(lastDayHtml, /all-day-title">Public Holiday</, "last day of a span paints the bar too");
assert.doesNotMatch(lastDayHtml, /all-day-span/, "no badge once the span ends here");

const emptyHtml = renderDay({ ...middleDay, events: [] }, "24h", true, false, "short", T, "en");
assert.match(emptyHtml, /day-empty/, "a genuinely empty day still says so");

console.log("clamp_check.mjs: all assertions passed");

// v0.7.0 locale-aware day labels + chip time (issue tesserae#279).
const { dayLabel, parseDateIso, formatChipLabel } = await import("../client.js");
const mon = { date_iso: "2026-09-07", day_of_week_short: "MON", month_short: "SEP", day_of_month: 7 };
assert.equal(parseDateIso("2026-09-07").getDate(), 7, "date_iso parses as local midnight");
assert.equal(parseDateIso("nope"), null);
assert.equal(dayLabel(mon, "weekday", "short", "en"), "MON", "English short keeps server label");
assert.equal(dayLabel(mon, "weekday", "minimal", "en"), "M", "English minimal uses the table");
assert.equal(dayLabel(mon, "month", "full", "en"), "September");
assert.equal(dayLabel(mon, "weekday", "short", "sk"), "PON", "Slovak short from Intl");
assert.equal(dayLabel(mon, "weekday", "full", "sk"), "Pondelok", "Slovak full, capitalised");
assert.equal(dayLabel(mon, "month", "short", "fr"), "SEP");
assert.equal(dayLabel(mon, "weekday", "full", "fr"), "Lundi");
assert.equal(dayLabel({ day_of_week_short: "TUE" }, "weekday", "short", "sk"), "TUE", "no date_iso falls back to server label");
assert.equal(formatChipLabel("2026-09-07T15:00:00", "24h", "sk"), "15:00");
assert.match(formatChipLabel("2026-09-07T15:30:00", "12h", "en"), /^3:30pm$/);
const skChip = formatChipLabel("2026-09-07T15:00:00", "12h", "sk");
assert.match(skChip, /^3\S{0,4}$/, `Slovak 12h chip stays compact: ${skChip}`);
console.log("locale checks ok");

// v0.9.0 week number (issue #12) + location style (issue #11).
const { isoWeek, normalizeWeekNumber, weekLabel } = await import("../client.js");
assert.equal(isoWeek(parseDateIso("2026-09-14")), 38, "a Monday in September 2026");
assert.equal(isoWeek(parseDateIso("2026-09-20")), 38, "the Sunday of the same week");
assert.equal(isoWeek(parseDateIso("2026-09-21")), 39, "next Monday rolls over");
assert.equal(isoWeek(parseDateIso("2026-01-01")), 1, "2026 starts on a Thursday, so week 1");
assert.equal(isoWeek(parseDateIso("2027-01-01")), 53, "1 Jan 2027 (Friday) is still week 53 of 2026");
assert.equal(isoWeek(parseDateIso("2024-12-30")), 1, "30 Dec 2024 (Monday) is week 1 of 2025");
assert.equal(isoWeek(parseDateIso("2021-01-03")), 53, "3 Jan 2021 (Sunday) is week 53 of 2020");

assert.equal(normalizeWeekNumber(undefined), "off", "missing is off");
assert.equal(normalizeWeekNumber("WEEK_START"), "week_start", "case-insensitive");
assert.equal(normalizeWeekNumber("every_day"), "every_day");
assert.equal(normalizeWeekNumber("yes"), "off", "unknown is off");

const mon14 = { date_iso: "2026-09-14" };
const sun = { date_iso: "2026-09-20" };
const nextMon = { date_iso: "2026-09-21" };
assert.equal(weekLabel(mon14, "off", null, T), "", "off draws nothing");
assert.equal(weekLabel(mon14, "week_start", null, T), "W38", "first day always badges");
assert.equal(weekLabel(sun, "week_start", 38, T), "", "same week as the previous day: quiet");
assert.equal(weekLabel(nextMon, "week_start", 38, T), "W39", "week changes: badge");
assert.equal(weekLabel(sun, "every_day", 38, T), "W38", "every_day repeats it");
assert.equal(weekLabel({ day_of_week_short: "MON" }, "every_day", null, T), "", "no date_iso, no badge");
const sv = (key, fallback) => (key === "week_n" ? "V{n}" : fallback);
assert.equal(weekLabel(mon14, "every_day", null, sv), "V38", "prefix follows the panel language");
const de = (key, fallback) => (key === "week_n" ? "KW {n}" : fallback);
assert.equal(weekLabel(mon14, "every_day", null, de), "KW 38");

const weekDay = { ...middleDay, date_iso: "2026-09-14", day_of_month: 14, day_of_week_short: "MON", month_short: "SEP", events: [] };
assert.match(renderDay(weekDay, "24h", true, false, "short", T, "en", "W38"), /day-week">W38<\/span>\s*<span class="day-month">SEP</, "badge sits before the month");
assert.doesNotMatch(renderDay(weekDay, "24h", true, false, "short", T, "en"), /day-week/, "no badge by default");

const timedDay = {
  ...weekDay,
  events: [{ summary: "Lunch", all_day: false, colour: "#36c", start_local: "2026-09-14T12:00:00", end_local: "2026-09-14T13:00:00", location: "Cafe Rosa, 12 High St" }],
};
const timedHtml = renderDay(timedDay, "24h", true, false, "short", T, "en");
assert.match(timedHtml, /rail-until">until 13:00<\/span><span class="rail-sep">·<\/span><span class="rail-loc">Cafe Rosa, 12 High St</, "until / separator / location are separate spans");
const noLocHtml = renderDay({ ...timedDay, events: [{ ...timedDay.events[0], location: "" }] }, "24h", true, false, "short", T, "en");
assert.match(noLocHtml, /rail-until">until 13:00<\/span><\/div>/, "no location: no separator");
console.log("week number + location style checks ok");

// v0.10.0 keep_past_today: a row the server flagged ``past`` carries the
// is-past class and swaps the feed colour on the chip for muted ink;
// an unflagged row is untouched.
const pastHtml = renderDay({ ...timedDay, events: [{ ...timedDay.events[0], past: true }] }, "24h", true, false, "short", T, "en");
assert.match(pastHtml, /class="rail-row is-past"/, "ended event row is marked past");
assert.match(pastHtml, /time-chip" style="background:var\(--text-muted/, "past chip drops the feed colour");
assert.doesNotMatch(timedHtml, /is-past/, "an unflagged row is not marked");
assert.match(timedHtml, /time-chip" style="background:#36c"/, "an unflagged row keeps its feed colour");
console.log("keep_past_today checks ok");

// v0.11.0: a feed's own symbol (Calendar Feeds) is the rail node whether or
// not symbol dots are on; without one the old behaviour stands.
const t = (_k, fallback) => fallback;
assert.equal(nodeFor({ symbol: "💼", colour: "#ff0000" }, true), "💼", "feed symbol beats the colour bucket");
assert.equal(nodeFor({ symbol: "💼", colour: "#ff0000" }, false), "💼", "feed symbol shows with symbol dots off");
assert.equal(nodeFor({ symbol: " ", colour: "#ff0000" }, true), colorToSymbol("#ff0000"), "blank symbol falls back to the bucket");
assert.equal(nodeFor({ colour: "#ff0000" }, false), FALLBACK_SYMBOL, "no symbol, dots off: bullet");
assert.equal(nodeFor({ symbol: "💼", colour: null }, false), "💼", "feed symbol survives show_dot_color off");
assert.equal(allDayTitle({ symbol: "🎒", summary: "Assembly" }, t), "🎒 Assembly", "all-day bar prefixes the symbol");
assert.equal(allDayTitle({ summary: "Assembly" }, t), "Assembly", "all-day bar without a symbol is untouched");
assert.equal(allDayTitle({ symbol: "🎒" }, t), "🎒 (untitled)", "symbol still leads the untitled placeholder");

// v0.13.0: feed name prefix
assert.equal(eventTitle({ summary: "Standup", feed_name: "Work" }, t), "Standup", "prefix is off unless asked for");
assert.equal(eventTitle({ summary: "Standup", feed_name: "Work" }, t, true), "Work: Standup", "prefix leads the title when on");
assert.equal(eventTitle({ summary: "Standup", feed_name: "  " }, t, true), "Standup", "a blank feed name adds nothing");
assert.equal(eventTitle({ summary: "Standup" }, t, true), "Standup", "a row without a feed name is untouched");
assert.equal(eventTitle({ feed_name: "Work" }, t, true), "Work: (untitled)", "prefix leads the untitled placeholder too");
assert.equal(allDayTitle({ symbol: "🎒", summary: "Assembly", feed_name: "School" }, t, true), "🎒 School: Assembly", "all-day bar keeps the symbol ahead of the prefix");
const symbolDay = { date_iso: "2026-09-16", day_of_month: 16, month_short: "Sep", events: [
  { summary: "Standup", all_day: false, start_local: "2026-09-16T09:00:00", symbol: "💼", colour: "#ff0000" },
] };
assert.ok(renderDay(symbolDay, "24h", true, false, "short", t, "en").includes('<span class="rail-node">💼</span>'), "renderDay draws the feed symbol as the node");
console.log("symbol checks ok");

// -- day header label scale (issue #14) ------------------------------------
// header_scale multiplies the whole header, so it can never change how the
// weekday/month labels sit against the date number. header_label_scale is the
// knob that does, and the invariant is that it reaches the three label rules
// and NOT the number. Asserted against the emitted stylesheet because the
// ratio is the whole point of the option.
// An empty agenda short-circuits to the no-events notice, which carries no
// style attribute, so the fixture needs at least one day.
const SCALE_DAYS = [{ date_iso: "2026-08-19", day_of_month: 19, weekday: "WED", month: "AUG", events: [] }];
const newShadow = () => ({ innerHTML: "", querySelector: () => null, querySelectorAll: () => [] });
const fakeShadow = newShadow();
render(fakeShadow, {
  cell: { options: { columns: "1", header_scale: 1.5, header_label_scale: 2 } },
  data: { days: SCALE_DAYS },
});
const css = fakeShadow.innerHTML;

assert.match(css, /--header-scale:1\.5;/, "header_scale reaches the custom prop");
assert.match(css, /--header-label-scale:2;/, "header_label_scale reaches the custom prop");

for (const [cls, size] of [["day-dow", "0.95em"], ["day-month", "0.78em"], ["day-week", "0.78em"]]) {
  assert.match(
    css,
    new RegExp(`\\.${cls} \\{\\s*font-size: calc\\(${size.replace(".", "\\.")} \\* var\\(--header-scale, 1\\) \\* var\\(--header-label-scale, 1\\)\\)`),
    `${cls} carries both multipliers`
  );
}
assert.match(
  css,
  /\.day-num \{\s*font-size: calc\(2\.3em \* var\(--header-scale, 1\)\);/,
  "the date number is left out of the label scale"
);
assert.match(
  css,
  /\.day-header--continuation \.day-dow \{\s*font-size: 0\.75em;/,
  "the continuation breadcrumb keeps its own fixed sizes"
);

// Defaults must leave every existing panel pixel-identical.
const defaultShadow = newShadow();
render(defaultShadow, { cell: { options: { columns: "1" } }, data: { days: SCALE_DAYS } });
assert.match(defaultShadow.innerHTML, /--header-label-scale:1;/, "defaults to 1x");

console.log("day header label scale checks ok");

// inkOn: text on a feed colour is black or white, whichever reads better.
assert.equal(inkOn("#fffb00"), "#000000", "yellow takes black");
assert.equal(inkOn("#FFECD5"), "#000000", "pale tints take black, case-insensitive");
assert.equal(inkOn("#ffffff"), "#000000");
assert.equal(inkOn("#000000"), "#FFFFFF");
assert.equal(inkOn("#b51a00"), "#FFFFFF", "dark red takes white");
assert.equal(inkOn("#1a237e"), "#FFFFFF", "navy takes white");
for (const bad of [undefined, null, "", "yellow", "#ff0", "#fffb00;x"]) {
  assert.equal(inkOn(bad), null, `${bad} keeps the theme's --on-accent`);
}

const inkDay = (extra) => ({
  date_iso: "2026-08-19",
  events: [
    { summary: "Holiday", all_day: true, colour: "#fffb00" },
    { summary: "Standup", all_day: false, start_local: "2026-08-19T09:00:00", colour: "#fffb00", ...extra },
  ],
});
const inkHtml = (showColour, extra) => renderDay(inkDay(extra), "24h", showColour, false, "short", T, "en");
assert.match(inkHtml(true), /class="all-day" style="background:#fffb00;color:#000000"/, "all-day bar");
assert.match(inkHtml(true), /class="time-chip" style="background:#fffb00;color:#000000"/, "time chip");
assert.doesNotMatch(inkHtml(false), /;color:#/, "feed colour off keeps the theme pairing");
assert.match(inkHtml(true, { past: true }), /class="time-chip" style="background:var\(--text-muted[^"]*\)"/, "a past chip stays muted");

console.log("text on feed colour checks ok");
