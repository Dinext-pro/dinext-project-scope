import json
from datetime import date, datetime
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, call, patch

import frappe
from openpyxl import load_workbook

from dinext_project_scope import requirements
from dinext_project_scope.analytics import data, export, reports


class TestScopeAnalytics(TestCase):
	def test_results_use_recorded_progress_and_relative_plan_tolerance(self):
		reporting = date(2026, 11, 15)
		baseline = date(2026, 11, 12)
		today = date(2026, 11, 21)
		task = {
			"document_type": "Task",
			"document": "task",
			"progress": 95,
			"planned_start_date": "2026-11-10",
			"planned_end_date": "2026-11-20",
		}
		other = {"document_type": "Note", "document": "other", "is_other": True}
		result = dict(task, document_type=data.DELIVERABLE, document="result", children=[task, other])
		with patch.object(data, "result_progress_history", return_value={
			(data.DELIVERABLE, "result"): [(baseline, 25), (reporting, 48), (reporting, 52.5)],
			("Task", "task"): [(reporting, 46)],
		}) as history:
			data.add_result_progress([result], reporting, baseline, True, today)
		history.assert_called_once_with({data.DELIVERABLE: {"result"}, "Task": {"task"}}, reporting)
		self.assertEqual(result["progress"], 52.5)
		self.assertEqual(result["baseline_progress"], 25)
		self.assertEqual((result["baseline_delta"], result["baseline_delta_direction"]), (27.5, "up"))
		self.assertEqual(result["planned_progress"], 50)
		self.assertEqual((result["plan_delta"], result["plan_delta_direction"]), (2.5, "flat"))
		self.assertEqual((task["plan_delta"], task["plan_delta_direction"]), (-4, "down"))
		self.assertIsNone(task["baseline_delta"])
		self.assertNotIn("progress", other)

	def test_task_baseline_and_delta_use_the_task_progress_journal(self):
		reporting = date(2026, 11, 15)
		baseline = date(2026, 11, 12)
		task = {"document_type": "Task", "document": "task", "progress": 80}
		history_field = frappe._dict(options="Task Progress History", fieldname="custom_progress_history")
		events = [
			frappe._dict(parent="task", changed_on=datetime(2026, 11, 12, 17), new_progress=15),
			frappe._dict(parent="task", changed_on=datetime(2026, 11, 15, 10), new_progress=42),
		]
		with (
			patch.object(data.frappe, "get_meta") as meta,
			patch.object(data.frappe, "get_all", return_value=events) as get_all,
		):
			meta.return_value.get_field.return_value = history_field
			data.add_result_progress([task], reporting, baseline, False, date(2026, 11, 24))
		self.assertEqual([entry.args[0] for entry in get_all.call_args_list], ["Task Progress History"])
		self.assertEqual(task["baseline_progress"], 15)
		self.assertEqual(task["progress"], 42)
		self.assertEqual(task["baseline_delta"], 27)
		self.assertEqual(task["baseline_delta_direction"], "up")

	def test_progress_dates_validate_and_keep_current_progress(self):
		today = date(2026, 11, 21)
		with patch.object(data, "result_progress_history") as history:
			row = {"document_type": data.DELIVERABLE, "document": "result", "progress": 41}
			data.add_result_progress([row], today, None, True, today)
			self.assertEqual(row["progress"], 41)
			self.assertIsNone(row["planned_progress"])
			data.add_result_progress([row], date(2026, 11, 22), None, False, today)
			self.assertIsNone(row["progress"])
		history.assert_not_called()
		for invalid in ("2026-11-21 08:00", "2026-15-12", {"date": "2026-11-18"}):
			with self.assertRaises(frappe.ValidationError):
				data.result_progress_dates(invalid, None, today)
		with self.assertRaises(frappe.ValidationError):
			data.result_progress_dates("2026-11-18", "2026-11-19", today)

	@patch.object(export, "_", lambda string, **_: string)
	def test_results_workbook_exports_visible_progress_columns_and_hierarchy(self):
		with (
			patch.object(export.frappe, "has_permission") as permission,
			patch.object(data, "project_results", return_value={
				"comparison": {"show_plan": True, "baseline_date": "2026-11-12"},
				"rows": [{"label": "Parent", "progress": 54, "baseline_progress": 25,
					"baseline_delta": 29, "baseline_delta_direction": "up", "planned_progress": 50,
					"plan_delta": 4, "plan_delta_direction": "up",
					"children": [{"label": "=Child", "progress": 20}]}],
			}) as payload,
			patch.object(export, "provide_binary_file") as delivery,
		):
			filters = '{"responsible":"User:member"}'
			export.download_project_results("Project", filters, "2026-11-15", "2026-11-12", 1)
		permission.assert_called_once_with(data.DELIVERABLE, "export", throw=True)
		payload.assert_called_once_with("Project", filters, "2026-11-15", "2026-11-12", 1, transposed=0)
		name, extension, content = delivery.call_args.args
		self.assertEqual((name, extension), ("project-results", "xlsx"))
		sheet = load_workbook(BytesIO(content)).active
		self.assertEqual(
			[cell.value for cell in sheet[1][4:9]],
			["Baseline progress", "Δ from baseline", "Progress", "Planned progress", "Δ from plan"],
		)
		headers = {cell.value: cell.column for cell in sheet[1]}
		self.assertEqual(sheet.cell(2, headers["Progress"]).value, 0.54)
		self.assertEqual(sheet.cell(2, headers["Δ from baseline"]).value, 29)
		self.assertEqual(sheet.cell(2, headers["Δ from plan"]).value, 4)
		self.assertEqual(sheet["A3"].data_type, "s")
		self.assertEqual(sheet.row_dimensions[3].outlineLevel, 1)
		self.assertIn("Planned end", headers)

	def test_transposed_results_keep_the_filtered_roots_and_named_element_paths(self):
		today = date(2026, 11, 20)
		person = {"doctype": "User", "name": "member", "label": "Team member", "image": "/files/photo.png"}
		deliverables = {
			"root": {"title": "Warehouse", "status": "In Progress", "category": "Rollout"},
			"peer": {"title": "Packing", "category": "Rollout"},
			"nested": {"title": "Customer integration", "category": "Integration",
				"expected_end_date": date(2026, 11, 26)},
			"separate": {"title": "Training", "category": "Training"},
		}

		def slot(label, kind, target=None, optional=0):
			return {"element_name": label, "element_type": kind, "element": target, "is_optional": optional}

		structure = {
			"root": [
				slot("Installation", data.DELIVERABLE, "nested"),
				slot("Installation", "Task", optional=1),
				slot("Preparation", "Task", "prep"),
			],
			"peer": [
				slot("Installation", "Task", optional=1),
				slot("Installation", data.DELIVERABLE, "nested"),
				slot("Preparation", "Task"),
			],
			"nested": [
				slot("Validation", "Task", "work"),
				slot("Training", "Task"),
				slot("Restricted review", "Task", "private-task"),
			],
		}
		tasks = {
			"work": {
				"subject": "Verify the integration",
				"status": "Completed",
				"custom_planned_start_date": date(2026, 11, 10),
				"custom_planned_end_date": date(2026, 11, 20),
				"completed_on": date(2026, 11, 14),
				"exp_end_date": date(2026, 11, 18),
			},
			"subtask": {"subject": "Scan item", "parent_task": "work"},
			"prep": {"subject": "Prepare the warehouse", "status": "Open", "progress": 0},
		}
		scopes = {
			name: frappe._dict(scope_type="Locations", scope_title=name)
			for name in ("warehouse", "packing", "integration")
		}
		scope_links = {"root": {"warehouse"}, "peer": {"packing"}, "nested": {"integration"}}
		assignments = {"root": {data.ACCOUNTABLE_CODE: [person]}, "nested": {data.ACCOUNTABLE_CODE: [person]}}
		with (
			patch.object(data, "project_ids", return_value=["project"]),
			patch.object(data, "get_deliverables", return_value=deliverables),
			patch.object(data, "load_structure", return_value=structure),
			patch.object(data, "load_result_scopes", return_value=(scopes, scope_links)),
			patch.object(data, "result_tree_responsibilities", return_value=[data.ACCOUNTABLE_CODE]),
			patch.object(data, "load_assignments", return_value={}),
			patch.object(data, "result_tree_responsibles", return_value=assignments),
			patch.object(data, "available_tasks", return_value=tasks),
			patch.object(data, "work_assignees", return_value={("Task", "work"): [person]}),
			patch.object(data, "getdate", side_effect=lambda value=None: value or today),
			patch.object(data, "result_progress_history", return_value={
				(data.DELIVERABLE, "root"): [(date(2026, 11, 12), 18), (date(2026, 11, 15), 54)],
				(data.DELIVERABLE, "nested"): [(date(2026, 11, 12), 25), (date(2026, 11, 15), 31)],
				("Task", "work"): [(date(2026, 11, 12), 90), (date(2026, 11, 15), 72)],
			}),
		):
			unfiltered = data.project_results("project", show_plan=1, transposed=1)
			nested_only = data.project_results("project", {"category": "Integration"}, transposed=1)
			scoped = data.project_results("project", {"scope_items": ["warehouse"]}, transposed=1)
			assigned = data.project_results("project", {"responsible": "User:member"}, transposed=1)
			view = data.project_results(
				"project",
				{"category": "Rollout"},
				reporting_date="2026-11-15",
				baseline_date="2026-11-12",
				show_plan=1,
				transposed=1,
			)

		def group_ids(response):
			return {
				column["group_path"][-1]["label"]: column["element_id"]
				for column in response["matrix_columns"]
				if column.get("element_id")
			}

		initial_groups = group_ids(unfiltered)
		self.assertEqual(set(initial_groups), {"Installation", "Validation", "Preparation"})
		self.assertFalse(any(column["fieldname"].startswith("baseline_") for column in unfiltered["matrix_columns"]))
		initial_rows = {row["document"]: row for row in unfiltered["rows"]}
		preparation = initial_groups["Preparation"]
		self.assertEqual(initial_rows["root"]["elements"][preparation]["progress"], 0)
		self.assertNotIn(preparation, initial_rows["peer"]["elements"])
		self.assertEqual(nested_only["rows"], [])
		self.assertTrue(all(not counts for counts in nested_only["counts"].values()))
		self.assertEqual(nested_only["responsible"]["items"], [])
		self.assertNotIn("Integration", {item["name"] for item in view["options"]["category"]})
		self.assertEqual(view["counts"]["category"], [{"name": "Rollout", "count": 2}])
		self.assertEqual([row["document"] for row in scoped["rows"]], ["root"])
		self.assertEqual(
			{item["name"]: item["count"] for group in scoped["scope_groups"] for item in group["items"]},
			{"warehouse": 1, "packing": 0, "integration": 0},
		)
		self.assertEqual([row["document"] for row in assigned["rows"]], ["root"])
		self.assertEqual(assigned["responsible"]["items"], [{"value": "User:member", "label": "Team member", "count": 1}])
		self.assertEqual(set(group_ids(view)), {"Installation", "Validation", "Preparation"})

		rows = {row["document"]: row for row in view["rows"]}
		self.assertEqual(set(rows), {"root", "peer"})
		self.assertTrue(all(not row.get("context_only") and "children" not in row for row in rows.values()))
		root, peer = rows["root"]["elements"], rows["peer"]["elements"]
		self.assertEqual(len(root), 3)
		self.assertEqual(len(peer), 2)
		self.assertFalse(root.keys() & peer.keys())
		paths = {
			tuple(group["label"] for group in column["group_path"])
			for column in view["matrix_columns"]
			if column.get("group_path")
		}
		self.assertEqual(paths, {("Installation",), ("Installation", "Validation"), ("Preparation",)})
		elements = {row["document"]: row for row in root.values()}
		self.assertEqual(elements["nested"]["end_date"], date(2026, 11, 26))
		work = elements["work"]
		self.assertEqual((work["status"], work["status_tone"]), ("Completed", "green"))
		self.assertEqual((work["progress"], work["planned_progress"]), (72, 50))
		self.assertEqual(work["assignment"], [person])
		self.assertEqual(work["end_date"], date(2026, 11, 14))
		self.assertEqual(
			[
				(row["baseline_progress"], row["progress"], row["baseline_delta"], row["baseline_delta_direction"])
				for row in (rows["root"], elements["nested"], work)
			],
			[(18, 54, 36, "up"), (25, 31, 6, "up"), (90, 72, -18, "down")],
		)
		self.assertIsNone(rows["peer"]["baseline_progress"])
		self.assertIsNone(rows["peer"]["baseline_delta"])

		comparison_fields = ["baseline_progress", "baseline_delta", "progress", "planned_progress"]
		columns = view["matrix_columns"]
		positions = {(column.get("element_id"), column["fieldname"]): i for i, column in enumerate(columns, 1)}
		for element in (None, *root, *peer):
			self.assertEqual(
				[
					column["fieldname"]
					for column in columns
					if column.get("element_id") == element and column["fieldname"] in comparison_fields
				],
				comparison_fields,
			)
		work_id = next(key for key, element in root.items() if element["document"] == "work")
		sheet = load_workbook(BytesIO(export.make_workbook("Results", columns, view["rows"]))).active
		excel_row = next(row[0].row for row in sheet.iter_rows(min_row=4) if row[0].value == "Warehouse")
		baseline_cell = sheet.cell(excel_row, positions[work_id, "baseline_progress"])
		delta_cell = sheet.cell(excel_row, positions[work_id, "baseline_delta"])
		self.assertEqual((baseline_cell.value, baseline_cell.number_format), (0.9, "0.##%"))
		self.assertEqual((delta_cell.value, delta_cell.number_format), (-18, "+0.##;-0.##;0"))
		self.assertEqual(delta_cell.font.color.rgb, "FFA32734")

	@patch.object(export, "_", lambda string, **_: string)
	def test_result_exports_share_nested_headers_and_hide_the_plan_when_unchecked(self):
		stage = {"id": "stage", "label": "Installation"}
		check = {"id": "stage/check", "label": "Validation"}
		columns = [
			reports.column("label", "Deliverable"),
			reports.column("status", "Status", kind="status") | {"group_path": [stage], "element_id": "stage"},
			reports.column("progress", "Actual progress", kind="result_progress")
			| {"group_path": [stage, check], "element_id": "stage/check"},
			reports.column("end_date", "Actual / expected end", kind="date")
			| {"group_path": [stage, check], "element_id": "stage/check"},
		]
		row = {
			"label": "Warehouse",
			"elements": {
				"stage": {"status": "Completed", "status_tone": "green"},
				"stage/check": {"progress": 53, "end_date": date(2026, 11, 25)},
			},
		}
		with (
			patch.object(export.frappe, "has_permission") as permission,
			patch.object(data, "project_results", return_value={
				"comparison": {"show_plan": False, "baseline_date": None},
				"matrix_columns": columns,
				"rows": [row],
			}) as payload,
			patch.object(export, "provide_binary_file") as delivery,
		):
			export.download_project_results("Warehouse", transposed=1)
			payload.assert_called_once()
			self.assertEqual(payload.call_args.kwargs["transposed"], 1)
			permission.assert_called_once_with(data.DELIVERABLE, "export", throw=True)
			name, extension, content = delivery.call_args.args
			self.assertEqual((name, extension), ("project-results-transposed", "xlsx"))
			sheet = load_workbook(BytesIO(content)).active
			self.assertEqual(set(map(str, sheet.merged_cells.ranges)), {"A1:A3", "B1:D1", "B2:B3", "C2:D2"})
			self.assertEqual([sheet["B1"].value, sheet["C2"].value], ["Installation", "Validation"])
			self.assertEqual([cell.value for cell in sheet[4]], ["Warehouse", "Completed", 0.53, datetime(2026, 11, 25)])
			self.assertEqual(sheet["B4"].fill.fgColor.rgb, "FFCFEBD6")
			self.assertEqual(sheet["C4"].number_format, "0.##%")
			self.assertEqual(sheet.freeze_panes, "B4")

			payload.return_value.pop("matrix_columns")
			export.download_project_results("Warehouse")
			ordinary = load_workbook(BytesIO(delivery.call_args.args[2])).active
			ordinary_labels = [cell.value for cell in ordinary[1]]
			self.assertIn("Progress", ordinary_labels)
			self.assertNotIn("Planned end", ordinary_labels)
			self.assertNotIn("Planned progress", ordinary_labels)

	@patch.object(export, "_", lambda string, **_: string)
	def test_acceptance_recheck_is_exported_with_status_tone(self):
		row = {
			"document_type": data.DELIVERABLE,
			"status": "Completed",
			"status_tone": "green",
			"progress": 95,
			"requires_recheck": True,
		}
		for kind, expected in (
			("status", "Completed · Acceptance needs review"),
			("trace_state", "Completed · 95% · Acceptance needs review"),
		):
			with self.subTest(kind=kind):
				columns = [reports.column("status", "Status", kind=kind)]
				workbook = export.make_workbook("Scope test", columns, [row])
				cell = load_workbook(BytesIO(workbook)).active["A2"]
				self.assertEqual(cell.value, expected)
				self.assertEqual(cell.fill.fgColor.rgb, "FFCFEBD6")

	@patch("dinext_project_scope.access.has_project_access", side_effect=lambda project: project == "public")
	@patch("dinext_project_scope.access.readable_projects", return_value=["public", "private"])
	def test_cross_project_scope_checks_each_project(self, _listed, _accessible):
		self.assertEqual(data.project_ids(), ["public"])

	@patch.object(data, "child_rows", return_value={})
	def test_constraint_register_selects_titles_from_canonical_project_table(self, child_rows):
		data.get_constraints(["p1"])
		assert child_rows.call_args.args[:4] == (
			"Project Constraint",
			["p1"],
			"Project",
			"project_constraints",
		)
		self.assertIn("subject", child_rows.call_args.args[4])
		self.assertIn("verification_note", child_rows.call_args.args[4])
		self.assertIn("verified_at", child_rows.call_args.args[4])

	@patch.object(export, "_", lambda string, **_: string)
	@patch.object(reports, "_", lambda string, **_: string)
	def test_constraint_register_exports_actual_verification_separately_from_plan(self):
		planned = date(2026, 11, 29)
		verified = datetime(2026, 11, 20, 10, 30)
		note = "Confirmed against the supplier calendar."
		assumption = {
			"parent": "p1",
			"subject": "Supplier capacity",
			"record_type": "Assumption",
			"review_date": planned,
			"verification_status": "Confirmed",
			"verification_note": note,
			"verified_at": verified,
		}
		with (
			patch.object(data, "project_ids", return_value=["p1"]),
			patch.object(data, "get_constraints", return_value={"assumption": assumption}),
			patch.object(reports, "getdate", return_value=date(2026, 11, 20)),
		):
			columns, rows = reports.constraint_register({"project": "p1", "verification_status": "Confirmed"})

		by_field = {column["fieldname"]: column for column in columns}
		self.assertEqual(by_field["review_date"]["label"], "Planned review date")
		self.assertEqual(by_field["verification_note"]["label"], "Verification Note")
		self.assertEqual(by_field["verification_note"]["kind"], "note")
		self.assertEqual(by_field["verified_at"]["fieldtype"], "Datetime")
		self.assertEqual(rows[0]["verification_note"], note)
		self.assertEqual(rows[0]["verified_at"], verified)
		book = load_workbook(BytesIO(export.make_workbook(reports.CONSTRAINT_REGISTER, columns, rows)))
		headers, values = book.active.values
		exported = dict(zip(headers, values, strict=True))
		self.assertEqual(exported["Planned review date"], datetime.combine(planned, datetime.min.time()))
		self.assertEqual(exported["Verification Note"], note)
		self.assertEqual(exported["Verified At"], verified)

	@patch.object(reports, "_", lambda string, **_: string)
	def test_detached_specification_filters_current_requirements_keeps_their_ancestors(self):
		member = frappe._dict(requirement_title="In scope", status="New", parent_project_requirement="parent")
		project_graph = requirements.Composition(
			requirements={
				"parent": frappe._dict(requirement_title="Parent", status="New"),
				"member": member,
				"other": frappe._dict(requirement_title="Other", status="New"),
			},
			paths={"parent": [[]], "member": [[], ["connected"]], "other": [[]]},
		)
		selected = frappe._dict(name="detached", project="p1", doctype=requirements.SPECIFICATION)
		selected_graph = requirements.Composition(
			requirements={
				"member": member,
				"outside": frappe._dict(requirement_title="Outside current scope", status="New"),
			},
			paths={"member": [["detached", "nested"]], "outside": [["detached"]]},
		)
		with (
			patch.object(requirements, "_project_composition", return_value=project_graph),
			patch.object(requirements.access, "check_document", return_value=selected) as read_specification,
			patch.object(requirements, "specification_graph", return_value=selected_graph) as resolve,
			patch(
				"dinext_project_scope.requirement_approval.requirement_states",
				return_value={name: "Draft" for name in project_graph.requirements},
			),
			patch.object(data, "project_ids", return_value=["p1"]),
			patch.object(data, "get_deliverables", return_value={}),
			patch.object(data, "load_structure", return_value={}),
			patch.object(data, "available_tasks", return_value={}),
			patch.object(reports, "getdate", return_value=date(2026, 11, 20)),
		):
			_, rows = reports.traceability({"project": "p1", "specification": "detached"})

		self.assertEqual(
			[(row["document"], row["context_only"]) for row in rows], [("parent", True), ("member", False)]
		)
		read_specification.assert_called_once_with(requirements.SPECIFICATION, "detached")
		resolve.assert_called_once_with(selected, mode="visible")

	def test_project_tree_keeps_only_matching_sources_when_filtering_by_specification(self):
		member = frappe._dict(requirement_title="In scope", status="New")
		graph = requirements.Composition(
			requirements={"member": member, "other": frappe._dict(requirement_title="Other", status="New")},
			paths={"member": [[], ["selected"], ["outer", "selected"]], "other": [[]]},
		)
		with (
			patch.object(requirements, "_project_composition", return_value=graph),
			patch(
				"dinext_project_scope.requirement_approval.requirement_states",
				return_value={"member": "Draft"},
			),
		):
			rows = requirements.project_rows("p1", "selected")

		self.assertEqual([row["name"] for row in rows], ["member"])
		self.assertEqual(rows[0]["paths"], [["selected"], ["outer", "selected"]])

	def test_root_progress_weights_results_equally(self):
		deliverables = {
			"parent-a": {"progress": 20},
			"parent-b": {"progress": 80},
			"shared": {"progress": 99},
			"cancelled": {"status": "Cancelled", "progress": 80},
		}
		structure = {
			"parent-a": [{"element_type": "Project Deliverable", "element": "shared"}],
			"parent-b": [{"element_type": "Project Deliverable", "element": "shared"}],
			"cancelled": [{"element_type": "Project Deliverable", "element": "parent-a"}],
		}
		self.assertEqual(data.root_progress(deliverables, structure), {"count": 2, "progress": 50})
		self.assertEqual(
			data.root_progress({"cancelled": deliverables["cancelled"]}, {}), {"count": 0, "progress": None}
		)

	def test_root_plan_averages_linear_progress_of_the_same_results_as_fact(self):
		today = date(2026, 11, 10)
		deliverables = {
			"dated": {"progress": 20, "planned_start_date": "2026-11-06", "planned_end_date": "2026-11-14"},
			"milestone": {
				"progress": 40,
				"planned_start_date": "2026-11-10",
				"planned_end_date": "2026-11-10",
			},
			"future": {"progress": 60, "planned_start_date": "2026-11-11", "planned_end_date": "2026-11-15"},
			"nested": {"progress": 90},
			"cancelled": {"status": "Cancelled", "progress": 100},
		}
		structure = {"dated": [{"element_type": "Project Deliverable", "element": "nested"}]}
		self.assertEqual(
			data.root_progress(deliverables, structure, plan_date=today),
			{"count": 3, "progress": 40, "planned_progress": 50},
		)
		for dates in (
			{"planned_start_date": None},
			{"planned_end_date": "2026-11-05"},
			{"plan_incomplete": 1},
		):
			with self.subTest(dates=dates):
				results = {**deliverables, "dated": {**deliverables["dated"], **dates}}
				self.assertEqual(
					data.root_progress(results, structure, plan_date=today),
					{"count": 3, "progress": 40, "planned_progress": None},
				)
		self.assertEqual(
			data.root_progress({}, {}, plan_date=today),
			{"count": 0, "progress": None, "planned_progress": None},
		)

	def test_result_tree_hides_only_unlinked_optional_slots(self):
		deliverables = {"D": {"title": "Result", "progress": 75}}
		slots = [
			{"element_name": "Optional", "element_type": "Task", "is_optional": 1},
			{"element_name": "Required", "element_type": "Task", "is_optional": 0},
			{"element_name": "Selected", "element_type": "Task", "is_optional": 1, "element": "T"},
			{"element_name": "Restricted", "element_type": "Task", "is_optional": 1, "element": "H"},
		]
		tree, _ = data.results_view(
			deliverables, {"D": slots}, {"T": {"subject": "Selected", "type": "Bug"}}, {}, {}
		)
		self.assertEqual(tree[0]["progress"], 75)
		children = {row["label"]: row for row in tree[0]["children"]}
		self.assertEqual(set(children), {"Required", "Selected", "Restricted"})
		self.assertEqual(children["Selected"]["deliverable_type"], "Bug")
		self.assertEqual(children["Restricted"]["status_note"], "Work is unavailable")

	def test_result_tree_repeats_shared_result_but_charts_count_one(self):
		deliverables = {
			"early": {"name": "early", "title": "Early", "planned_end_date": "2026-11-09"},
			"late": {"name": "late", "title": "Late", "expected_end_date": "2026-11-12"},
			"shared": {"name": "shared", "title": "Shared", "deliverable_type": "Shared"},
		}
		structure = {
			parent: [{"name": f"slot-{parent}", "element_type": "Project Deliverable", "element": "shared"}]
			for parent in ("early", "late")
		}
		tree, counts = data.results_view(
			deliverables, structure, {}, {}, {"deliverable_type": "Shared"}, date(2026, 11, 17)
		)
		self.assertEqual([row["document"] for row in tree], ["early", "late"])
		self.assertEqual([row["children"][0]["document"] for row in tree], ["shared", "shared"])
		self.assertNotEqual(tree[0]["children"][0]["id"], tree[1]["children"][0]["id"])
		self.assertEqual(counts["deliverable_type"], [{"name": "Shared", "count": 1}])

	def test_project_results_uses_only_readable_type_and_accountable_images(self):
		deliverables = {
			"review": {"title": "Review", "deliverable_type": "Document", "progress": 45},
			"nested": {"title": "Nested review", "deliverable_type": "Restricted type"},
			"untyped": {"title": "Untyped result"},
		}
		structure = {
			"review": [
				{"element_type": data.DELIVERABLE, "element": "nested"},
				{"element_type": "Task", "element": "work"},
			]
		}
		assignments = {
			"review": [
				{
					"responsible_type": doctype,
					"responsible": name,
					"responsibility": data.ACCOUNTABLE_CODE,
				}
				for doctype, name in (
					("User", "manager"),
					("User", "without-image"),
					("Contact", "customer"),
					("Contact", "restricted"),
				)
			]
		}
		assignments["review"] += [
			assignments["review"][0],
			{"responsibility": "other", "responsible_type": "User", "responsible": "not-selected"},
		]
		readable = {
			"Project Deliverable Type": {"Document": {"icon": "/files/document.svg", "color": "#123456"}},
			"User": {
				"manager": {"full_name": "Project manager", "user_image": "/files/manager.png"},
				"without-image": {"full_name": "Without image"},
			},
			"Contact": {"customer": {"full_name": "Customer", "image": "/files/customer.png"}},
		}
		with (
			patch.object(data, "project_ids", return_value=["p1"]),
			patch.object(data, "get_deliverables", return_value=deliverables),
			patch.object(data, "load_result_scopes", return_value=({}, {})),
			patch.object(data, "load_structure", return_value=structure),
			patch.object(data, "load_assignments", return_value=assignments),
			patch.object(
				data,
				"result_tree_responsibilities",
				return_value=[data.ACCOUNTABLE_CODE],
			),
			patch.object(
				data, "responsibility_definitions", return_value={data.ACCOUNTABLE_CODE: {"enabled": 1}}
			),
			patch.object(
				data, "available_tasks", return_value={"work": {"subject": "Work", "type": "Task type"}}
			),
			patch.object(data, "getdate", return_value=date(2026, 11, 20)),
			patch.object(data, "work_assignees", return_value={("Task", "work"): [{"name": "assigned"}]}),
			patch.object(data, "select_rows", side_effect=lambda doctype, *_: readable[doctype]) as select,
		):
			result = data.project_results("p1")

		select.assert_has_calls(
			[
				call(
					"Project Deliverable Type",
					{"name": ["in", ["Document", "Restricted type"]]},
					["name", "icon", "color"],
				),
				call(
					"User",
					{"name": ["in", ["manager", "without-image"]]},
					["name", "full_name", "user_image"],
				),
				call("Contact", {"name": ["in", ["customer", "restricted"]]}, ["name", "full_name", "image"]),
			],
			any_order=True,
		)
		self.assertEqual(select.call_count, 3)
		review, untyped = result["rows"]
		self.assertEqual((review["document"], review["label"], review["progress"]), ("review", "Review", 45))
		self.assertEqual(review["deliverable_type"], "Document")
		self.assertEqual(review["deliverable_type_icon"], "/files/document.svg")
		self.assertEqual(review["deliverable_type_color"], "#123456")
		self.assertEqual(
			review["accountable"],
			[
				{
					"doctype": "Contact",
					"name": "customer",
					"label": "Customer",
					"image": "/files/customer.png",
				},
				{"doctype": "Contact", "name": "restricted", "label": "restricted", "image": None},
				{
					"doctype": "User",
					"name": "manager",
					"label": "Project manager",
					"image": "/files/manager.png",
				},
				{"doctype": "User", "name": "without-image", "label": "Without image", "image": None},
			],
		)
		nested, work = review["children"]
		self.assertEqual(nested["deliverable_type"], "Restricted type")
		for row in (nested, untyped):
			self.assertIsNone(row["deliverable_type_icon"])
			self.assertIsNone(row["deliverable_type_color"])
			self.assertEqual(row["accountable"], [])
		self.assertEqual(work["deliverable_type"], "Task type")
		self.assertNotIn("deliverable_type_icon", work)
		self.assertNotIn("accountable", work)
		self.assertEqual(review["assignment"], review["accountable"])
		self.assertEqual(work["assignment"], [{"name": "assigned"}])

	def test_results_tree_honors_configured_responsibility_order_and_empty_list(self):
		settings = frappe._dict(
			result_tree_responsibilities=[
				frappe._dict(responsibility=code) for code in ("review", "obsolete", "work", "review")
			]
		)
		with (
			patch.object(data.frappe, "get_cached_doc", return_value=settings),
			patch.object(
				data,
				"responsibility_definitions",
				return_value={
					"review": {"enabled": 1, "responsibility": "Reviewer"},
					"obsolete": {"enabled": 0, "responsibility": "Obsolete"},
					"work": {"enabled": 1, "responsibility": "Contributor"},
				},
			),
		):
			self.assertEqual(
				data.result_tree_responsibilities(),
				["review", "work"],
			)
			settings.result_tree_responsibilities = []
			self.assertEqual(data.result_tree_responsibilities(), [])

	def test_work_assignees_are_scoped_to_visible_documents_and_open_todos(self):
		todos = [frappe._dict(reference_name="W", allocated_to="user")]
		user = {"full_name": "Person", "user_image": "/files/portrait.png"}
		with (
			patch.object(data.frappe, "get_all", return_value=todos) as query,
			patch.object(data, "select_rows", return_value={"user": user}) as select,
		):
			assigned = data.work_assignees({"W": {}}, {("Contact", "W"): {}})
		select.assert_called_once_with(
			"User", {"name": ["in", ["user"]]}, ["name", "full_name", "user_image"]
		)
		for key in (("Task", "W"), ("Contact", "W")):
			avatar = assigned[key][0]
			self.assertEqual(
				(avatar["name"], avatar["label"], avatar["image"]), ("user", "Person", "/files/portrait.png")
			)
		for kind in ("Task", "Contact"):
			query.assert_any_call(
				"ToDo",
				filters={"reference_type": kind, "reference_name": ["in", ["W"]], "status": "Open"},
				fields=["reference_name", "allocated_to"],
			)

	def test_standard_result_type_icons_are_distinct_bundled_assets(self):
		app = Path(data.__file__).parents[1]
		types = json.loads((app / "fixtures/project_deliverable_type.json").read_text(encoding="utf-8"))
		icons = {row["icon"] for row in types}
		self.assertEqual(len(icons), 5)
		for icon in icons:
			self.assertTrue(icon.startswith("/assets/dinext_project_scope/icons/deliverable-types/"))
			asset = app / "public" / icon.removeprefix("/assets/dinext_project_scope/")
			self.assertTrue(asset.is_file(), icon)

	def test_history_has_no_synthetic_actual_values(self):
		events = [
			{"log_date": datetime(2026, 11, 8, 10), "progress": 25},
			{"log_date": datetime(2026, 11, 10, 10), "progress": 10},
		]
		result = {"planned_start_date": "2026-11-02", "planned_end_date": "2026-11-12"}
		first = data.progress_series(result, events, date(2026, 11, 17))
		second = data.progress_series(dict(result, planned_end_date="2026-11-02"), events, date(2026, 11, 17))
		self.assertEqual([value for _, value in first["actual"]], [25, 10])
		self.assertEqual(first["actual"], second["actual"])
		self.assertIn(["2026-11-02", 100], second["planned"])
		self.assertEqual(second["plan_step"], True)
		self.assertEqual(first["planned"][0], ["2026-11-02", 0])
		self.assertEqual(data.progress_series({}, [], date(2026, 11, 17))["plan_reason"], "missing")
		self.assertEqual(
			data.progress_series(dict(result, planned_end_date="2026-11-01"), [], date(2026, 11, 17))[
				"plan_reason"
			],
			"invalid",
		)

	def test_plan_is_clamped_through_events_on_the_planned_end_date(self):
		result = {"planned_start_date": "2026-11-01", "planned_end_date": "2026-11-10"}
		events = [{"log_date": datetime(2026, 11, 10, 18), "progress": 80}]
		series = data.progress_series(result, events, date(2026, 11, 10))
		self.assertEqual(series["planned"][-1], ["2026-11-10T18:00:00", 100])

	def test_recalculation_with_unchanged_progress_keeps_recorded_points(self):
		events = [
			{"log_date": datetime(2026, 11, 7, 10), "progress": 0},
			{"log_date": datetime(2026, 11, 8, 10), "progress": 60},
			{"log_date": datetime(2026, 11, 10, 10), "progress": 20},
			{"log_date": datetime(2026, 11, 11, 10), "progress": 20},
			{"log_date": datetime(2026, 11, 13, 10), "progress": 60},
		]
		result = {"planned_start_date": "2026-11-02", "planned_end_date": "2026-11-18"}
		series = data.progress_series(result, events, date(2026, 11, 17))
		self.assertEqual(
			series["actual"],
			[
				["2026-11-07T10:00:00", 0],
				["2026-11-08T10:00:00", 60],
				["2026-11-10T10:00:00", 20],
				["2026-11-13T10:00:00", 60],
			],
		)

	def test_traceability_uses_plan_and_retains_terminal_tones(self):
		today = date(2026, 11, 17)
		result = {"planned_end_date": "2026-11-09"}
		self.assertEqual(data.result_tone(dict(result, status="Completed"), today), "green")
		self.assertEqual(data.result_tone(dict(result, status="Cancelled"), today), "gray")
		self.assertEqual(data.result_tone(dict(result, status="Acceptance"), today), "yellow")
		self.assertEqual(data.result_tone(dict(result, status="In Progress"), today), "red")
		self.assertEqual(
			data.result_tone({"status": "In Progress", "expected_end_date": "2026-11-09"}, today), "blue"
		)

	@patch.object(reports, "_", lambda string, **_: string)
	def test_traceability_keeps_context_and_grouped_task_paths(self):
		requirements = {
			"top": {"title": "Navigation parent", "kind": "Other"},
			"first": {"title": "First", "kind": "Selected", "parent": "top"},
			"second": {"title": "Second", "kind": "Selected", "parent": "top"},
			"unlinked": {"title": "Unlinked", "kind": "Selected", "approval_stale": True},
		}
		deliverables = {
			"result": {"title": "Shared result", "status": "Acceptance", "planned_end_date": "2026-11-12"}
		}
		structure = {"result": [{"element_type": "Task", "element": "group"}]}
		tasks = {
			"group": {"subject": "Task group", "progress": 40},
			"subtask": {"subject": "Child task", "parent_task": "group", "progress": 80},
		}
		with (
			patch.object(data, "project_ids", return_value=["p1"]),
			patch.object(data, "get_deliverables", return_value=deliverables),
			patch.object(data, "load_structure", return_value=structure),
			patch.object(data, "available_tasks", return_value=tasks),
			patch.object(reports, "scope_requirement_rows", return_value=requirements),
			patch.object(
				reports, "requirement_results", return_value={"first": ["result"], "second": ["result"]}
			),
			patch.object(reports, "getdate", return_value=date(2026, 11, 17)),
		):
			_, rows = reports.traceability({"project": "p1", "kind": "Selected"})
		parent = next(row for row in rows if row["document"] == "top")
		self.assertTrue(parent["context_only"])
		results = [row for row in rows if row["document"] == "result"]
		self.assertEqual([row["status_tone"] for row in results], ["yellow", "yellow"])
		self.assertNotEqual(results[0]["id"], results[1]["id"])
		self.assertEqual([row["depth"] for row in rows if row["document"] == "subtask"], [4, 4])
		unlinked = next(row for row in rows if row["document"] == "unlinked")
		self.assertEqual(unlinked["status_tone"], "red")
		self.assertTrue(unlinked["approval_stale"])

	@patch.object(reports, "_", lambda string, **_: string)
	@patch.object(export, "_", lambda string, **_: string)
	def test_coverage_reports_active_results_and_preserves_ancestors_in_excel(self):
		requirements = {
			"group": {"title": "Requirement group", "is_group": 1, "status": "Approved"},
			"unlinked": {"title": "Unlinked requirement", "parent": "group", "status": "New"},
			"cancelled_work": {"title": "Only cancelled work", "parent": "group", "status": "Approved"},
			"archived": {"title": "Cancelled requirement", "status": "Cancelled"},
			"ready": {"title": "Ready for completion", "status": "In Progress"},
			"open": {"title": "Completed too soon", "status": "Done"},
			"recheck": {"title": "Acceptance reopened", "status": "Done"},
			"accepted": {"title": "Accepted requirement", "status": "Done"},
		}
		deliverables = {
			"cancelled": {"title": "Cancelled work", "status": "Cancelled"},
			"completed": {"title": "Accepted work", "status": "Completed"},
			"acceptance": {"title": "Awaiting acceptance", "status": "Acceptance", "progress": 100},
			"recheck": {"title": "Needs review", "status": "Completed", "requires_recheck": 1},
		}
		links = {
			"cancelled_work": {"cancelled"},
			"ready": {"completed", "cancelled"},
			"open": {"completed", "acceptance"},
			"recheck": {"recheck"},
			"accepted": {"completed"},
		}
		cases = {
			"without_active_results": {"unlinked", "cancelled_work"},
			"results_completed": {"ready"},
			"open_results": {"open", "recheck"},
		}
		with (
			patch.object(data, "project_ids", return_value=["p1"]),
			patch.object(data, "get_deliverables", return_value=deliverables),
			patch.object(data, "load_structure", return_value={}),
			patch.object(reports, "scope_requirement_rows", return_value=requirements),
			patch.object(reports, "requirement_results", return_value=links),
			patch.object(reports, "getdate", return_value=date(2026, 12, 1)),
		):
			for coverage, expected in cases.items():
				with self.subTest(coverage=coverage):
					columns, rows = reports.traceability({"project": "p1", "coverage": coverage})
					matches = {
						row["document"] for row in rows
						if row["document_type"] == data.REQUIREMENT and not row["context_only"]
					}
					self.assertEqual(matches, expected)
					if coverage == "without_active_results":
						self.assertTrue(next(row for row in rows if row["document"] == "group")["context_only"])
						self.assertIn("cancelled", {row["document"] for row in rows})
						book = load_workbook(BytesIO(export.make_workbook(reports.TRACEABILITY, columns, rows)))
						self.addCleanup(book.close)
						lines = list(book.active.values)
						row = next(row for row in lines if row[0] == "Only cancelled work")
						self.assertIn("Only cancelled deliverables are linked", row[2])

	@patch.object(reports, "_", lambda string, **_: string)
	def test_impact_filters_match_one_row_and_preserve_unfiltered_maximum(self):
		requests = {"cr": {"name": "cr", "creation": datetime(2026, 11, 17, 23, 59, 59)}}
		impacts = {
			"cr": [
				{"type": "schedule", "level": "Strong"},
				{"type": "schedule", "level": "Weak", "estimation": "3\u20135"},
				{"type": "quality", "level": None},
				{"type": "schedule", "level": None},
			]
		}
		_, rows = reports.impact_matrix(
			requests, impacts, [], {"impact_type": "quality", "impact_level": "Strong"}
		)
		self.assertEqual(rows, [])
		columns, rows = reports.impact_matrix(
			requests,
			impacts,
			["cost"],
			{"impact_type": "schedule", "impact_level": "Weak", "to_date": "2026-11-17"},
		)
		cells = {
			column["label"]: rows[0]["cells"].get(column["fieldname"])
			for column in columns
			if column.get("group")
		}
		self.assertIsNone(cells["cost"])
		self.assertIsNone(cells["quality"]["level"])
		schedule = cells["schedule"]
		self.assertEqual(schedule["level"], "Strong")
		self.assertEqual(schedule["unspecified"], 1)
		self.assertEqual([item["matched"] for item in schedule["details"]], [False, True, False])
		self.assertEqual(schedule["details"][1]["estimation"], "3\u20135")

	@patch.object(export, "_", lambda string, **_: string)
	@patch.object(reports, "_", lambda string, **_: string)
	def test_impact_workbook_retains_colors_matches_and_text(self):
		columns, rows = reports.impact_matrix(
			{"cr": {"name": "cr", "title": "@User text", "creation": datetime(2026, 11, 17, 23, 59, 59)}},
			{
				"cr": [
					{"type": "schedule", "level": "Strong", "estimation": "=3+5"},
					{
						"type": "schedule",
						"level": "Weak",
						"estimation": "3\u20135",
						"explanation": "Two stages",
					},
				]
			},
			["quality"],
			{"impact_type": "schedule", "impact_level": "Weak"},
		)
		book = load_workbook(BytesIO(export.make_workbook(reports.IMPACT, columns, rows)))
		table = book.worksheets[0]
		self.assertEqual(table["G3"].value, "Strong")
		self.assertEqual(table["G3"].fill.fgColor.rgb, "FFC62828")
		self.assertIsNone(table["F3"].value)
		self.assertEqual(table["A3"].value, "@User text")
		self.assertEqual(table["E3"].value, datetime(2026, 11, 17, 23, 59, 59))
		details = book["Impact details"]
		self.assertEqual(details["F2"].value, "=3+5")
		self.assertEqual(details["F2"].data_type, "s")
		self.assertEqual(details["F3"].value, "3\u20135")
		self.assertEqual(details["K3"].value, "Yes")

	def test_structure_names_are_localized_in_linked_and_unassigned_result_rows(self):
		slots = [
			{"element_name": "Разработка", "element_type": "Task", "element": "T"},
			{"element_name": "Отработка замечаний", "element_type": "Task"},
		]
		for language, linked_label, unassigned_label in (
			("en", "Drafting", "Addressing feedback"),
			("ru", "Разработка", "Отработка замечаний"),
		):
			with self.subTest(language=language), patch.object(frappe.local, "lang", language):
				tree = data.StructureTree(
					{"D": {"title": "Rollout"}},
					{"D": slots},
					{"T": {"subject": "Prepare the rollout"}},
					{},
					date(2026, 11, 27),
				)
				children = tree.deliverable("D")["children"]
				linked = next(row for row in children if row.get("document") == "T")
				unassigned = next(row for row in children if not row.get("document"))
				self.assertEqual(linked["label"], "Prepare the rollout")
				self.assertEqual(linked["slot_label"], linked_label)
				self.assertEqual(unassigned["label"], unassigned_label)
		self.assertEqual(slots[0]["element_name"], "Разработка")

	def test_responsibility_abbreviations_follow_locale_in_rows_and_excel(self):
		definitions = {
			"О": {"responsibility": "Ответственный", "color": "#C62828"},
			"И": {"responsibility": "Исполнитель"},
			"Keep": {"responsibility": "Custom responsibility"},
		}
		assignments = {
			"r1": [
				{
					"project_role": "Lead",
					"responsible_type": "User",
					"responsible": "manager@example.test",
					"responsibility": code,
				}
				for code in definitions
			]
		}
		for language, abbreviation, label in (
			("en", "A", "Accountable"),
			("ru", "О", "Ответственный"),
		):
			with self.subTest(language=language), patch.object(frappe.local, "lang", language):
				columns, rows = reports.responsibility_matrix(
					{"r1": {"name": "r1", "title": "Rollout"}},
					assignments,
					definitions,
					{},
					{},
					{"responsibility": ["О", "Keep"]},
				)
				field = columns[-1]["fieldname"]
				entries = rows[-1]["cells"][field]
				self.assertEqual([entry["code"] for entry in entries], ["Keep", "О"])
				self.assertEqual([entry["abbreviation"] for entry in entries], ["Keep", abbreviation])
				self.assertEqual(entries[-1]["label"], label)
				expected = f"Keep / {abbreviation}"
				self.assertEqual(rows[-1][field], expected)
				book = load_workbook(BytesIO(export.make_workbook(reports.RESPONSIBILITY, columns, rows)))
				self.assertEqual(book.worksheets[0]["C4"].value, expected)
				self.assertEqual(book.worksheets[1]["A3"].value, abbreviation)
				self.assertEqual(book.worksheets[1]["B3"].value, label)
				self.assertEqual(book.worksheets[1]["A3"].font.color.rgb, "FFC62828")

	@patch.object(export, "_", lambda string, **_: string)
	@patch.object(reports, "_", lambda string, **_: string)
	def test_workbook_keeps_role_groups_typed_values_and_all_codes(self):
		definitions = {
			"Do": {"responsibility": "Does the work", "color": "#12ABFF"},
			"Own": {"responsibility": "Accountable", "color": "#DC2525"},
		}
		assignments = {
			"r1": [
				{
					"project_role": "Lead",
					"responsible_type": "User",
					"responsible": "x",
					"responsibility": "Do",
				},
				{
					"project_role": "Lead",
					"responsible_type": "User",
					"responsible": "x",
					"responsibility": "Own",
				},
				{
					"project_role": "Lead",
					"responsible_type": "Contact",
					"responsible": "x",
					"responsibility": "Do",
				},
			]
		}
		columns, rows = reports.responsibility_matrix(
			{"r1": {"name": "r1", "title": "=1+2", "category": "Cat", "deliverable_type": "Type"}},
			assignments,
			definitions,
			{("Contact", "x"): {"full_name": "Same"}, ("User", "x"): {"full_name": "Same"}},
			{},
			{},
		)
		self.assertEqual(len([column for column in columns if column.get("group")]), 2)
		self.assertEqual(
			data.normalize_filters({"responsibility": ["Do", "Own"]}, list_fields=("responsibility",)),
			{"responsibility": ["Do", "Own"]},
		)
		for filters in (
			{"responsibility": ["Do", {"value": "Own"}]},
			{"project": ["P1", "P2"]},
		):
			with self.assertRaises(frappe.ValidationError):
				data.normalize_filters(filters, list_fields=("responsibility",))
		selected_columns, selected_rows = reports.responsibility_matrix(
			{"r1": {"name": "r1"}},
			assignments,
			definitions,
			{("Contact", "x"): {"full_name": "Same"}, ("User", "x"): {
				"full_name": "Same", "user_image": "/files/member.png",
			}},
			{},
			{"responsibility": ["Own", "Do"], "responsible_type": "User"},
		)
		assignee = selected_columns[-1]["assignee"]
		self.assertEqual(assignee["image"], "/files/member.png")
		self.assertEqual(assignee["label"], "Same")
		self.assertEqual(selected_rows[-1]["assignment_1"], "Do / Own")

		self.assertEqual(
			reports.responsibility_matrix(
				{"r1": {"name": "r1"}},
				assignments,
				definitions,
				{},
				{},
				{"responsibility": "Own", "responsible_type": "Contact", "responsible": "x"},
			)[1],
			[],
		)
		buffer = export.make_workbook("Project Responsibility Matrix", columns, rows)
		book = load_workbook(BytesIO(buffer), rich_text=True)
		table = book.worksheets[0]
		self.assertIn("C1:D1", table.merged_cells)
		self.assertEqual(table["A3"].value, "Cat")
		self.assertEqual(table["A4"].value, "=1+2")
		self.assertEqual(table["A4"].data_type, "s")
		self.assertTrue(table["A4"].alignment.wrap_text)
		self.assertEqual(table["A4"].alignment.indent, 1)
		self.assertEqual(table["B4"].value, "Type")
		multiple = next(cell for cell in table[4][2:] if "Own" in str(cell.value))
		self.assertTrue(multiple.alignment.wrap_text)
		self.assertEqual(
			[block.font.color.rgb for block in multiple.value if hasattr(block, "font")],
			["FF12ABFF", "FFDC2525"],
		)
		self.assertEqual(book["Legend"]["B2"].value, "Does the work")

	@patch.object(export, "_", lambda string, **_: string)
	@patch.object(export, "dataset", side_effect=frappe.PermissionError)
	@patch.object(export, "get_report_doc")
	@patch.object(frappe, "has_permission", return_value=True)
	def test_download_rechecks_project_through_report_selection(self, _, get_report, dataset):
		get_report.return_value = frappe._dict(ref_doctype="Project Deliverable")
		with (
			patch.object(
				frappe.local,
				"flags",
				frappe._dict(in_test=True),
				create=not hasattr(frappe.local, "flags"),
			),
			self.assertRaises(frappe.PermissionError),
		):
			export.download("Project Responsibility Matrix", {"project": "formerly-visible"})
		dataset.assert_called_once_with("Project Responsibility Matrix", {"project": "formerly-visible"})
