"""Optional navigation cards for the widget catalog."""

from frappe import _


def provide():
	return {
		"presets": {
			"dinext_project_scope.project_scope": {
				"title": _("Project Scope"),
				"app": "dinext_project_scope",
				"definition": {
					"kind": "navigation",
					"target_type": "DocType",
					"target": "Project Scope",
					"title": _("Project Scope"),
					"description": _(
						"Defines project boundaries through scope items, types, descriptions, and linked records."
					),
					"icon": "list",
				},
			},
			"dinext_project_scope.project_deliverable": {
				"title": _("Project Deliverable"),
				"app": "dinext_project_scope",
				"definition": {
					"kind": "navigation",
					"target_type": "DocType",
					"target": "Project Deliverable",
					"title": _("Project Deliverable"),
					"description": _(
						"Tracks deliverables by type, category, status, progress, related scope, requirements, and responsible parties."
					),
					"icon": "file",
				},
			},
			"dinext_project_scope.project_change_request": {
				"title": _("Project Change Request"),
				"app": "dinext_project_scope",
				"definition": {
					"kind": "navigation",
					"target_type": "DocType",
					"target": "Project Change Request",
					"title": _("Project Change Request"),
					"description": _(
						"Manages submittable change requests with initiator, justification, alternatives, and linked project objects."
					),
					"icon": "change",
				},
			},
		},
	}
