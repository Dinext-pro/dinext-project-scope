const diagram = ".dinext-workflow-diagram-dialog:visible";
const pending = ".form-message.dinext-pending-approvers:visible";
const actions = ".page-container:visible .actions-btn-group";
const requirement = "project-requirement";
const workflowTimeout = 120000;
const fixtureApi = "dinext_project_scope.tests.workflow_optionality_ui_test_helpers";
const runId = Array.from(crypto.getRandomValues(new Uint8Array(8)), (part) =>
	part.toString(16).padStart(2, "0")
).join("");

function formState(name, state, options = {}) {
	cy.window(options).should((win) => {
		expect(win.cur_frm?.doc?.name, "open document").to.equal(name);
		expect(win.cur_frm.doc.workflow_state, "workflow state").to.equal(state);
		expect(win.cur_frm.page.wrapper[0].inert, "workflow UI lock").to.equal(false);
	});
}

function openForm(doctype, name, state) {
	cy.openDesk(`/app/${doctype}/${encodeURIComponent(name)}`);
	formState(name, state);
}

function requirementApprovalRendered(state) {
	cy.contains(
		".page-container:visible .requirement-form-status",
		`Content approval · ${state}`,
		{
			timeout: workflowTimeout,
		}
	).should("be.visible");
}

function openRequirement(name, state, approvalStatus = state) {
	openForm(requirement, name, state);
	requirementApprovalRendered(approvalStatus);
}

function menuAction(label) {
	const menu = `${actions} .dropdown-menu`;
	cy.contains(`${menu} a`, label).should("exist");
	cy.window().then({ timeout: workflowTimeout }, (win) => win.frappe.after_ajax());
	cy.scrollTo("top", { ensureScrollable: false });
	cy.contains(`${menu} a`, label)
		.closest(".actions-btn-group")
		.children("button:visible")
		.click({ scrollBehavior: false });
	return cy.contains(`${menu}:visible a`, label);
}

function applyRequirementWorkflow(name, action, state, { comment, approvalStatus = state } = {}) {
	menuAction(action).click();
	if (comment) {
		cy.get(".modal:visible").within(() => {
			cy.get('[data-fieldname="comment"] textarea').type(comment).blur();
			cy.get(".modal-footer .btn-primary").should("not.be.disabled").click();
		});
	}
	cy.wait("@scopeWorkflowAction", { responseTimeout: workflowTimeout })
		.its("response.statusCode")
		.should("eq", 200);
	formState(name, state, { timeout: workflowTimeout });
	cy.get("#freeze", { timeout: workflowTimeout }).should("not.exist");
	requirementApprovalRendered(approvalStatus);
}

function diagramState(state) {
	return cy.get(`${diagram} .dinext-diagram-node[data-state="${state}"]`);
}

function closeDiagram() {
	cy.get(diagram)
		.should(([modal]) => {
			const activeDialog = modal.ownerDocument.defaultView.cur_dialog;
			expect(activeDialog?.$wrapper?.[0], "shown Workflow diagram").to.equal(modal);
			const animations = modal.getAnimations({ subtree: true });
			expect(animations.some((animation) => animation.playState === "running")).to.equal(
				false
			);
		})
		.find(".btn-modal-close")
		.click({ scrollBehavior: false });
	cy.get(diagram).should("not.exist");
}

describe("Project Scope workflow optionality", () => {
	let fixture;

	function administerFixture(method) {
		cy.login();
		cy.openDesk();
		return cy.call(`${fixtureApi}.${method}`, { run_id: runId }, { timeout: 120000 });
	}

	before(() => {
		administerFixture("create_fixture")
			.its("body.message")
			.then((data) => {
				fixture = data;
			});
	});
	beforeEach(() => {
		cy.intercept("POST", "**/api/method/frappe.model.workflow.apply_workflow").as(
			"scopeWorkflowAction"
		);
	});
	after(() => administerFixture("remove_fixture"));

	function signIn(role) {
		cy.login(fixture.actors[role], fixture.password);
	}

	function rejectRequirement(name) {
		signIn("author");
		openRequirement(name, "Draft");
		applyRequirementWorkflow(name, "Submit for Review", "In Review");

		signIn("reviewer");
		openRequirement(name, "In Review");
		applyRequirementWorkflow(name, "Reject", "Rejected", {
			comment: "Clarify the acceptance criteria.",
		});
	}

	it("shows mandatory work and hides the unreached cancellation on an unstarted deliverable", () => {
		signIn("author");
		openForm("project-deliverable", fixture.deliverable, "Not Started");
		cy.get(`${pending} .dinext-workflow-help`).click();
		diagramState("Not Started").should("be.visible").and("have.attr", "data-current", "true");
		diagramState("In Progress").should("be.visible").and("have.attr", "data-visited", "false");
		diagramState("Cancelled").should("not.exist");
	});

	it("shows an optional rejection when it is current and after returning to draft", () => {
		const name = fixture.requirements.diagram;
		signIn("reviewer");
		openRequirement(name, "Draft");
		cy.get(`${pending} .dinext-workflow-help`).click();
		diagramState("Draft").should("be.visible").and("have.attr", "data-current", "true");
		diagramState("Rejected").should("not.exist");
		closeDiagram();

		rejectRequirement(name);
		signIn("author");
		openRequirement(name, "Rejected");
		cy.contains(`${actions} .dropdown-menu a`, "Return to Draft").should("exist");
		menuAction("Help").click();
		diagramState("Rejected").should("be.visible").and("have.attr", "data-current", "true");
		closeDiagram();

		applyRequirementWorkflow(name, "Return to Draft", "Draft", { approvalStatus: "Rejected" });

		signIn("reviewer");
		openRequirement(name, "Draft", "Rejected");
		cy.get(`${pending} .dinext-workflow-help`).click();
		diagramState("Draft").should("be.visible").and("have.attr", "data-current", "true");
		diagramState("Rejected").should("be.visible").and("have.attr", "data-visited", "true");
	});

	it("omits an open assignment with only an optional target from expected actions", () => {
		const name = fixture.requirements.widget;
		signIn("reviewer");
		openRequirement(name, "Draft");
		cy.get(pending).should("contain.text", `${fixture.label} author`);

		rejectRequirement(name);
		cy.call("dinext_common.workflow_approval.api.get_form_approval_banner", {
			doctype: "Project Requirement",
			name,
		})
			.its("body.message")
			.should((banner) => {
				expect(banner.round_status).to.equal("Open");
				expect(banner.pending_approvers).to.deep.equal([]);
			});
		cy.get(pending).should("not.exist");

		signIn("author");
		openRequirement(name, "Rejected");
		menuAction("Return to Draft").should("be.visible");
	});
});
