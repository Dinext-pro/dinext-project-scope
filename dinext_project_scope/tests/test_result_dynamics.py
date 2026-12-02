import json
from datetime import date, datetime, timedelta
from unittest import TestCase
from unittest.mock import patch

import frappe
from frappe.utils import getdate

from dinext_project_scope.analytics import data
from dinext_project_scope.analytics.dynamics import project_result_dynamics

TODAY = date(2026, 11, 24)


def deliverable(name, category="Rollout", **values):
	return frappe._dict(
		{
			"name": name,
			"status": "In Progress",
			"category": category,
			"deliverable_type": "Service",
			"progress": 40,
			"planned_start_date": "2026-11-10",
			"planned_end_date": "2026-11-30",
			"expected_end_date": "2026-12-10",
			**values,
		}
	)


def nested(*names):
	return [frappe._dict(element_type=data.DELIVERABLE, element=name) for name in names]


def assignment(person, doctype="User", code=data.ACCOUNTABLE_CODE):
	return frappe._dict(responsible=person, responsible_type=doctype, responsibility=code)


def event(name, on, progress, expected=None, *, forecast_incomplete=0):
	return frappe._dict(
		name=f"{name}:{on}",
		deliverable=name,
		log_date=datetime.fromisoformat(on),
		progress=progress,
		expected_end_date=expected,
		work_snapshot=json.dumps({"calculation": {"forecast_incomplete": forecast_incomplete}}),
	)


