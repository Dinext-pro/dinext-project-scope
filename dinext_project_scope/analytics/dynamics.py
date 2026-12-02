from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from datetime import date, timedelta
from itertools import pairwise
from json import JSONDecodeError, loads
from math import ceil
from operator import itemgetter
from typing import cast

import frappe
from frappe.utils import cint, getdate

from dinext_project_scope.analytics import data
from dinext_project_scope.analytics.contracts import (
	CategoryDynamics,
	DynamicsSeries,
	ProgressPoint,
	ProjectResultDynamicsResponse,
	ReportFilterValue,
	WeeklyComparisonPoint,
	WeeklyProgressPoint,
)

TREND_HORIZON = 90
ProgressTimeline = list[tuple[date, float | None]]


@frappe.whitelist(methods=["GET"])
def project_result_dynamics(
	project: str,
	filters: dict[str, ReportFilterValue] | str | None = None,
	reporting_date: str | None = None,
	baseline_date: str | None = None,
	transposed: int | str | bool = 0,
) -> ProjectResultDynamicsResponse:
	"""Return deliverable progress series and assignment counts for the selected slice."""
	projects = data.project_ids(project, required=True)
	today = getdate()
	reporting, baseline = data.result_progress_dates(reporting_date, baseline_date, today)
	cutoff = min(reporting, today)
	filters = data.normalize_result_filters(filters)
	deliverables = data.get_deliverables(projects)
	top_level_only = bool(cint(transposed))
	if top_level_only:
		deliverables = data.root_deliverables(deliverables, data.load_structure(deliverables))
	scope_links = data.load_result_scopes(project, deliverables)[1] if filters.get("scope_items") else {}
	matching = data.matching_results(deliverables, filters, today, scope_links=scope_links)
	codes = data.result_tree_responsibilities() if matching else []
	responsibles = data.result_tree_responsibles(data.load_assignments(matching), codes) if codes else {}
	selected = filters.get("responsible") or ""

	selection = {
		name: row
		for name, row in matching.items()
		if not selected or data.matches_result_responsible(responsibles.get(name, {}), selected)
	}
	roots = selection
	if not top_level_only:
		eligible = {name for name, row in deliverables.items() if row.get("status") != "Cancelled"}
		structure = data.load_structure(eligible)
		children = {
			name: [
				slot.element
				for slot in slots
				if slot.element_type == data.DELIVERABLE and slot.element in eligible
			]
			for name, slots in structure.items()
		}
		roots = {name: matching[name] for name in slice_roots(eligible & selection.keys(), children)}
	journal = defaultdict(list)
	for event in data.deliverable_log_events(roots, cutoff):
		journal[event.deliverable].append(event)

	expected_ends = expected_end_dates(roots, journal, cutoff, today)
	category, time_range = series_for(
		roots.values(), journal, expected_ends, reporting, baseline, cutoff, today
	)
	series = category["series"]
	return {
		"cutoff": str(cutoff),
		"reporting_date": str(reporting),
		"baseline_date": str(baseline) if baseline else None,
		"range": [str(day) for day in time_range],
		"category": category,
		"responsible": data.result_responsible_chart(
			selection if top_level_only else matching, responsibles, selected
		),
		"weekly": weekly_progress(series["actual"], cutoff),
		"weekly_comparison": weekly_comparison(series, cutoff, reporting),
	}


def slice_roots(selected, children):
	# Walk through all readable eligible ancestors, including ones outside the slice.
	pending = [child for name in selected for child in children.get(name, ())]
	nested = set()
	while pending:
		name = pending.pop()
		if name not in nested:
			nested.add(name)
			pending.extend(children.get(name, ()))
	return sorted(selected - nested)


def expected_end_dates(rows, journal, cutoff, today):
	if cutoff == today:
		return {
			name: end
			for name, row in rows.items()
			if not cint(row.get("forecast_incomplete"))
			and row.get("expected_end_date")
			and (end := getdate(row.expected_end_date)) > cutoff
		}

	latest = {name: events[-1] for name, events in journal.items()}
	candidates = {
		name: (event.name, end)
		for name, event in latest.items()
		if event.expected_end_date and (end := getdate(event.expected_end_date)) > cutoff
	}
	if not candidates:
		return {}
	# Read calculation snapshots only for the latest eligible journal rows with a future end.
	incomplete = {
		row.name
		for row in frappe.get_all(
			"Project Deliverable Log",
			filters={"name": ["in", [name for name, _end in candidates.values()]]},
			fields=["name", "work_snapshot"],
		)
		if snapshot_forecast_is_incomplete(row.work_snapshot)
	}
	return {name: end for name, (event, end) in candidates.items() if event not in incomplete}


