"""Build the column groups and rows shared by the transposed grid and workbook."""

from collections import Counter, defaultdict
from urllib.parse import quote

from frappe import _
from frappe.utils import getdate

from dinext_project_scope.analytics.contracts import ResultElementGroup, ResultMatrixColumn, ResultRow


def describe_slots(structure):
	described = {}
	for result, slots in structure.items():
		occurrences = Counter()
		described[result] = []
		for position, slot in enumerate(slots, start=1):
			name = (slot.get("element_name") or "").strip()
			occurrences[name] += 1
			described[result].append({
				**slot,
				"structure_slot": {"name": name, "position": position, "occurrence": occurrences[name]},
			})
	return described


def _metrics(show_plan: bool, show_baseline: bool) -> list[ResultMatrixColumn]:
	progress_width = 86
	date_width = 104
	fields = [("status", _("Status"), "status", 112)]
	if show_baseline:
		fields.extend([
			("baseline_progress", _("Baseline progress"), "result_progress", progress_width),
			("baseline_delta", _("Δ from baseline"), "result_delta", 84),
		])
	fields.append(
		("progress", _("Actual progress", context="Dinext.ProjectScope.Comparison"), "result_progress", progress_width)
	)
	if show_plan:
		fields.append((
			"planned_progress",
			_("Planned progress", context="Dinext.ProjectScope.Comparison"),
			"result_progress",
			progress_width,
		))
	fields.append(("assignment", _("Assignment"), "result_assignment", 100))
	if show_plan:
		fields.append((
			"planned_end_date", _("Planned end", context="Dinext.ProjectScope.Dates"), "plan_date", date_width
		))
	fields.append(("end_date", _("Actual / expected end", context="Dinext.ProjectScope.Dates"), "date", date_width))
	return [
		{"fieldname": field, "label": label, "kind": kind, "width": width}
		for field, label, kind, width in fields
	]


def _values(row: ResultRow) -> ResultRow:
	end = row.get("actual_end_date") or row.get("expected_end_date")
	return {
		**{key: value for key, value in row.items() if key not in {"children", "structure_slot", "slot_label"}},
		"end_date": getdate(end) if end else None,
	}


def build(
	rows: list[ResultRow], show_plan: bool, *, show_baseline: bool = False
) -> tuple[list[ResultMatrixColumn], list[ResultRow]]:
	groups: dict[str, dict[str, ResultElementGroup]] = defaultdict(dict)
	transposed = []

	def collect(children, parent, values):
		slots = [child for child in children if child.get("document") and "structure_slot" in child]
		for child in sorted(slots, key=lambda item: item["structure_slot"]["position"]):
			slot = child["structure_slot"]
			name = slot["name"]
			key = f"{parent}/{quote(name, safe='')}:{slot['occurrence']}"
			if key not in groups[parent]:
				label = _(name, context="Project Deliverable Type Element") if name else _("Structure element")
				groups[parent][key] = {"id": key, "label": label}
			values[key] = _values(child)
			collect(child.get("children", ()), key, values)

	for row in rows:
		elements = {}
		collect(row.get("children", ()), "", elements)
		transposed.append({**_values(row), "elements": elements})

	metrics = _metrics(show_plan, show_baseline)
	columns: list[ResultMatrixColumn] = [
		{"fieldname": "label", "label": _("Deliverable"), "kind": "label", "width": 285, "pinned": "left"},
		metrics[0],
		{"fieldname": "category", "label": _("Category"), "kind": None, "width": 150},
		*metrics[1:],
	]

	def add_columns(parent, path):
		for group in groups.get(parent, {}).values():
			group_path = [*path, group]
			key = group["id"]
			columns.extend({**column, "group_path": group_path, "element_id": key} for column in metrics)
			add_columns(key, group_path)

	add_columns("", [])
	return columns, transposed
