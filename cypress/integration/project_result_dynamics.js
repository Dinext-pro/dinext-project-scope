import {
	chart as barChart,
	clickChartPoint,
	exact,
	rowLink,
	useReportFixture,
} from "../support/scope_reports";

const host = '[data-fieldname="custom_scope_results_html"]';
const widget = ".dinext-scope-dynamics";
const topCharts = host + " .dinext-scope-charts";
const treemap = topCharts + " .dinext-scope-chart--treemap";
const toggle = 'button[title="Result dynamics"]';
const scopeWidget = ".dinext-scope-result-scope-filters";
const scopeToggle = 'button[title="Filter results by scope"]';
const seriesApi =
	"**/api/method/dinext_project_scope.analytics.dynamics.project_result_dynamics?*";
const treeApi = "**/api/method/dinext_project_scope.analytics.data.project_results?*";
const transpose = host + ' button[title="Transpose results"]';

function openResults(project) {
	cy.visit("/app/project/" + project);
	cy.get('button[data-fieldname="custom_результаты"]').click();
	cy.get(host).should("be.visible");
}

function chart(group) {
	if (group === "responsible") return cy.get(treemap);
	return cy.get(widget + " [data-dynamics-group=" + group + "] .dinext-scope-dynamics-chart");
}

function withChart(group, assertion) {
	return chart(group).should(([element]) => {
		const instance = element.ownerDocument.defaultView.echarts.getInstanceByDom(element);
		expect(instance, "mounted ECharts").to.exist;
		assertion(instance, instance.getOption());
	});
}

function changeDate(field, date) {
	return cy.window().then(({ frappe }) =>
		cy
			.get(host + " input[data-fieldname=" + field + "]")
			.invoke("val", frappe.datetime.str_to_user(date))
			.trigger("change")
	);
}

function clickTreemapTile(value) {
	withChart("responsible", (_instance, option) => {
		expect(option.series[0].type).to.eq("treemap");
	}).then(([element]) => {
		const instance = element.ownerDocument.defaultView.echarts.getInstanceByDom(element);
		const series = instance.getModel().getSeriesByIndex(0);
		const tile = series.getData().tree.root.children.find((item) => item.getId() === value);
		expect(tile, "treemap tile").to.exist;
		const { x, y, width, height } = tile.getLayout();
		const offset = series.layoutInfo;
		const canvas = element.querySelector("canvas");
		canvas.scrollIntoView({ block: "center", inline: "nearest", behavior: "instant" });
		cy.wrap(canvas).click(
			Math.round(offset.x + x + width / 2),
			Math.round(offset.y + y + height / 2),
			{
				scrollBehavior: false,
			}
		);
	});
}

function clickScopeItem(type, value) {
	clickChartPoint(exact(type), (instance) => {
		const option = instance.getOption();
		const index = option.xAxis[0].data.indexOf(value);
		expect(index, "scope item on the axis").to.be.at.least(0);
		const data = instance.getModel().getSeriesByIndex(0).getData();
		const { x, y, width, height } = data.getItemLayout(index);
		return [x + width / 2, y + height / 2];
	});
}

function assertScopeBars(type, expected) {
	barChart(exact(type)).should(([element]) => {
		const chart = element.ownerDocument.defaultView.echarts.getInstanceByDom(element);
		const option = chart.getOption();
		expect(option.series[0].type).to.eq("bar");
		expect(option.xAxis[0].type).to.eq("category");
		expect(option.yAxis[0].type).to.eq("value");
		expect(option.series[0].label.position).to.eq("top");
		expect(option.series[0].data.map(({ name, value }) => [name, value])).to.deep.eq(expected);
	});
}

function assertScopeChartLayout(count) {
	cy.get(scopeWidget).should(([widget]) => {
		const charts = [...widget.querySelectorAll(".dinext-scope-chart")];
		expect(charts).to.have.length(count);
		expect(widget.scrollWidth, "all type charts fit without scrolling").to.be.at.most(
			widget.clientWidth + 1
		);
		const colors = charts.map((chart) => {
			const instance = chart.ownerDocument.defaultView.echarts.getInstanceByDom(chart);
			expect(instance, "visible type chart").to.exist;
			return instance.getOption().color[0];
		});
		expect(new Set(colors).size, "a distinct color for each type").to.eq(count);
	});
}

function simulateFullscreen() {
	// A scripted Cypress click cannot grant browser activation for requestFullscreen.
	cy.window().then((view) => {
		const { document } = view;
		let element = null;
		Object.defineProperty(document, "fullscreenElement", {
			configurable: true,
			get: () => element,
		});
		cy.stub(view.Element.prototype, "requestFullscreen").callsFake(function () {
			element = this;
			document.dispatchEvent(new view.Event("fullscreenchange"));
			return Promise.resolve();
		});
		cy.stub(document, "exitFullscreen").callsFake(() => {
			element = null;
			document.dispatchEvent(new view.Event("fullscreenchange"));
			return Promise.resolve();
		});
	});
}