def snapshot_forecast_is_incomplete(snapshot):
	try:
		calculation = loads(snapshot).get("calculation", {}) if snapshot else {}
		return bool(cint(calculation.get("forecast_incomplete")))
	except (JSONDecodeError, AttributeError, TypeError):
		# Older journal records can contain a date without a calculation snapshot.
		return False


def chart_range(roots, series, reporting, baseline, cutoff):
	dates = {reporting, cutoff}
	if baseline:
		dates.add(baseline)
	for row in roots:
		start, end, reason = data.plan_dates(row)
		if not reason and not cint(row.get("plan_incomplete")):
			dates.update((start, end))
			if start == end and start > date.min:
				dates.add(start - timedelta(days=1))
	for points in series.values():
		dates.update(date.fromisoformat(day) for day, _value in points)
	first, last = min(dates), max(dates)
	return (first, last) if first != last else (first, last + timedelta(days=1))


def series_for(roots, journal, expected_ends, reporting, baseline, cutoff, today) -> tuple[CategoryDynamics, tuple[date, date]]:
	series: DynamicsSeries = {"planned": [], "actual": [], "forecast": [], "trend": []}
	result: CategoryDynamics = {"count": len(roots), "forecast_missing": 0, "series": series}
	if roots:
		actual, facts = actual_progress(roots, journal, cutoff, today)
		series["actual"] = actual
		if actual[-1][1] is not None:
			series["forecast"], result["forecast_missing"] = forecast_series(
				facts, expected_ends, reporting, cutoff
			)
			series["trend"] = trend_series(actual, cutoff)
		if actual[-1][0] != str(cutoff):
			actual.append([str(cutoff), actual[-1][1]])
	time_range = chart_range(roots, series, reporting, baseline, cutoff)
	series["planned"] = plan_series(roots, reporting, cutoff, time_range) if roots else []
	return result, time_range


def plan_series(roots, reporting, cutoff, time_range):
	boundaries = {*time_range, reporting, cutoff}
	for row in roots:
		start, end, reason = data.plan_dates(row)
		if reason or cint(row.get("plan_incomplete")):
			return []
		boundaries.update((start, end))
		if start == end and start > date.min:
			boundaries.add(start - timedelta(days=1))
	return [[str(day), data.average_planned_progress(roots, day)] for day in sorted(boundaries)]


def actual_progress(roots, journal, cutoff, today):
	updates = defaultdict(dict)
	for row in roots:
		for event in journal.get(row.name, ()):
			if event.progress is not None:
				updates[getdate(event.log_date)][row.name] = data.numeric_progress(event.progress)
		if cutoff == today:
			progress = row.get("progress")
			updates[today][row.name] = data.numeric_progress(progress) if progress is not None else None

	facts = {}
	points = []
	for day, values in sorted(updates.items()):
		facts.update(values)
		average = None
		if len(facts) == len(roots) and None not in facts.values():
			average = sum(facts.values()) / len(roots)
		points.append([str(day), average])
	return points or [[str(cutoff), None]], facts


def weekly_progress(actual: list[ProgressPoint], cutoff: date) -> list[WeeklyProgressPoint]:
	"""Compare the daily step series at consecutive week ends, through the cutoff."""
	if not actual:
		return []
	start = week_start(getdate(actual[0][0]))
	observations = iter((getdate(day), progress) for day, progress in actual)
	observation = next(observations, None)
	previous = current = None
	weeks: list[WeeklyProgressPoint] = []
	while start <= cutoff:
		end = min(start + timedelta(days=6), cutoff)
		while observation is not None and observation[0] <= end:
			current = observation[1]
			observation = next(observations, None)
		delta = progress_change(previous, current)
		weeks.append({"start_date": str(start), "end_date": str(end), "delta": delta})
		previous = current
		start = end + timedelta(days=1)
	return weeks