class TestResultDynamics(TestCase):
	def setUp(self):
		self.rows = {}
		self.structure = {}
		self.assignments = {}
		self.journal = []
		self.codes = [data.ACCOUNTABLE_CODE, "Reviewer"]

	def add(self, *rows):
		self.rows.update((row.name, row) for row in rows)

	def read(self, **args):
		with (
			patch("dinext_project_scope.access.check_project") as check_project,
			patch.object(data, "get_deliverables", return_value=self.rows),
			patch.object(data, "load_structure", return_value=self.structure),
			patch.object(data, "load_assignments", return_value=self.assignments),
			patch.object(data, "result_tree_responsibilities", return_value=self.codes),
			patch.object(
				data, "participant_profiles", return_value={("Contact", "member"): {"full_name": "External member"}}
			),
			patch(
				"dinext_project_scope.analytics.dynamics.getdate",
				side_effect=lambda value=None: TODAY if value is None else getdate(value),
			),
			patch.object(frappe, "get_all", side_effect=self.read_journal) as journal,
		):
			payload = project_result_dynamics("project", **args)
		check_project.assert_called_once_with("project")
		self.journal_query = next(iter(journal.call_args_list), None)
		return payload

	def read_journal(self, doctype, *, filters, **kwargs):
		self.assertEqual(doctype, "Project Deliverable Log")
		if "name" in filters:
			return [row for row in self.journal if row.name in filters["name"][1]]
		return [
			row
			for row in self.journal
			if row.deliverable in filters["deliverable"][1] and row.log_date.date() < filters["log_date"][1]
		]

	def test_roots_follow_nested_paths_and_count_shared_children_once(self):
		self.add(
			deliverable("parent", progress=70),
			deliverable("intermediate", "Integration", progress=55),
			deliverable("child", progress=95),
			deliverable("other-parent", "Testing", progress=30),
			deliverable("another-root", progress=10),
			deliverable("cancelled", status="Cancelled", progress=90),
		)
		self.structure = {
			"parent": nested("intermediate"),
			"intermediate": nested("child"),
			"other-parent": nested("child"),
		}

		all_results = self.read()["category"]
		self.assertEqual(all_results["count"], 3)
		self.assertAlmostEqual(all_results["series"]["actual"][-1][1], (70 + 30 + 10) / 3)
		rollout = self.read(filters={"category": "Rollout"})["category"]
		self.assertEqual(rollout["count"], 2)
		self.assertEqual(rollout["series"]["actual"][-1], [str(TODAY), 40])
		filtered = self.read(filters={"category": "Rollout"})
		self.assertEqual(filtered["category"]["count"], 2)
		self.assertEqual(
			filtered["responsible"]["items"], [{"value": data.ONLY_EMPTY, "label": "", "count": 4}]
		)

	def test_treemap_counts_unique_results_and_filters_progress_by_configured_assignment(self):
		self.add(
			deliverable("parent"),
			deliverable("child", progress=75),
			deliverable("unassigned", ""),
			deliverable("cancelled", status="Cancelled"),
		)
		self.structure = {"parent": nested("child")}
		self.assignments = {
			"parent": [assignment("excluded", code="Discontinued")],
			"cancelled": [assignment("member")],
			"child": [
				assignment("member"),
				assignment("member", code="Reviewer"),
				assignment("member", doctype="Contact"),
			],
		}

		payload = self.read(filters={"responsible": "User:member"})
		self.assertEqual(payload["category"]["series"]["actual"][-1], [str(TODAY), 75])
		self.assertEqual(payload["category"]["count"], 1)
		self.assertEqual(payload["responsible"]["selected"], "User:member")
		items = {item["value"]: item["count"] for item in payload["responsible"]["items"]}
		self.assertEqual(items, {"User:member": 2, "Contact:member": 1, data.ONLY_EMPTY: 2})
		self.assertEqual(payload["responsible"]["items"], self.read()["responsible"]["items"])
		self.assertEqual(self.read(filters={"responsible": data.ONLY_EMPTY})["category"]["count"], 2)
		self.assertEqual(self.read(filters={"category": data.ONLY_EMPTY})["category"]["count"], 1)
		incompatible = self.read(filters={"responsible": "User:member", "category": data.ONLY_EMPTY})
		self.assertEqual(incompatible["category"]["count"], 0)
		self.assertEqual(incompatible["responsible"]["selected"], "User:member")
		self.assertEqual(
			incompatible["responsible"]["items"], [{"value": data.ONLY_EMPTY, "label": "", "count": 1}]
		)
		self.codes = []
		self.assertEqual(
			self.read()["responsible"]["items"], [{"value": data.ONLY_EMPTY, "label": "", "count": 4}]
		)

	def test_transposed_dynamics_use_only_matching_top_level_results(self):
		self.add(
			deliverable("parent", "Testing", progress=30),
			deliverable("nested", progress=95),
			deliverable("root", progress=60),
			deliverable("cancelled", status="Cancelled", progress=20),
		)
		self.structure = {"parent": nested("nested")}
		self.assignments = {
			"nested": [assignment("member")],
			"root": [assignment("member")],
		}
		payload = self.read(filters={"category": "Rollout", "responsible": "User:member"}, transposed=1)
		self.assertEqual(payload["category"]["count"], 1)
		self.assertEqual(payload["category"]["series"]["actual"][-1], [str(TODAY), 60])
		self.assertEqual(payload["responsible"]["items"], [{"value": "User:member", "label": "member", "count": 1}])
		self.assertEqual(self.journal_query.kwargs["filters"]["deliverable"], ["in", ["root"]])

		with patch.object(data, "load_result_scopes", return_value=({}, {"nested": {"training"}})):
			nested_only = self.read(filters={"scope_items": ["training"]}, transposed=1)
		self.assertEqual(nested_only["category"]["count"], 0)
		self.assertEqual(nested_only["responsible"]["items"], [])
		self.assertEqual(nested_only["weekly"], [])
		self.assertIsNone(self.journal_query)

		cancelled = self.read(filters={"status": "Cancelled"}, transposed=1)
		self.assertEqual(cancelled["category"]["count"], 1)
		self.assertEqual(cancelled["category"]["series"]["actual"][-1], [str(TODAY), 20])

	def test_responsible_filter_retains_tree_context_but_counts_shared_result_once(self):
		self.add(deliverable("parent"), deliverable("peer"), deliverable("shared", "Integration"))
		structure = {"parent": nested("shared"), "peer": nested("shared")}
		with patch.object(data, "participant_profiles", return_value={}):
			responsibles = data.result_tree_responsibles(
				{"shared": [assignment("member"), assignment("member", code="Reviewer")]}, self.codes
			)
		rows, counts = data.results_view(
			self.rows, structure, {}, responsibles, {"responsible": "User:member"}, today=TODAY
		)

		self.assertEqual({row["document"] for row in rows}, {"parent", "peer"})
		self.assertTrue(all(row["context_only"] for row in rows))
		self.assertTrue(all(row["children"][0]["document"] == "shared" for row in rows))
		self.assertEqual(counts["category"], [{"name": "Integration", "count": 1}])

	def test_historical_fact_plan_forecast_and_trend_use_reporting_date(self):
		self.add(deliverable("a", progress=82), deliverable("b", progress=99, planned_end_date="2026-11-20"))
		self.journal = [
			event("a", "2026-11-12T10:00", 20, "2026-11-20"),
			event("b", "2026-11-12T10:00", 40),
			event("a", "2026-11-14T09:00", 35, "2026-11-20"),
			event("a", "2026-11-14T10:00", 40, "2026-11-20"),
			event("b", "2026-11-14T10:00", 60),
			event("a", "2026-11-16T10:00", 70, "2026-12-10"),
		]

		payload = self.read(reporting_date="2026-11-15", baseline_date="2026-10-15")
		self.assertEqual(payload["cutoff"], "2026-11-15")
		self.assertEqual(payload["reporting_date"], "2026-11-15")
		self.assertEqual(payload["baseline_date"], "2026-10-15")
		self.assertEqual(payload["range"][0], payload["baseline_date"])
		group = payload["category"]
		self.assertEqual(group["forecast_missing"], 1)
		series = group["series"]
		self.assertEqual(series["actual"], [["2026-11-12", 30], ["2026-11-14", 50], ["2026-11-15", 50]])
		self.assertEqual(dict(series["planned"])["2026-11-15"], 37.5)
		self.assertEqual(series["forecast"], [["2026-11-15", 50], ["2026-11-20", 80]])
		self.assertEqual(series["trend"], [["2026-11-12", 30], ["2026-11-15", 50], ["2026-11-23", 100]])
		self.assertLessEqual(payload["range"][0], "2026-11-12")
		self.assertGreaterEqual(payload["range"][1], "2026-11-30")

	def test_historical_forecast_excludes_expected_dates_from_incomplete_snapshots(self):
		self.add(deliverable("a", progress=40))
		self.journal = [
			event("a", "2026-11-12T10:00", 30, "2026-11-20", forecast_incomplete=1),
			event("a", "2026-11-17T10:00", 35, "2026-11-26"),
		]
		early = self.read(reporting_date="2026-11-15")["category"]
		self.assertEqual(early["forecast_missing"], 1)
		self.assertEqual(early["series"]["forecast"], [])
		later = self.read(reporting_date="2026-11-18")["category"]
		self.assertEqual(later["forecast_missing"], 0)
		self.assertEqual(later["series"]["forecast"][-1], ["2026-11-26", 100])

	def test_weekly_progress_compares_calendar_week_ends_and_preserves_signed_change(self):
		self.add(deliverable("a", progress=45))
		self.journal = [
			event("a", "2026-10-31T17:00", 20),
			event("a", "2026-11-04T17:00", 55),
			event("a", "2026-11-08T23:00", 50),
			event("a", "2026-11-11T17:00", 35),
			event("a", "2026-11-24T08:00", 99),
		]
		expected = [
			{"start_date": "2026-10-26", "end_date": "2026-11-01", "delta": None},
			{"start_date": "2026-11-02", "end_date": "2026-11-08", "delta": 30},
			{"start_date": "2026-11-09", "end_date": "2026-11-15", "delta": -15},
			{"start_date": "2026-11-16", "end_date": "2026-11-22", "delta": 0},
			{"start_date": "2026-11-23", "end_date": "2026-11-24", "delta": 10},
		]
		self.assertEqual(self.read()["weekly"], expected)
		self.assertEqual(self.read(reporting_date="2027-01-01")["weekly"], expected)
		historical = [*expected[:2], {**expected[2], "end_date": "2026-11-12"}]
		self.assertEqual(
			self.read(reporting_date="2026-11-12", baseline_date="2026-11-10")["weekly"], historical
		)

	def test_weekly_progress_uses_the_same_roots_as_the_filtered_fact(self):
		self.add(
			deliverable("parent", progress=70),
			deliverable("child", "Testing", progress=80),
			deliverable("peer", progress=10),
			deliverable("cancelled", status="Cancelled", progress=100),
		)
		self.structure = {"parent": nested("child")}
		self.journal = [
			event("parent", "2026-11-22T23:59:59", 30),
			event("peer", "2026-11-16T18:00", 0),
			event("child", "2026-11-22T18:00", 60),
			event("cancelled", "2026-11-22T18:00", 0),
		]

		self.assertEqual(self.read()["weekly"][-1]["delta"], 25)
		self.assertEqual(self.read(filters={"category": "Testing"})["weekly"][-1]["delta"], 20)
		self.assertEqual(self.read(filters={"status": "Cancelled"})["weekly"], [])

	def test_weekly_comparison_starts_forecast_at_today_for_unset_current_and_future_reporting_dates(self):
		self.add(
			deliverable(
				"a",
				progress=60,
				planned_start_date="2026-11-15",
				planned_end_date="2026-11-29",
				expected_end_date="2026-12-02",
			)
		)
		self.journal = [
			event("a", "2026-11-15T18:00", 20),
			event("a", "2026-11-22T18:00", 30),
			event("a", "2026-11-23T18:00", 50),
		]

		def weeks(**args):
			return {week["start_date"]: week for week in self.read(**args)["weekly_comparison"]}

		current, following = "2026-11-23", "2026-11-30"
		ordinary = weeks()
		self.assertIsNone(ordinary["2026-11-16"]["forecast"])
		self.assertAlmostEqual(ordinary["2026-11-16"]["planned"], 50)
		self.assertAlmostEqual(ordinary[current]["planned"], 50)
		self.assertEqual(ordinary[current]["end_date"], "2026-11-29")
		self.assertEqual(ordinary[current]["forecast"], 25)
		self.assertEqual(ordinary[current]["forecast_from"], str(TODAY))
		self.assertAlmostEqual(ordinary[current]["trend"], 40 / 9 * 7)
		self.assertEqual(ordinary[following]["forecast"], 15)
		self.assertEqual(ordinary[following]["forecast_from"], "2026-11-29")
		self.assertEqual(
			{day for day, week in ordinary.items() if week["forecast"] is not None}, {current, following}
		)

		for args in (
			{"reporting_date": ""},
			{"reporting_date": str(TODAY)},
			{"baseline_date": "2026-11-23"},
			{"reporting_date": "2026-11-29", "baseline_date": "2026-11-25"},
		):
			with self.subTest(**args):
				self.assertEqual(weeks(**args), ordinary)
		self.assertEqual(self.read()["weekly"][-1]["delta"], 30)

	def test_weekly_comparison_keeps_plan_when_fact_is_missing_and_uses_the_logged_forecast(self):
		self.add(
			deliverable(
				"a", progress=60, planned_start_date="2026-11-15", planned_end_date="2026-11-29"
			)
		)
		def cutoff_week(payload):
			return next(
				week for week in payload["weekly_comparison"] if week["start_date"] == "2026-11-23"
			)

		empty = cutoff_week(self.read(reporting_date="2026-11-23"))
		self.assertAlmostEqual(empty["planned"], 50)
		self.assertIsNone(empty["forecast"])
		self.assertIsNone(empty["trend"])
		self.journal = [event("a", "2026-11-23T18:00", 50, "2026-11-29")]
		payload = self.read(reporting_date="2026-11-23")
		self.assertIsNone(payload["weekly"][-1]["delta"])
		self.assertEqual(cutoff_week(payload)["forecast"], 50)
		self.assertEqual(cutoff_week(payload)["forecast_from"], "2026-11-23")

	def test_sunday_cutoff_shows_the_full_week_of_fact_and_zero_remaining_forecast(self):
		self.add(deliverable("a", progress=80))
		self.journal = [
			event("a", "2026-11-15T18:00", 45, "2026-11-29"),
			event("a", "2026-11-22T18:00", 65, "2026-11-29"),
		]

		payload = self.read(reporting_date="2026-11-22")
		weeks = {week["start_date"]: week for week in payload["weekly_comparison"]}
		self.assertEqual(payload["weekly"][-1]["delta"], 20)
		self.assertEqual(weeks["2026-11-16"]["forecast_from"], "2026-11-22")
		self.assertEqual(weeks["2026-11-16"]["forecast"], 0)
		self.assertEqual(weeks["2026-11-23"]["forecast_from"], "2026-11-22")
		self.assertEqual(weeks["2026-11-23"]["forecast"], 35)

	def test_weekly_comparison_keeps_remote_date_markers_without_filling_empty_years(self):
		self.add(deliverable("a", progress=40))
		self.journal = [event("a", "2026-11-16T18:00", 30)]
		normal = self.read()["weekly_comparison"]
		distant = self.read(reporting_date="2036-11-29", baseline_date="2016-04-12")["weekly_comparison"]

		self.assertEqual(len(distant), len(normal) + 1)
		self.assertEqual(distant[:-1], normal)
		self.assertLessEqual(distant[-1]["start_date"], "2036-11-29")
		self.assertGreaterEqual(distant[-1]["end_date"], "2036-11-29")
		self.assertIsNone(distant[-1]["forecast"])

	def test_missing_history_and_schedule_leave_gaps(self):
		self.add(
			deliverable("a", planned_end_date=None, expected_end_date="2026-11-23"),
			deliverable("b", planned_end_date="2026-11-15", forecast_incomplete=1),
		)
		self.journal = [
			event("a", "2026-11-17T10:00", 10, "2026-11-19"),
			event("b", "2026-11-20T10:00", 70, "2026-11-19"),
		]

		payload = self.read(reporting_date="2026-11-18")
		self.assertEqual(
			payload["weekly"], [{"start_date": "2026-11-16", "end_date": "2026-11-18", "delta": None}]
		)
		early = payload["category"]["series"]
		self.assertTrue(all(progress is None for _, progress in early["actual"]))
		self.assertEqual(early["forecast"], [])
		self.assertEqual(early["trend"], [])
		self.assertEqual(early["planned"], [])
		current = self.read()["category"]
		self.assertEqual(current["forecast_missing"], 2)
		self.assertEqual(current["series"]["forecast"], [])
		self.assertIsNone(current["series"]["actual"][0][1])

	def test_full_fact_history_sets_trend_direction_and_future_reporting_keeps_today_as_cutoff(self):
		self.add(deliverable("a", progress=29))
		self.journal = [
			event("a", "2026-11-01T10:00", 99),
			event("a", "2026-11-21T10:00", 26),
			event("a", "2026-11-25T10:00", 72),
		]
		payload = self.read(reporting_date="2027-04-01")
		self.assertEqual(payload["cutoff"], str(TODAY))
		series = payload["category"]["series"]
		self.assertEqual(series["actual"][-1], [str(TODAY), 29])
		self.assertEqual(series["trend"], [["2026-11-01", 99], [str(TODAY), 29], ["2026-12-04", 0]])
		self.assertEqual(payload["range"][1], "2027-04-01")
		self.assertEqual(payload["reporting_date"], "2027-04-01")
		self.assertIsNone(payload["baseline_date"])

		self.journal[0].progress = 26
		self.rows["a"].progress = 26
		series = self.read()["category"]["series"]
		self.assertEqual(series["trend"][-1], [str(TODAY + timedelta(days=90)), 26])

	def test_dynamics_queries_only_journals_of_readable_filtered_roots(self):
		self.add(deliverable("allowed"), deliverable("other", "Testing"))
		self.structure = {"allowed": nested("foreign")}
		self.assignments = {"foreign": [assignment("private-name")]}
		self.journal = [event("foreign", "2026-11-20", 93), event("allowed", "2026-11-20", 50)]
		payload = self.read(filters={"category": "Rollout"})
		self.assertEqual(payload["category"]["count"], 1)
		self.assertNotIn("private-name", str(payload))
		self.assertEqual(self.journal_query.kwargs["filters"]["deliverable"], ["in", ["allowed"]])

	def test_dynamics_denies_project_access_before_loading_results(self):
		with (
			patch("dinext_project_scope.access.check_project", side_effect=frappe.PermissionError),
			patch.object(data, "get_deliverables") as read_deliverables,
			self.assertRaises(frappe.PermissionError),
		):
			project_result_dynamics("foreign", filters={"category": "private", "responsible": "User:private"})
		read_deliverables.assert_not_called()