describe("Project result dynamics", () => {
	const fixture = useReportFixture({ weekly_history: 1 });

	it("filters transposed root rows and charts together in fullscreen", () => {
		cy.viewport(1650, 820);
		cy.login(fixture.actor, fixture.password);
		cy.intercept("GET", treeApi).as("tree");
		cy.intercept("GET", seriesApi).as("dynamics");
		openResults(fixture.project);
		cy.wait("@tree");
		rowLink(fixture.title + " shared component").should("exist");
		simulateFullscreen();
		cy.get(host + ' button[title="Fullscreen"]').scrollIntoView().click();
		cy.document().then((doc) => {
			Object.assign(doc.fullscreenElement.style, { position: "fixed", inset: "0", zIndex: "1100" });
		});
		cy.get(transpose).should("have.attr", "aria-pressed", "false").click();
		cy.wait("@tree").then(({ response }) => {
			const { matrix_columns, rows } = response.body.message;
			expect(rows.map(({ label }) => label)).to.have.members([
				fixture.title + " result",
				fixture.title + " peer",
			]);
			const groups = matrix_columns
				.filter(({ fieldname }) => fieldname === "status")
				.map(({ group_path = [] }) => group_path.map(({ label }) => label));
			expect(groups).to.deep.include(["Shared work", "Work task"]);
		});
		cy.get(transpose).should("have.attr", "aria-pressed", "true");
		cy.get(host + " .dinext-table-tree-toggle").should("not.exist");
		rowLink(fixture.title + " shared component").should("not.exist");
		cy.get(host + ' [col-id="status"] .dinext-scope-badge').should("exist");
		cy.get(host + ' [col-id="assignment"] .avatar').should("exist");
		cy.get(host + " .ag-header-viewport .ag-header-cell").should(($headers) => {
			const widths = new Map(
				[...$headers].map((header) => [
					header.getAttribute("col-id"),
					header.getBoundingClientRect().width,
				])
			);
			for (const [field, oldWidth] of [
				["status", 145],
				["progress", 116],
				["assignment", 138],
				["end_date", 145],
			]) {
				expect(widths.get(field), field).to.be.lessThan(oldWidth);
			}
		});
		const scrollbar = host + " .ag-body-horizontal-scroll-viewport";
		cy.get(scrollbar).scrollTo("right", { ensureScrollable: false });
		cy.get(host).contains(".ag-header-group-text", exact("Shared work")).should("be.visible");
		cy.get(host).contains(".ag-header-group-text", exact("Work task")).should("be.visible");
		cy.get(host + ' .ag-pinned-left-cols-container [col-id="label"]').should("have.length", 2);
		cy.get(scrollbar).scrollTo("left", { ensureScrollable: false });
		changeDate("reporting_date", fixture.reporting_date);
		cy.wait("@tree").its("request.query.reporting_date").should("eq", fixture.reporting_date);
		cy.get(host + ' .ag-cell[col-id="progress"] .progress[role="progressbar"][aria-valuenow="54"]')
			.should("be.visible")
			.find(".progress-bar")
			.should("exist");

		const category = host + ' .dinext-scope-charts select[data-fieldname="category"]';
		cy.get(category).select(fixture.title);
		cy.wait("@tree").its("response.body.message").should(({ rows, matrix_columns, scope_groups }) => {
			expect(rows).to.have.length(2);
			expect(rows.every((row) => row.category === fixture.title && !row.context_only)).to.eq(true);
			expect(matrix_columns.some(({ group_path }) => group_path?.length === 2)).to.eq(true);
			const counts = new Map(scope_groups.flatMap(({ items }) => items.map(({ name, count }) => [name, count])));
			expect(counts.get(fixture.scope)).to.eq(2);
			expect(counts.get(fixture.rollout_scope)).to.eq(1);
		});
		cy.get(host + " .dinext-scope-donut-count").should(($counts) => {
			expect([...$counts].map((node) => node.textContent)).to.deep.eq(["2", "2", "2"]);
		});
		cy.get(category).find("option").should(($options) => {
			expect([...$options].map((option) => option.value)).not.to.include(fixture.title + " secondary");
		});
		cy.get(host + " " + toggle).click();
		cy.wait("@dynamics").then(({ request, response }) => {
			expect(request.query.transposed).to.eq("1");
			expect(response.body.message.category.count).to.eq(2);
		});
		cy.get(host + " .dinext-table--fullscreen").should("exist");

		cy.get(transpose).click();
		cy.wait("@tree");
		cy.wait("@dynamics");
		cy.get(category).select(fixture.title + " secondary");
		cy.wait("@tree").its("response.body.message.rows").should((rows) => {
			expect(rows).to.have.length(2);
			expect(rows.every(({ context_only }) => context_only)).to.eq(true);
		});
		cy.wait("@dynamics").its("response.body.message.category.count").should("eq", 1);
		cy.get(transpose).click();
		cy.wait("@tree").its("response.body.message").should(({ rows, counts, responsible }) => {
			expect(rows).to.be.empty;
			expect(counts.category).to.be.empty;
			expect(responsible.items).to.be.empty;
		});
		cy.wait("@dynamics").its("response.body.message.category.count").should("eq", 0);
		cy.get(category).should("have.value", fixture.title + " secondary");
		cy.get(host + " .dinext-scope-donut-count").should(($counts) => {
			expect([...$counts].map((node) => node.textContent)).to.deep.eq(["0", "0", "0"]);
		});
		cy.get(host + " .dinext-table--fullscreen").should("exist");
		cy.get(transpose).click();
		cy.wait("@tree");
		cy.wait("@dynamics");
		cy.get(transpose).should("have.attr", "aria-pressed", "false");
		cy.get(host + " .dinext-table--fullscreen").should("exist");
		rowLink(fixture.title + " shared component").should("exist");
	});

	it("collapses structure groups to actual progress in fullscreen", () => {
		cy.viewport(1650, 820);
		cy.login(fixture.actor, fixture.password);
		cy.intercept("GET", treeApi).as("tree");
		openResults(fixture.project);
		cy.wait("@tree");
		simulateFullscreen();
		cy.get(host + ' button[title="Fullscreen"]').scrollIntoView().click();
		cy.document().then((doc) => {
			Object.assign(doc.fullscreenElement.style, { position: "fixed", inset: "0", zIndex: "1100" });
		});
		cy.get(transpose).click();
		cy.wait("@tree");
		cy.get(host + ' input[data-fieldname="show_plan"]').check();
		cy.wait("@tree");

		const parent = "/Shared%20work:1";
		const child = parent + "/Work%20task:1";
		const scrollbar = host + " .ag-body-horizontal-scroll-viewport";
		const category = host + ' .dinext-scope-charts select[data-fieldname="category"]';
		const scrollRight = () => cy.get(scrollbar).scrollTo("right", { ensureScrollable: false });
		const group = (label) =>
			cy.get(host).contains(".ag-header-group-text", exact(label)).closest(".ag-header-group-cell");
		const assertCollapsed = (element) => {
			cy.get(host + ' .ag-header-cell[col-id^="' + element + '/"]').should(($columns) => {
				expect([...$columns].map((column) => column.getAttribute("col-id"))).to.deep.eq([
					element + "/progress",
				]);
			});
			cy.get(host + ' .ag-cell[col-id="' + element + '/progress"] .progress[role="progressbar"]')
				.should("be.visible");
		};

		scrollRight();
		group("Work task").find(".ag-header-expand-icon-expanded").click();
		scrollRight();
		assertCollapsed(child);

		group("Shared work").find(".ag-header-expand-icon-expanded").click();
		scrollRight();
		assertCollapsed(parent);
		cy.get(host + ' .ag-header-cell[col-id="planned_progress"]').should("exist");

		cy.get(transpose).click();
		cy.wait("@tree");
		cy.get(category).select(fixture.title + " secondary");
		cy.wait("@tree");
		cy.get(transpose).click();
		cy.wait("@tree");
		cy.get(host + " .ag-header-group-text").should("not.exist");
		cy.get(category).select("");
		cy.wait("@tree");
		scrollRight();
		assertCollapsed(parent);
		group("Shared work").find(".ag-header-expand-icon-collapsed").click();
		scrollRight();
		assertCollapsed(child);
		group("Work task").find(".ag-header-expand-icon-collapsed").click();
		scrollRight();
		cy.get(host + ' .ag-header-cell[col-id="' + child + '/planned_progress"]').should("be.visible");
		cy.get(host + ' .ag-header-cell[col-id="' + child + '/end_date"]').should("be.visible");
		cy.get(host + " .dinext-table--fullscreen").should("exist");
	});

	it("shows and exports planned dates and progress only with Plan in either layout", () => {
		cy.login(fixture.actor, fixture.password);
		cy.intercept("GET", treeApi).as("tree");
		cy.intercept(
			"GET",
			"**/api/method/dinext_project_scope.analytics.export.download_project_results?*"
		).as("resultsExcel");
		openResults(fixture.project);
		cy.wait("@tree");
		const plan = host + ' input[data-fieldname="show_plan"]';
		const plannedEnd = host + ' .ag-header-cell[col-id="planned_end_date"]';
		const horizontal = host + " .ag-body-horizontal-scroll-viewport";
		const download = (transposed, showPlan) => {
			cy.get(host + ' button[title="Export XLSX"]').click();
			cy.wait("@resultsExcel").then(({ request, response }) => {
				expect(request.query.transposed || "0").to.eq(transposed ? "1" : "0");
				expect(request.query.show_plan).to.eq(showPlan ? "1" : "0");
				expect(response.statusCode).to.eq(200);
				const suffix = transposed ? "-transposed" : "";
				expect(response.headers["content-disposition"]).to.contain(`project-results${suffix}.xlsx`);
			});
		};
		cy.get(plan).should("not.be.checked").check();
		cy.wait("@tree");
		cy.get(horizontal).scrollTo("right");
		cy.get(plannedEnd).should("be.visible");
		download(false, true);
		cy.get(plan).uncheck();
		cy.wait("@tree");
		cy.get(horizontal).scrollTo("right");
		cy.get(plannedEnd).should("not.exist");
		download(false, false);

		cy.get(transpose).click();
		cy.wait("@tree").its("response.body.message.matrix_columns").should((columns) => {
			const planned = columns.filter(({ fieldname }) => fieldname.startsWith("planned_"));
			expect(planned).to.be.empty;
		});
		download(true, false);
		cy.get(plan).check();
		cy.wait("@tree").its("response.body.message.matrix_columns").should((columns) => {
			expect(columns.filter(({ fieldname }) => fieldname === "planned_end_date")).to.have.length(3);
			expect(columns.filter(({ fieldname }) => fieldname === "planned_progress")).to.have.length(3);
		});
		cy.get(host + ' .ag-cell[col-id="planned_progress"] .progress[role="progressbar"]').should("exist");
		download(true, true);
		cy.readFile(Cypress.config("downloadsFolder") + "/project-results-transposed.xlsx", null).should(
			(workbook) => expect(workbook.slice(0, 2).toString()).to.eq("PK")
		);
	});

	it("compares the reporting and baseline dates in transposed result and work columns", () => {
		cy.viewport(1650, 820);
		cy.login(fixture.actor, fixture.password);
		cy.intercept("GET", treeApi).as("tree");
		cy.intercept(
			"GET",
			"**/api/method/dinext_project_scope.analytics.export.download_project_results?*"
		).as("resultsExcel");
		openResults(fixture.project);
		cy.wait("@tree");
		simulateFullscreen();
		cy.get(host + ' button[title="Fullscreen"]').scrollIntoView().click();
		cy.document().then((doc) => {
			Object.assign(doc.fullscreenElement.style, { position: "fixed", inset: "0", zIndex: "1100" });
		});
		cy.get(transpose).click();
		cy.wait("@tree");
		changeDate("reporting_date", fixture.reporting_date);
		cy.wait("@tree");
		changeDate("baseline_date", fixture.baseline_date);

		const group = "/Shared%20work:1";
		const task = group + "/Work%20task:1";
		const cell = (field) => host + ' .ag-cell[col-id="' + field + '"]';
		const progress = (field, value) =>
			cy.get(cell(field) + ' .progress[role="progressbar"][aria-valuenow="' + value + '"]');
		const delta = (field, direction) =>
			cy.get(cell(field) + ' .dinext-scope-result-delta[data-direction="' + direction + '"]');
		const horizontal = host + " .ag-body-horizontal-scroll-viewport";

		cy.wait("@tree").then(({ request, response }) => {
			expect(request.query.reporting_date).to.eq(fixture.reporting_date);
			expect(request.query.baseline_date).to.eq(fixture.baseline_date);
			const { matrix_columns, rows } = response.body.message;
			const comparison = ["baseline_progress", "baseline_delta", "progress"];
			for (const element of [undefined, group, task]) {
				expect(
					matrix_columns
						.filter(({ element_id, fieldname }) =>
							element_id === element && comparison.includes(fieldname)
						)
						.map(({ fieldname }) => fieldname)
				).to.deep.eq(comparison);
			}
			const peer = rows.find(({ label }) => label === fixture.title + " peer");
			expect(peer).to.include({ baseline_progress: 20, progress: 54, baseline_delta: 34 });
		});
		progress("baseline_progress", 20).should("be.visible");
		progress("progress", 54).should("be.visible");
		delta("baseline_delta", "up").should("contain.text", "34 pp");
		cy.get(horizontal).scrollTo("right", { ensureScrollable: false });
		progress(group + "/baseline_progress", 40).should("be.visible");
		progress(group + "/progress", 40).should("be.visible");
		delta(group + "/baseline_delta", "flat").should("contain.text", "0 pp");
		cy.get(host + ' .ag-header-cell[col-id="' + task + '/baseline_delta"]').should("be.visible");

		cy.get(host + ' button[title="Export XLSX"]').click();
		cy.wait("@resultsExcel").then(({ request, response }) => {
			expect(request.query).to.include({
				reporting_date: fixture.reporting_date,
				baseline_date: fixture.baseline_date,
				transposed: "1",
			});
			expect(response.statusCode).to.eq(200);
		});
		cy.get(host + ' input[data-fieldname="baseline_date"]').invoke("val", "").trigger("change");
		cy.wait("@tree").its("response.body.message.matrix_columns").should((columns) => {
			expect(columns.some(({ fieldname }) => fieldname.startsWith("baseline_"))).to.eq(false);
		});
		cy.get(host + ' .ag-header-cell[col-id$="baseline_progress"]').should("not.exist");
		cy.get(host + " .dinext-table--fullscreen").should("exist");
	});

	it("shows all four filters and applies a treemap tile without loading dynamics", () => {
		cy.login(fixture.actor, fixture.password);
		cy.intercept("GET", treeApi).as("tree");
		cy.intercept("GET", seriesApi).as("dynamics");
		openResults(fixture.project);
		cy.wait("@tree");
		cy.get(widget).should("not.be.visible");
		cy.get(topCharts)
			.children()
			.should(($cards) => {
				expect($cards).to.have.length(4);
				const top = $cards[0].getBoundingClientRect().top;
				for (const card of $cards) expect(card.getBoundingClientRect().top).to.eq(top);
			});
		withChart("responsible", (_instance, option) => {
			expect(option.series[0].type).to.eq("treemap");
			expect(option.toolbox || []).to.be.empty;
		});
		const participant = "Contact:" + fixture.contact;
		clickTreemapTile(participant);
		cy.wait("@tree").its("response.body.message.responsible.selected").should("eq", participant);
		rowLink(fixture.title + " shared component").should("be.visible");
		clickTreemapTile(participant);
		cy.wait("@tree").its("response.body.message.responsible.selected").should("eq", "");
		cy.get("@dynamics.all").should("have.length", 0);
	});

	it("opens one scope filter chart per type with linked result counts", () => {
		cy.login(fixture.actor, fixture.password);
		openResults(fixture.project);
		cy.get(scopeWidget).should("not.be.visible");
		cy.get(host + " " + scopeToggle)
			.should("have.attr", "aria-pressed", "false")
			.next()
			.should("have.attr", "title", "Result dynamics");
		cy.get(host + " " + scopeToggle).click();
		cy.get(host + " " + scopeToggle).should("have.attr", "aria-pressed", "true");
		cy.get(host + " " + scopeToggle + " svg use").should(([icon]) => {
			expect(icon.getAttribute("href") || icon.getAttribute("xlink:href")).to.eq(
				"#icon-group-by"
			);
			expect(icon.getBBox().width).to.be.greaterThan(0);
		});
		cy.get(scopeWidget)
			.should("be.visible")
			.prev()
			.should("have.class", "dinext-scope-charts");
		cy.get(scopeWidget).next().should("have.class", "dinext-scope-dynamics");
		cy.get(scopeWidget).find("select").should("not.exist");
		cy.get(scopeWidget).find(".dinext-scope-chart-card").should("have.length", 2);
		assertScopeChartLayout(2);
		assertScopeBars(fixture.title, [[fixture.title + " warehouse operations", 2]]);
		assertScopeBars(fixture.title + " secondary", [
			[fixture.title + " rollout locations", 2],
			[fixture.title + " training locations", 0],
		]);
	});

	it("combines scope filters across the results tree, charts, and Excel", () => {
		cy.login(fixture.actor, fixture.password);
		cy.intercept("GET", treeApi).as("tree");
		cy.intercept("GET", seriesApi).as("dynamics");
		cy.intercept(
			"GET",
			"**/api/method/dinext_project_scope.analytics.export.download_project_results?*"
		).as("resultsExcel");
		openResults(fixture.project);
		cy.wait("@tree");
		cy.get(host + " " + scopeToggle).click();
		cy.get(host + " " + toggle).click();
		cy.wait("@dynamics");
		clickScopeItem(fixture.title, fixture.scope);
		cy.wait("@tree").its("response.body.message.counts.category").should("have.length", 1);
		cy.wait("@dynamics").its("response.body.message.category.count").should("eq", 2);
		rowLink(fixture.title + " result").should("exist");
		rowLink(fixture.title + " peer").should("exist");
		rowLink(fixture.title + " shared component").should("not.exist");

		const filtered = [fixture.scope, fixture.rollout_scope];
		clickScopeItem(fixture.title + " secondary", fixture.rollout_scope);
		cy.wait("@tree").then(({ request, response }) => {
			expect(JSON.parse(request.query.filters).scope_items).to.deep.eq(filtered);
			expect(response.body.message.counts.status.map(({ count }) => count)).to.deep.eq([1]);
		});
		cy.wait("@dynamics").its("response.body.message.category.count").should("eq", 1);
		rowLink(fixture.title + " peer").should("not.exist");
		cy.get(host + " .dinext-scope-donut-count").should(($counts) => {
			expect([...$counts].map((node) => node.textContent)).to.deep.eq(["1", "1", "1"]);
		});
		cy.get(host + ' .dinext-scope-charts select[data-fieldname="category"]').select(
			fixture.title + " secondary"
		);
		cy.wait("@tree").its("response.body.message.rows").should("be.empty");
		cy.wait("@dynamics").its("response.body.message.category.count").should("eq", 0);
		cy.get(host + ' .dinext-scope-charts select[data-fieldname="category"]').select("");
		cy.wait("@tree");
		cy.wait("@dynamics");

		cy.get(host + ' button[title="Export XLSX"]').click();
		cy.wait("@resultsExcel").then(({ request, response }) => {
			expect(response.statusCode).to.eq(200);
			expect(JSON.parse(request.query.filters).scope_items).to.deep.eq(filtered);
		});
		cy.readFile(Cypress.config("downloadsFolder") + "/project-results.xlsx", null).should(
			(workbook) => expect(workbook.slice(0, 2).toString()).to.eq("PK")
		);
		clickScopeItem(fixture.title + " secondary", fixture.rollout_scope);
		cy.wait("@tree").then(({ request }) => {
			expect(JSON.parse(request.query.filters).scope_items).to.deep.eq([fixture.scope]);
		});
		cy.wait("@dynamics");
		rowLink(fixture.title + " peer").should("exist");
		cy.get(host + ' button[title="Clear filters"]').click();
		cy.wait("@tree").then(({ request }) => {
			expect(JSON.parse(request.query.filters)).not.to.have.property("scope_items");
		});
		rowLink(fixture.title + " shared component").should("exist");
	});

	it("keeps the selected scope when hiding and reopening its charts in fullscreen", () => {
		cy.viewport(800, 544);
		cy.intercept("GET", treeApi).as("tree");
		cy.intercept("GET", seriesApi).as("dynamics");
		openResults(fixture.project);
		cy.wait("@tree");
		simulateFullscreen();
		cy.get(host + ' button[title="Fullscreen"]').click();
		cy.get(host + " " + toggle).click();
		cy.wait("@dynamics");
		const viewport = host + " .dinext-table--fullscreen .ag-body-viewport";
		const assertFullscreenTable = () =>
			cy.get(viewport).should(([body]) => {
				const fullscreen = body.closest(".dinext-scope-results");
				expect(body.clientHeight, "visible tree viewport").to.be.at.least(35);
				expect(fullscreen.scrollHeight).to.be.at.most(fullscreen.clientHeight + 1);
			});
		cy.get(host + " " + scopeToggle).click();
		assertFullscreenTable();
		assertScopeChartLayout(2);
		clickScopeItem(fixture.title + " secondary", fixture.rollout_scope);
		cy.wait("@tree");
		cy.wait("@dynamics");
		rowLink(fixture.title + " shared component").should("exist");
		cy.get(host + " " + scopeToggle).click();
		cy.get(scopeWidget).should("not.be.visible");
		assertFullscreenTable();
		rowLink(fixture.title + " shared component").should("exist");
		cy.get(host + " " + scopeToggle).click();
		barChart(exact(fixture.title + " secondary")).should(([element]) => {
			const option = element.ownerDocument.defaultView.echarts
				.getInstanceByDom(element)
				.getOption();
			const [selected, unselected] = option.series[0].data;
			expect(selected.itemStyle.opacity).to.be.greaterThan(unselected.itemStyle.opacity);
			expect(selected.itemStyle.borderWidth).to.be.greaterThan(0);
		});
		cy.get(host + ' button[title="Exit fullscreen"]').should("be.visible");
	});

	it("updates linked result charts in place when another chart filters the results", () => {
		cy.login(fixture.actor, fixture.password);
		cy.intercept("GET", treeApi).as("tree");
		cy.intercept("GET", seriesApi).as("dynamics");
		openResults(fixture.project);
		cy.wait("@tree");
		simulateFullscreen();
		cy.get(host + ' button[title="Fullscreen"]').click();
		cy.get(host + " " + scopeToggle).click();
		cy.get(host + " " + toggle).click();
		cy.wait("@dynamics");

		const charts = () => cy.get(host + " .dinext-scope-chart");
		const currentChart = (element) =>
			element.ownerDocument.defaultView.echarts.getInstanceByDom(element);
		let initialCharts;
		charts()
			.should(($charts) => {
				expect($charts).to.have.length(8);
				for (const element of $charts) expect(currentChart(element)).to.exist;
			})
			.then(($charts) => {
				initialCharts = [...$charts].map((element) => ({
					instance: currentChart(element),
					canvas: element.querySelector("canvas"),
				}));
			});

		const assertChartsReused = () =>
			charts().should(($charts) => {
				expect($charts).to.have.length(initialCharts.length);
				[...$charts].forEach((element, index) => {
					expect(currentChart(element)).to.eq(initialCharts[index].instance);
					expect(element.querySelector("canvas")).to.eq(initialCharts[index].canvas);
					expect(currentChart(element).getOption().animation).to.eq(false);
				});
			});
		const clickCategory = () =>
			clickChartPoint("Deliverables by category", (instance) => {
				const index = instance
					.getOption()
					.series[0].data.findIndex(({ name }) => name === fixture.title);
				expect(index, "category segment").to.be.at.least(0);
				const {
					cx,
					cy: centerY,
					startAngle,
					endAngle,
					r,
					r0,
				} = instance.getModel().getSeriesByIndex(0).getData().getItemLayout(index);
				const angle = (startAngle + endAngle) / 2;
				const radius = (r + r0) / 2;
				return [cx + radius * Math.cos(angle), centerY + radius * Math.sin(angle)];
			});
		const secondary = fixture.title + " secondary";
		const assertSecondary = (count) =>
			assertScopeBars(secondary, [
				[fixture.title + " rollout locations", count],
				[fixture.title + " training locations", 0],
			]);
		const waitForCharts = () => {
			cy.wait("@tree");
			cy.wait("@dynamics");
		};

		clickCategory();
		waitForCharts();
		assertSecondary(1);
		assertChartsReused();
		clickCategory();
		waitForCharts();
		assertSecondary(2);

		clickScopeItem(fixture.title, fixture.scope);
		waitForCharts();
		assertSecondary(1);
		withChart("responsible", (_instance, option) => {
			expect(option.series[0].data.map(({ id }) => id)).not.to.include(
				"Contact:" + fixture.contact
			);
		});
		assertChartsReused();
		clickScopeItem(secondary, fixture.training_scope);
		cy.wait("@tree").its("response.body.message.rows").should("be.empty");
		cy.wait("@dynamics").its("response.body.message.category.count").should("eq", 0);
		assertScopeBars(fixture.title, [[fixture.title + " warehouse operations", 0]]);
		assertSecondary(1);
		assertChartsReused();
		cy.get(host + " .dinext-scope-donut-count").should(($counts) =>
			expect([...$counts].map((element) => element.textContent)).to.deep.eq(["0", "0", "0"])
		);
		barChart(exact(secondary)).should(([element]) => {
			const selected = currentChart(element)
				.getOption()
				.series[0].data.find(({ id }) => id === fixture.training_scope);
			expect(selected.value).to.eq(0);
			expect(selected.itemStyle.borderWidth).to.be.greaterThan(0);
		});
		clickScopeItem(secondary, fixture.training_scope);
		cy.wait("@tree").then(({ request }) => {
			expect(JSON.parse(request.query.filters).scope_items).to.deep.eq([fixture.scope]);
		});
		cy.wait("@dynamics");

		cy.get(host + ' button[title="Clear filters"]').click();
		waitForCharts();
		assertSecondary(2);
		assertScopeBars(fixture.title, [[fixture.title + " warehouse operations", 2]]);
		rowLink(fixture.title + " shared component").should("exist");
		assertChartsReused();
		cy.get(host + ' button[title="Exit fullscreen"]').should("be.visible");
	});

	it("filters the other charts and results from a highlighted treemap tile", () => {
		cy.login(fixture.actor, fixture.password);
		cy.intercept("GET", seriesApi).as("dynamics");
		cy.intercept("GET", treeApi).as("tree");
		openResults(fixture.project);
		cy.wait("@tree");
		rowLink(fixture.title + " result").should("exist");
		cy.get(widget).should("not.be.visible");
		cy.get("@dynamics.all").should("have.length", 0);
		cy.get(host + " " + toggle)
			.should("have.attr", "aria-pressed", "false")
			.next()
			.should("contain.text", "RACI");

		cy.get(host + " " + scopeToggle).click();
		cy.get(host + " " + toggle).click();
		cy.wait("@dynamics").its("response.body.message.category.count").should("eq", 2);
		cy.get(host + " " + toggle).should("have.attr", "aria-pressed", "true");
		cy.get(widget).find("select").should("not.exist");
		cy.get(widget + ' [data-dynamics-group="category"] .dinext-scope-heading').should(
			"have.text",
			"Result dynamics"
		);
		const member = "Contact:" + fixture.contact;
		withChart("responsible", (_instance, option) => {
			const series = option.series[0];
			expect(series.type).to.eq("treemap");
			expect(series.data.map(({ id, value }) => [id, value])).to.deep.include([member, 1]);
		});

		clickTreemapTile(member);
		cy.wait("@dynamics").then(({ response }) => {
			expect(response.body.message.category.count).to.eq(1);
			expect(response.body.message.responsible.selected).to.eq(member);
			expect(response.body.message.responsible.items).to.have.length(2);
		});
		cy.wait("@tree").then(({ request, response }) => {
			expect(JSON.parse(request.query.filters).responsible).to.eq(member);
			for (const key of ["category", "deliverable_type", "status"]) {
				expect(response.body.message.counts[key].map(({ count }) => count)).to.deep.eq([
					1,
				]);
			}
		});
		assertScopeBars(fixture.title, [[fixture.title + " warehouse operations", 0]]);
		assertScopeBars(fixture.title + " secondary", [
			[fixture.title + " rollout locations", 1],
			[fixture.title + " training locations", 0],
		]);
		withChart("responsible", (_instance, option) => {
			const tile = option.series[0].data.find(({ id }) => id === member);
			expect(tile.itemStyle.borderWidth).to.be.greaterThan(
				option.series[0].itemStyle.borderWidth
			);
		});
		rowLink(fixture.title + " shared component").should("exist");
		clickTreemapTile(member);
		cy.wait("@dynamics").its("response.body.message.responsible.selected").should("eq", "");
		cy.wait("@tree").its("response.body.message.counts.category").should("have.length", 2);
		assertScopeBars(fixture.title, [[fixture.title + " warehouse operations", 2]]);
		clickTreemapTile(member);
		cy.wait("@dynamics")
			.its("response.body.message.responsible.selected")
			.should("eq", member);
		cy.wait("@tree");
		cy.get(host + ' button[title="Clear filters"]').click();
		cy.wait("@dynamics").its("response.body.message.responsible.selected").should("eq", "");
		cy.wait("@tree");
		cy.get(host + ' .dinext-scope-charts select[data-fieldname="category"]').select(
			fixture.title + " secondary"
		);
		cy.wait("@dynamics")
			.its("response.body.message")
			.should((data) => {
				expect(data.category.count).to.eq(1);
				expect(data.responsible.items.map(({ value }) => value)).to.deep.eq([member]);
			});
	});

	it("keeps donut and treemap colors for the same value after filtering and reset", () => {
		cy.login(fixture.actor, fixture.password);
		cy.intercept("GET", treeApi).as("tree");
		cy.intercept("GET", seriesApi).as("dynamics");
		openResults(fixture.project);
		cy.wait("@tree");
		cy.get(host + " " + toggle).click();
		cy.wait("@dynamics");

		const plots = [
			host + " .dinext-scope-charts .dinext-scope-chart--donut",
			treemap,
		].join(", ");
		const colors = ($plots) =>
			[...$plots].map((element) => {
				const instance =
					element.ownerDocument.defaultView.echarts.getInstanceByDom(element);
				const series = instance?.getModel()?.getSeriesByIndex(0);
				expect(series, "rendered chart series").to.exist;
				const data = series.getData();
				const values =
					series.subType === "treemap"
						? data.tree.root.children.map((tile) => [tile.getId(), tile.dataIndex])
						: instance
								.getOption()
								.series[0].data.map(({ name }, index) => [name, index]);
				return Object.fromEntries(
					values.map(([name, index]) => {
						const fill = data.getItemVisual(index, "style")?.fill;
						expect(fill, name + " fill").to.be.a("string").and.not.be.empty;
						return [name, fill];
					})
				);
			});

		let initial;
		cy.get(plots)
			.should(($plots) => {
				expect($plots).to.have.length(4);
				const fills = colors($plots);
				expect(Object.keys(fills[0])).to.have.length(2);
				expect(Object.keys(fills[3])).to.have.length(2);
			})
			.then(($plots) => {
				initial = colors($plots);
			});
		const category = fixture.title + " secondary";
		const participant = "Contact:" + fixture.contact;
		cy.get(host + ' .dinext-scope-charts select[data-fieldname="category"]').select(category);
		cy.wait("@tree");
		cy.wait("@dynamics");
		cy.get(plots).should(($plots) => {
			const filtered = colors($plots);
			expect(Object.keys(filtered[0])).to.deep.eq([category]);
			expect(Object.keys(filtered[3])).to.deep.eq([participant]);
			filtered.forEach((series, index) => {
				expect(Object.keys(series)).not.to.be.empty;
				for (const [name, fill] of Object.entries(series)) {
					expect(fill, name + " keeps its color").to.eq(initial[index][name]);
				}
			});
		});
		cy.get(host + ' button[title="Clear filters"]').click();
		cy.wait("@tree");
		cy.wait("@dynamics");
		cy.get(plots).should(($plots) => expect(colors($plots)).to.deep.eq(initial));
	});

	it("fills actual progress and marks both dates on the category chart", () => {
		cy.intercept("GET", seriesApi).as("dynamics");
		cy.intercept("GET", treeApi).as("tree");
		openResults(fixture.project);
		cy.wait("@tree");
		cy.get(host + " " + toggle).click();
		cy.wait("@dynamics");
		withChart("category", (_instance, option) => {
			const actual = option.series.find(({ name }) => name === "Actual");
			expect(actual.step).to.eq("end");
			expect(actual.areaStyle.opacity).to.be.within(0.01, 0.99);
			expect(actual.markLine.data).to.have.length(1);
		});
		changeDate("reporting_date", fixture.reporting_date);
		cy.wait("@dynamics").then(({ request, response }) => {
			expect(request.query.reporting_date).to.eq(fixture.reporting_date);
			expect(response.body.message.cutoff).to.eq(fixture.reporting_date);
			expect(response.body.message.weekly.at(-1).end_date).to.eq(fixture.reporting_date);
			expect(response.body.message.category.series.actual.at(-1)[0]).to.eq(
				fixture.reporting_date
			);
		});
		cy.wait("@tree");
		changeDate("baseline_date", fixture.baseline_date);
		cy.wait("@dynamics")
			.its("request.query.baseline_date")
			.should("eq", fixture.baseline_date);
		withChart("category", (_instance, option) => {
			expect(
				option.series
					.find(({ name }) => name === "Actual")
					.markLine.data.map(({ name, xAxis }) => [name, xAxis])
			).to.deep.eq([
				["Reporting date", Date.parse(fixture.reporting_date)],
				["Baseline date", Date.parse(fixture.baseline_date)],
			]);
		});
		cy.wait("@tree");
		cy.get(host + ' input[data-fieldname="show_plan"]').check();
		cy.wait("@tree");
		cy.get("@dynamics.all").should("have.length", 3);
	});

	it("keeps both Frappe calendars usable over the charts in fullscreen and after exit", () => {
		cy.viewport(1280, 600);
		cy.login(fixture.actor, fixture.password);
		cy.intercept("GET", treeApi).as("tree");
		cy.intercept("GET", seriesApi).as("dynamics");
		openResults(fixture.project);
		cy.wait("@tree");
		cy.get(host + " " + toggle).click();
		cy.wait("@dynamics");
		simulateFullscreen();
		cy.get(host + ' button[title="Fullscreen"]').scrollIntoView().click();
		cy.document().then((doc) => {
			const shell = doc.fullscreenElement;
			expect(shell).to.exist;
			// Cypress cannot invoke native fullscreen, so give the shell its viewport coordinates.
			Object.assign(shell.style, { position: "fixed", inset: "0", zIndex: "1100" });
		});

		const input = (field) => cy.get(host + " input[data-fieldname=" + field + "]");
		const calendarInView = (fullscreen) =>
			cy.get(".datepicker.active").should(([popup]) => {
				const doc = popup.ownerDocument;
				const view = doc.defaultView;
				const rect = popup.getBoundingClientRect();
				expect(rect.top).to.be.at.least(0);
				expect(rect.bottom).to.be.at.most(view.innerHeight + 1);
				expect(rect.left).to.be.at.least(0);
				expect(rect.right).to.be.at.most(view.innerWidth + 1);
				expect(popup.parentElement).to.eq(
					fullscreen ? doc.fullscreenElement : doc.getElementById("datepickers-container")
				);
				for (const selector of ['[data-action="prev"]', '[data-action="today"]']) {
					const action = popup.querySelector(selector);
					const r = action.getBoundingClientRect();
					expect(action.contains(doc.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2))).to.eq(
						true
					);
				}
			});
		const open = (field, fullscreen) => {
			input(field).click({ scrollBehavior: false });
			return calendarInView(fullscreen);
		};

		const monthDays = ".datepicker.active .datepicker--cell-day:not(.-other-month-):not(.-disabled-)";
		open("reporting_date", true).find('[data-action="prev"]').click({ scrollBehavior: false });
		cy.get(monthDays).last().click({ scrollBehavior: false });
		cy.wait("@tree").its("request.query.reporting_date").should("match", /^\d{4}-\d{2}-\d{2}$/);
		cy.wait("@dynamics").its("request.query.reporting_date").should("match", /^\d{4}-\d{2}-\d{2}$/);
		open("baseline_date", true).find('[data-action="prev"]').click({ scrollBehavior: false });
		cy.get(monthDays).first().click({ scrollBehavior: false });
		cy.wait("@tree").its("request.query.baseline_date").should("match", /^\d{4}-\d{2}-\d{2}$/);
		cy.wait("@dynamics").its("request.query.baseline_date").should("match", /^\d{4}-\d{2}-\d{2}$/);
		cy.get(host + ' .ag-header-cell[col-id="baseline_progress"]').should("exist");
		cy.document().then((doc) => {
			const shell = doc.fullscreenElement;
			expect(shell).to.exist;
			doc.exitFullscreen();
			for (const property of ["position", "inset", "z-index"]) shell.style.removeProperty(property);
		});
		cy.get(widget).should("be.visible");
		for (const field of ["reporting_date", "baseline_date"]) {
			input(field).then(([el]) => el.scrollIntoView({ block: "center", behavior: "instant" }));
			open(field, false);
			if (field === "reporting_date") {
				cy.window().then((view) => {
					const start = view.scrollY;
					expect(start).to.be.greaterThan(0);
					view.scrollBy({ top: -Math.min(200, start), behavior: "instant" });
					expect(view.scrollY).to.be.lessThan(start);
				});
				calendarInView(false);
			}
			input(field).blur();
		}
	});

	it("plots signed weekly changes for the same selection as the progress lines", () => {
		cy.login(fixture.actor, fixture.password);
		cy.intercept("GET", treeApi).as("tree");
		cy.intercept("GET", seriesApi).as("dynamics");
		openResults(fixture.project);
		cy.wait("@tree");
		cy.get(host + " " + toggle).click();
		cy.wait("@dynamics").its("response.body.message.weekly").should((weeks) => {
			expect(weeks.slice(0, 4).map(({ delta }) => delta)).to.deep.eq([null, 0, 30, -15]);
		});
		cy.get(widget + ' [data-dynamics-group="weekly"] .dinext-scope-heading').should(
			"have.text",
			"Weekly progress change"
		);
		withChart("weekly", (instance, option) => {
			expect(option.series[0].type).to.eq("bar");
			const values = option.series[0].data.map(({ value }) => value);
			expect(values.slice(0, 4)).to.deep.eq([null, 0, 30, -15]);
			const zero = instance.getModel().getSeriesByIndex(0).getData().getItemLayout(1);
			expect(Math.abs(zero.height), "unchanged week has zero-height bar").to.eq(0);
			const tooltip = option.tooltip[0].formatter([{ dataIndex: 2, seriesId: "actual" }]);
			expect(tooltip).to.match(/\d.*\s–\s.*\d/);
			expect(tooltip).to.include("+30 pp");
			expect(option.tooltip[0].formatter([{ dataIndex: 1, seriesId: "actual" }])).to.include(
				"Actual 0 pp"
			);
		});
		clickTreemapTile("Contact:" + fixture.contact);
		cy.wait("@tree");
		cy.wait("@dynamics").its("response.body.message.category.count").should("eq", 1);
		withChart("weekly", (_instance, option) => {
			const values = option.series[0].data.map(({ value }) => value);
			expect(values.slice(0, 4)).to.deep.eq([null, 0, 5, 10]);
		});
	});

	it("stacks the cutoff week and overlays its plan when actual progress grows or falls", () => {
		cy.login(fixture.actor, fixture.password);
		cy.intercept("GET", treeApi).as("tree");
		cy.intercept("GET", seriesApi).as("dynamics");
		openResults(fixture.project);
		cy.wait("@tree");
		cy.get(host + " " + toggle).click();
		let weeks;
		let palette;
		cy.wait("@dynamics").then(({ response }) => {
			weeks = response.body.message.weekly;
		});
		withChart("category", (_instance, option) => {
			palette = Object.fromEntries(
				option.series.map(({ id }, index) => [id, option.color[index]])
			);
		});

		for (const [index, actualChange, forecastChange] of [
			[2, 12, 13],
			[3, -4, 7],
		]) {
			let start, end, cutoff, priorSunday;
			cy.window().then(({ frappe }) => {
				({ start_date: start, end_date: end } = weeks[index]);
				cutoff = frappe.datetime.add_days(start, 2);
				priorSunday = frappe.datetime.add_days(start, -1);
				return changeDate("reporting_date", cutoff);
			});
			cy.wait("@dynamics").then(({ response }) => {
				const { weekly, weekly_comparison } = response.body.message;
				expect(weekly.at(-1)).to.deep.eq({
					start_date: start,
					end_date: cutoff,
					delta: actualChange,
				});
				expect(
					weekly_comparison.find(({ start_date }) => start_date === start)
				).to.include({
					forecast: forecastChange,
					forecast_from: cutoff,
				});
			});
			cy.wait("@tree");
			withChart("weekly", (instance, option) => {
				const { echarts, frappe } = instance.getDom().ownerDocument.defaultView;
				const dateLabel = (date) => frappe.datetime.str_to_user(date);
				const series = Object.fromEntries(option.series.map((item) => [item.id, item]));
				const { actual, planned, forecast, trend } = series;
				expect(planned.itemStyle).to.deep.include({
					color: "transparent",
					borderColor: palette.planned,
					borderType: "dashed",
				});
				expect(actual.itemStyle.color).to.eq(palette.actual);
				expect(forecast.itemStyle.color).to.eq(palette.forecast);
				expect(trend.lineStyle).to.deep.include({ color: palette.trend, type: "dotted" });
				expect(trend.type).to.eq("line");
				expect(planned.z).to.be.greaterThan(Math.max(actual.z, forecast.z));
				const markers = series["reporting-date"].markLine.data;
				expect(markers).to.have.length(1);
				const [marker] = markers;
				expect(marker).to.include({ name: "Reporting date", xAxis: start });
				expect(marker.label.formatter).to.include(dateLabel(cutoff));

				const week = option.xAxis[0].data.indexOf(start);
				const rect = (key) => {
					const index = option.series.findIndex(({ id }) => id === key);
					return instance
						.getModel()
						.getSeriesByIndex(index)
						.getData()
						.getItemLayout(week);
				};
				const zero = instance.convertToPixel({ yAxisIndex: 0 }, 0);
				const fact = rect("actual");
				const projection = rect("forecast");
				const plan = rect("planned");
				expect(fact.y).to.be.closeTo(zero, 1);
				expect(Math.sign(fact.height)).to.eq(-Math.sign(actualChange));
				expect(projection.y).to.be.closeTo(
					actualChange > 0 ? fact.y + fact.height : zero,
					1
				);
				expect(projection.height).to.be.lessThan(0);
				expect(plan.height).to.be.lessThan(0);
				expect(plan.x).to.be.closeTo(fact.x, 1);
				expect(plan.x).to.be.closeTo(projection.x, 1);
				expect(plan.width).to.be.closeTo(fact.width, 1);
				expect(plan.width).to.be.closeTo(projection.width, 1);

				const tooltipSeries = ["actual", "forecast", "planned", "trend"];
				const points = tooltipSeries.map((seriesId) => ({
					dataIndex: week,
					seriesId,
				}));
				const tooltip = option.tooltip[0].formatter(points);
				for (const key of tooltipSeries) {
					const marker = echarts.format.getTooltipMarker(palette[key]);
					expect(tooltip, `${key} tooltip color`).to.include(marker + series[key].name + " ");
				}
				const sign = actualChange < 0 ? "" : "+";
				expect(tooltip).to.include(
					`Actual ${sign}${actualChange} pp (${dateLabel(priorSunday)} – ${dateLabel(
						cutoff
					)})`
				);
				expect(tooltip).to.include(
					`Forecast +${forecastChange} pp (${dateLabel(cutoff)} – ${dateLabel(end)})`
				);
				expect(tooltip).to.include(`<br>Weekly total +${actualChange + forecastChange} pp`);
				expect(option.tooltip[0].formatter([points[1]])).not.to.include("Weekly total");
			});
		}
	});

	it("moves the reporting marker within a future week without moving the cutoff", () => {
		cy.login(fixture.actor, fixture.password);
		cy.intercept("GET", treeApi).as("tree");
		cy.intercept("GET", seriesApi).as("dynamics");
		openResults(fixture.project);
		cy.wait("@tree");
		cy.get(host + " " + toggle).click();
		let original, futureWeek;
		cy.wait("@dynamics").then(({ response }) => {
			original = response.body.message;
			const monday = new Date(original.weekly.at(-1).start_date);
			monday.setUTCDate(monday.getUTCDate() + 140);
			futureWeek = monday.toISOString().slice(0, 10);
		});

		for (const offset of [2, 4]) {
			let date;
			cy.window().then(({ frappe }) => {
				date = frappe.datetime.add_days(futureWeek, offset);
				return changeDate("reporting_date", date);
			});
			cy.wait("@dynamics").then(({ response }) => {
				const { cutoff, reporting_date, weekly, weekly_comparison } =
					response.body.message;
				expect(cutoff).to.eq(original.cutoff);
				expect(reporting_date).to.eq(date);
				expect(weekly).to.deep.eq(original.weekly);
				expect(weekly_comparison.slice(0, -1)).to.deep.eq(original.weekly_comparison);
				expect(weekly_comparison.at(-1).start_date).to.eq(futureWeek);
			});
			cy.wait("@tree");
			withChart("weekly", (instance, option) => {
				const { frappe } = instance.getDom().ownerDocument.defaultView;
				const [marker] = option.series.find(({ id }) => id === "reporting-date").markLine
					.data;
				expect(marker).to.include({ name: "Reporting date", xAxis: futureWeek });
				expect(marker.label.formatter).to.include(frappe.datetime.str_to_user(date));
			});
		}
		chart("weekly").then(([element]) => {
			const { echarts } = element.ownerDocument.defaultView;
			echarts
				.getInstanceByDom(element)
				.dispatchAction({ type: "legendUnSelect", name: "Actual" });
		});
		withChart("weekly", (instance, option) => {
			expect(option.legend[0].selected.Actual).to.eq(false);
			const [marker] = option.series.find(({ id }) => id === "reporting-date").markLine.data;
			const label = marker.label.formatter.replace("{b}", marker.name);
			const display = instance.getZr().storage.getDisplayList();
			expect(display.some(({ style }) => style?.text === label)).to.eq(true);
		});

		let early;
		cy.window().then(({ frappe }) => {
			early = frappe.datetime.add_days(original.weekly_comparison[0].start_date, -21);
			return changeDate("reporting_date", early);
		});
		cy.wait("@dynamics");
		cy.wait("@tree");
		withChart("weekly", (instance, option) => {
			expect(option.xAxis[0].data[0]).to.eq(early);
			const [marker] = option.series.find(({ id }) => id === "reporting-date").markLine.data;
			const text = marker.label.formatter.replace("{b}", marker.name);
			const label = instance.getZr().storage.getDisplayList().find(({ style }) => style?.text === text);
			expect(label, "marker label at the left edge").to.exist;
			const bounds = label.getBoundingRect().clone();
			const transform = label.getComputedTransform();
			if (transform) bounds.applyTransform(transform);
			expect(bounds.x).to.be.at.least(0);
			expect(bounds.x + bounds.width).to.be.at.most(instance.getWidth());
		});
	});

	it("downloads a PNG from each ECharts toolbox", () => {
		openResults(fixture.project);
		cy.get(host + " " + toggle).click();
		for (const group of ["category", "weekly"]) {
			withChart(group, (_instance, option) =>
				expect(option.toolbox[0].feature.saveAsImage.type).to.eq("png")
			);
			chart(group).then(([element]) => {
				element.scrollIntoView({ block: "center", inline: "nearest" });
				const instance =
					element.ownerDocument.defaultView.echarts.getInstanceByDom(element);
				const model = instance.getModel().getComponent("toolbox");
				const icons = instance.getViewOfComponentModel(model).group;
				const bounds = icons.getBoundingRect();
				const [x, y] = icons.transformCoordToGlobal(
					bounds.x + bounds.width / 2,
					bounds.y + bounds.height / 2
				);
				cy.wrap(element).find("canvas").first().click(Math.round(x), Math.round(y), {
					scrollBehavior: false,
				});
				const name = instance.getOption().toolbox[0].feature.saveAsImage.name;
				cy.readFile(Cypress.config("downloadsFolder") + "/" + name + ".png", null).should(
					(png) =>
						expect([...png.slice(0, 8)]).to.deep.eq([137, 80, 78, 71, 13, 10, 26, 10])
				);
			});
		}
	});

	it("keeps one row of charts and resizes only the results table in fullscreen", () => {
		cy.viewport(1440, 900);
		cy.intercept("GET", seriesApi).as("dynamics");
		openResults(fixture.project);
		simulateFullscreen();
		cy.get(host + ' button[title="Fullscreen"]').click();
		const viewport = host + " .dinext-table--fullscreen .ag-body-viewport";
		let closedHeight;
		cy.get(viewport)
			.should(([element]) => expect(element.clientHeight).to.be.greaterThan(300))
			.then(([element]) => {
				closedHeight = element.clientHeight;
			});
		cy.get(host + " " + toggle).click();
		cy.wait("@dynamics");
		cy.get(viewport).should(([element]) => {
			expect(element.clientHeight).to.be.within(1, closedHeight - 40);
			const shell = element.closest(".dinext-scope-results");
			expect(shell.scrollHeight).to.be.at.most(shell.clientHeight + 1);
			expect(getComputedStyle(shell).overflowY).to.eq("hidden");
			const cards = [...shell.querySelectorAll(widget + " section")];
			expect(cards).to.have.length(2);
			const [left, right] = cards.map((card) => card.getBoundingClientRect());
			expect(left.top).to.eq(right.top);
			expect(left.width).to.be.closeTo(right.width, 1);
			const filters = [...shell.querySelector(".dinext-scope-charts").children];
			expect(filters).to.have.length(4);
			expect(new Set(filters.map((item) => item.getBoundingClientRect().top)).size).to.eq(1);
		});
		clickTreemapTile("Contact:" + fixture.contact);
		cy.wait("@dynamics");
		cy.get(viewport).should("be.visible");
		cy.get(host + " " + toggle).click();
		cy.get(widget).should("not.be.visible");
		cy.get(viewport).should(([element]) =>
			expect(element.clientHeight).to.be.closeTo(closedHeight, 1)
		);
	});

	it("hides the incomplete forecast count under the category chart", () => {
		cy.openDesk("/app/project");
		cy.call("frappe.client.set_value", {
			doctype: "Task",
			name: fixture.work,
			fieldname: "exp_end_date",
			value: fixture.planned_end,
		});
		cy.intercept("GET", seriesApi).as("incompleteForecast");
		openResults(fixture.project);
		cy.get(host + " " + toggle).click();
		cy.wait("@incompleteForecast")
			.its("response.body.message.category.forecast_missing")
			.should("eq", 2);
		withChart("category", (_instance, option) => {
			const actual = option.series.find(({ name }) => name === "Actual");
			expect(actual.data).to.not.be.empty;
		});
		cy.get(widget + ' [data-dynamics-group="category"] [role="status"]').should(
			"not.contain.text",
			"Unfinished results without a valid expected end date"
		);
	});
});
