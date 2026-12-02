frappe.query_reports["Requirement Traceability Matrix"] = {
	filters: [
		{
			fieldname: "project",
			label: __("Project"),
			fieldtype: "Link",
			options: "Project",
			only_select: true,
			reqd: 1,
		},
		{
			fieldname: "requirement",
			label: __("Project Requirement"),
			fieldtype: "Link",
			options: "Project Requirement",
			only_select: true,
			get_query: () => ({
				query: "dinext_project_scope.access.project_target_query",
				filters: {
					project: frappe.query_report.get_filter_value("project"),
					current_scope: 1,
				},
			}),
		},
		{
			fieldname: "specification",
			label: __("Specification"),
			fieldtype: "Link",
			options: "Project Requirement Specification",
			only_select: true,
			get_query: () => ({
				query: "dinext_project_scope.access.project_target_query",
				filters: { project: frappe.query_report.get_filter_value("project") },
			}),
		},
		{
			fieldname: "kind",
			label: __("Requirement category"),
			fieldtype: "Link",
			options: "Requirement Kind",
			only_select: true,
		},
		...[
			["author", __("Author"), __("Author type"), "Contact"],
			["responsible", __("Responsible"), __("Responsible type"), "User"],
		].flatMap(([field, label, typeLabel, defaultType]) => {
			const typeField = `${field}_type`;
			return [
				{
					fieldname: typeField,
					label: typeLabel,
					fieldtype: "Select",
					options: ["", "User", "Contact"].map((value) => ({
						value,
						label: value ? __(value) : typeLabel,
					})),
					on_change(report) {
						const participant = report.get_filter(field);
						participant.awesomplete?.close();
						participant.set_input("");
						if (!report._no_refresh) report.refresh(true);
					},
				},
				{
					fieldname: field,
					label,
					fieldtype: "Dynamic Link",
					options: typeField,
					only_select: true,
					// The project-scoped search already validates report filter choices.
					ignore_link_validation: true,
					get_options: () =>
						frappe.query_report.get_filter_value(typeField) || defaultType,
					get_query: () => ({
						query: "dinext_project_scope.analytics.reports.reference_query",
						filters: {
							project: frappe.query_report.get_filter_value("project"),
							context: "requirement",
							participant_field: field,
						},
					}),
				},
			];
		}),
		{
			fieldname: "priority",
			label: __("Priority"),
			fieldtype: "Select",
			options: ["", "Low", "Medium", "High", "Critical"].map((value) => ({
				value,
				label: value ? __(value) : "",
			})),
		},
		{
			fieldname: "requirement_importance",
			label: __("Importance"),
			fieldtype: "Select",
			options: ["", "Must Have", "Should Have", "Nice to Have"].map((value) => ({
				value,
				label: value ? __(value) : "",
			})),
		},
		{
			fieldname: "status",
			label: __("Status"),
			fieldtype: "Select",
			options: ["", "New", "Approved", "In Progress", "Done", "Cancelled"].map((value) => ({
				value,
				label: value ? __(value, null, "Project Requirement") : "",
			})),
		},
		{
			fieldname: "coverage",
			label: __("Coverage check"),
			fieldtype: "Select",
			options: [
				{ value: "", label: __("All requirements") },
				{ value: "without_active_results", label: __("Without active deliverables") },
				{
					value: "results_completed",
					label: __("Completed deliverables, open requirement"),
				},
				{
					value: "open_results",
					label: __("Done requirement, unfinished deliverables"),
				},
			],
		},
		{
			fieldname: "without_results",
			label: __("Without deliverables"),
			fieldtype: "Check",
		},
		{ fieldname: "kind_missing", label: __("Without category"), fieldtype: "Check" },
		{ fieldname: "status_missing", label: __("Without status"), fieldtype: "Check" },
	],
	onload(report) {
		return frappe
			.require([
				"/assets/dinext_project_scope/js/scope_analytics.js",
				"/assets/dinext_project_scope/js/scope_analytics_reports.js",
			])
			.then(() => window.DinextScopeReports.bind(report));
	},
};
