"""Isolated documents for the Project Scope Workflow diagram and pending widget."""

from secrets import token_urlsafe

import frappe
from dinext_common.tests.ui_test_helpers import _delete_tasks_for
from frappe.share import add as share
from frappe.tests.ui_test_helpers import whitelist_for_tests
from frappe.utils.password import update_password

from dinext_project_scope.tests.project_fixture import make_project, project_user_roles
from dinext_project_scope.tests.requirement_ui_test_helpers import _prefix


def _identity(run_id):
	_prefix(run_id)
	return f"Cypress Workflow optionality {run_id}", f"CYPRESS-SCOPE-WF-{run_id}"


def _email(run_id, role):
	return f"scope-wf-{run_id}-{role}@example.test"


@whitelist_for_tests(methods=["POST"])
def create_fixture(run_id: str) -> dict:
	label, project_name = _identity(run_id)
	project = make_project(label, project_name)
	password = f"Qa9!{token_urlsafe(18)}"
	actors = {}
	for role in ("author", "reviewer"):
		user = frappe.get_doc(
			doctype="User",
			email=_email(run_id, role),
			first_name=f"{label} {role}",
			user_type="System User",
			language="en",
			send_welcome_email=0,
			roles=project_user_roles(),
		).insert()
		actors[role] = user.name
		update_password(user.name, password)
		project.append("users", {"user": user.name, "welcome_email_sent": 1})
	project.save()

	contact = frappe.get_doc(doctype="Contact", first_name=label).insert()
	kind = frappe.get_doc(doctype="Requirement Kind", enabled=1).insert(set_name=label)
	category = frappe.get_doc(doctype="Project Deliverable Category", enabled=1).insert(set_name=label)
	result_type = frappe.get_doc(doctype="Project Deliverable Type", enabled=1).insert(set_name=label)
	for user in actors.values():
		share("Project", project.name, user=user, write=1)
		share("Contact", contact.name, user=user, read=1)

	deliverable = frappe.get_doc(
		doctype="Project Deliverable",
		project=project.name,
		title=f"{label} deliverable",
		deliverable_type=result_type.name,
		category=category.name,
	).insert()
	frappe.set_user(actors["author"])
	try:
		requirements = {
			scenario: frappe.get_doc(
				doctype="Project Requirement",
				project=project.name,
				requirement_title=f"{label} {scenario}",
				author=contact.name,
				responsible=actors["reviewer"],
				kind=kind.name,
				requirement_importance="Must Have",
			)
			.insert()
			.name
			for scenario in ("diagram", "widget")
		}
	finally:
		frappe.set_user("Administrator")
	return dict(
		label=label,
		actors=actors,
		password=password,
		deliverable=deliverable.name,
		requirements=requirements,
	)


@whitelist_for_tests(methods=["POST"])
def remove_fixture(run_id: str) -> None:
	label, project = _identity(run_id)
	for doctype in ("Project Requirement", "Project Deliverable"):
		names = frappe.get_all(doctype, filters={"project": project}, pluck="name")
		for name in names:
			for approval in frappe.get_all(
				"Project Scope Approval",
				filters={"reference_doctype": doctype, "reference_name": name},
				pluck="name",
			):
				frappe.delete_doc("Project Scope Approval", approval, force=True, delete_permanently=True)
			frappe.delete_doc(doctype, name, force=True, delete_permanently=True)
		if names:
			previous = frappe.flags.get("in_workflow_task_retention")
			try:
				_delete_tasks_for(doctype, names)
			finally:
				frappe.flags.in_workflow_task_retention = previous
			for service_doctype in ("Workflow Document Context", "Workflow Process"):
				frappe.db.delete(
					service_doctype, {"reference_doctype": doctype, "reference_name": ("in", names)}
				)
	frappe.delete_doc("Project", project, force=True, delete_permanently=True)
	for doctype in ("Project Deliverable Type", "Project Deliverable Category", "Requirement Kind"):
		frappe.delete_doc(doctype, label, force=True, delete_permanently=True)
	for doctype, field in (("Contact", "first_name"), ("Project Type", "project_type")):
		if name := frappe.db.get_value(doctype, {field: label}):
			frappe.delete_doc(doctype, name, force=True, delete_permanently=True)
	for role in ("author", "reviewer"):
		frappe.delete_doc("User", _email(run_id, role), force=True, delete_permanently=True)