def weekly_comparison(
	series: DynamicsSeries, cutoff: date, reporting: date
) -> list[WeeklyComparisonPoint]:
	"""Sample the same trajectories as Result dynamics at calendar week boundaries."""
	if not any(series.values()):
		return []
	points = {
		key: [(date.fromisoformat(cast(str, day)), cast(float | None, value)) for day, value in values]
		for key, values in series.items()
	}
	actual, planned, forecast, trend = (points[key] for key in ("actual", "planned", "forecast", "trend"))
	forecast_span = changing_span(forecast) or ((cutoff, cutoff) if forecast else None)
	spans = (
		(actual[0][0], cutoff) if actual else None,
		changing_span(planned),
		forecast_span,
		(trend[0][0], trend[-1][0]) if trend else None,
	)
	starts = {week_start(reporting)}
	for span in spans:
		if span:
			first, last = span
			monday = week_start(first)
			starts.update(monday + timedelta(days=offset) for offset in range(0, (last - monday).days + 1, 7))

	weeks: list[WeeklyComparisonPoint] = []
	for start in sorted(starts):
		end = start + timedelta(days=min(6, (date.max - start).days))
		previous = start - timedelta(days=1) if start > date.min else start
		forecast_from = None
		forecast_delta = None
		if forecast_span and end >= cutoff and start <= forecast_span[1]:
			forecast_from = max(previous, cutoff)
			forecast_delta = progress_change(
				sample_progress(forecast, forecast_from), sample_progress(forecast, end)
			)
		weeks.append(
			{
				"start_date": str(start),
				"end_date": str(end),
				"planned": weekly_line_change(planned, previous, end),
				"forecast": forecast_delta,
				"forecast_from": str(forecast_from) if forecast_from else None,
				"trend": weekly_line_change(trend, previous, end) if trend and start <= trend[-1][0] else None,
			}
		)
	return weeks


def week_start(day: date) -> date:
	return day - timedelta(days=day.weekday())


def changing_span(points: ProgressTimeline) -> tuple[date, date] | None:
	"""Exclude flat tails added to the cumulative chart for its date markers."""
	changes = [(start, end) for (start, before), (end, after) in pairwise(points) if before != after]
	return (changes[0][0], changes[-1][1]) if changes else None


def sample_progress(points: ProgressTimeline, day: date) -> float | None:
	index = bisect_right(points, day, key=itemgetter(0))
	if not index:
		return None
	before_day, before = points[index - 1]
	if index == len(points) or day == before_day or before is None:
		return before
	after_day, after = points[index]
	if after is None:
		return None
	return before + (after - before) * (day - before_day).days / (after_day - before_day).days


def weekly_line_change(points: ProgressTimeline, previous: date, end: date) -> float | None:
	if not points:
		return None
	return progress_change(
		sample_progress(points, max(previous, points[0][0])), sample_progress(points, end)
	)


def progress_change(before: float | None, after: float | None) -> float | None:
	return after - before if before is not None and after is not None else None


def forecast_series(facts, expected_ends, reporting, cutoff):
	unfinished = {name for name, progress in facts.items() if progress < 100}
	durations = {name: (expected_ends[name] - cutoff).days for name in unfinished & expected_ends.keys()}
	missing = len(unfinished) - len(durations)
	if unfinished and not durations:
		return [], missing

	days = {0, (reporting - cutoff).days, *durations.values()}
	points = []
	for elapsed in sorted(days):
		values = [
			progress + (100 - progress) * min(1, elapsed / durations[name]) if name in durations else progress
			for name, progress in facts.items()
		]
		points.append([str(cutoff + timedelta(days=elapsed)), sum(values) / len(values)])
	return points, missing


def trend_series(observed, cutoff):
	recorded = [(day, value) for day, value in observed if value is not None]
	if len(recorded) < 2:
		return []
	first_day, first = recorded[0]
	last = recorded[-1][1]
	rate = (last - first) / (cutoff - date.fromisoformat(first_day)).days
	horizon = TREND_HORIZON
	if rate:
		room = 100 - last if rate > 0 else last
		horizon = min(horizon, ceil(room / abs(rate)))
	points = [[first_day, first], [str(cutoff), last]]
	if horizon:
		points.append([str(cutoff + timedelta(days=horizon)), data.numeric_progress(last + rate * horizon)])
	return points
