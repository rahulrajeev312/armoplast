frappe.pages["armoplast-production-dashboard"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("Armoplast Production Dashboard"),
		single_column: true,
	});

	wrapper.__ap_dashboard = new ArmoplastProductionDashboard(page);
};

frappe.pages["armoplast-production-dashboard"].on_page_show = function (wrapper) {
	if (wrapper.__ap_dashboard) {
		wrapper.__ap_dashboard.refresh();
	}
};

class ArmoplastProductionDashboard {
	constructor(page) {
		this.page = page;
		const today = frappe.datetime.get_today();
		this.state = {
			period: "30d",
			from_date: frappe.datetime.add_days(today, -30),
			to_date: today,
			company: frappe.defaults.get_user_default("Company") || "",
			customer: "",
			status: "All",
			horizon_days: 30,
			tab: "overview",
			delays_only: false,
			search: "",
		};
		this.data = null;
		this.charts = {};
		this.searchTimer = null;

		this.setupActions();
		this.renderShell();
		this.refresh();
	}

	setupActions() {
		this.page.set_primary_action(
			__("Open Production Board"),
			() => frappe.set_route("armoplast-production"),
			"tool"
		);
		this.page.set_secondary_action(__("Refresh"), () => this.refresh(), "refresh");
		this.page.add_inner_button(__("Costing & Variance Report"), () => {
			frappe.set_route("query-report", "Work Order Costing and Variance");
		});
		this.page.add_inner_button(__("SOs Without Work Order"), () => {
			frappe.set_route("List", "Sales Order", {
				docstatus: 1,
				armo_wo_status: "Work Order Not Created",
			});
		});
	}

	renderShell() {
		const $main = $(this.page.main);
		$main.html(`
			<div class="apd-shell">
				<div class="apd-filter-bar">
					<div class="apd-period-pills"></div>
					<div class="apd-filter-inputs">
						<div class="apd-custom-dates" style="display:none;">
							<input type="date" class="form-control input-sm apd-from" value="${frappe.utils.escape_html(this.state.from_date)}">
							<span class="text-muted">→</span>
							<input type="date" class="form-control input-sm apd-to" value="${frappe.utils.escape_html(this.state.to_date)}">
						</div>
						<div class="apd-ctrl-company"></div>
						<div class="apd-ctrl-customer"></div>
						<select class="apd-select apd-status-select">
							<option value="All">${__("All Statuses")}</option>
							<option value="Open">${__("Open / Active")}</option>
							<option value="Completed">${__("Completed")}</option>
							<option value="In Process">${__("In Process")}</option>
							<option value="Not Started">${__("Not Started")}</option>
						</select>
						<input type="search" class="form-control input-sm apd-search" placeholder="${__(
							"Filter WO, SO, Customer, Item..."
						)}">
					</div>
				</div>

				<div class="apd-kpis"></div>

				<div class="apd-tabs-bar">
					<div class="apd-tabs" role="tablist"></div>
				</div>

				<div class="apd-content"></div>

				<div class="apd-drawer-backdrop" style="display:none;"></div>
				<aside class="apd-drawer" aria-hidden="true" style="display:none;"></aside>
			</div>
		`);

		this.$pills = $main.find(".apd-period-pills");
		this.$customDates = $main.find(".apd-custom-dates");
		this.$from = $main.find(".apd-from");
		this.$to = $main.find(".apd-to");
		this.$status = $main.find(".apd-status-select");
		this.$search = $main.find(".apd-search");
		this.$kpis = $main.find(".apd-kpis");
		this.$tabs = $main.find(".apd-tabs");
		this.$content = $main.find(".apd-content");
		this.$backdrop = $main.find(".apd-drawer-backdrop");
		this.$drawer = $main.find(".apd-drawer");

		this.initFilterControls($main);
		this.renderPeriodPills();
		this.renderTabs();
	}

	initFilterControls($main) {
		const compCtrl = frappe.ui.form.make_control({
			df: {
				fieldtype: "Link",
				options: "Company",
				fieldname: "company",
				placeholder: __("Company"),
				default: this.state.company,
				onchange: () => {
					const v = compCtrl.get_value() || "";
					if (v !== this.state.company) {
						this.state.company = v;
						this.refresh();
					}
				},
			},
			parent: $main.find(".apd-ctrl-company"),
			render_input: true,
		});
		compCtrl.set_value(this.state.company);

		const custCtrl = frappe.ui.form.make_control({
			df: {
				fieldtype: "Link",
				options: "Customer",
				fieldname: "customer",
				placeholder: __("All Customers"),
				onchange: () => {
					const v = custCtrl.get_value() || "";
					if (v !== this.state.customer) {
						this.state.customer = v;
						this.refresh();
					}
				},
			},
			parent: $main.find(".apd-ctrl-customer"),
			render_input: true,
		});
		custCtrl.refresh();

		this.$status.on("change", () => {
			this.state.status = this.$status.val();
			this.refresh();
		});

		this.$from.on("change", () => {
			this.state.from_date = this.$from.val();
			if (this.state.period === "custom") this.refresh();
		});

		this.$to.on("change", () => {
			this.state.to_date = this.$to.val();
			if (this.state.period === "custom") this.refresh();
		});

		this.$search.on("input", () => {
			clearTimeout(this.searchTimer);
			this.searchTimer = setTimeout(() => {
				this.state.search = (this.$search.val() || "").trim().toLowerCase();
				this.renderActiveTab();
			}, 180);
		});

		this.$backdrop.on("click", () => this.closeDrawer());
	}

	renderPeriodPills() {
		const today = frappe.datetime.get_today();
		const periods = [
			{ id: "7d", label: __("This Week"), from: frappe.datetime.add_days(today, -6), to: today },
			{ id: "30d", label: __("Last 30 Days"), from: frappe.datetime.add_days(today, -30), to: today },
			{ id: "90d", label: __("Quarter"), from: frappe.datetime.add_days(today, -90), to: today },
			{ id: "all", label: __("All Time"), from: "", to: "" },
			{ id: "custom", label: __("Custom") },
		];
		this.$pills.html(
			periods
				.map(
					(p) => `
				<button type="button" class="ap-pill ${
					this.state.period === p.id ? "is-active" : ""
				}" data-id="${p.id}">
					${frappe.utils.escape_html(p.label)}
				</button>`
				)
				.join("")
		);
		this.$pills.find(".ap-pill").on("click", (e) => {
			const id = $(e.currentTarget).data("id");
			const chosen = periods.find((p) => p.id === id);
			this.state.period = id;
			this.$customDates.toggle(id === "custom");
			if (chosen && id !== "custom") {
				this.state.from_date = chosen.from;
				this.state.to_date = chosen.to;
				this.$from.val(chosen.from);
				this.$to.val(chosen.to);
			}
			this.renderPeriodPills();
			this.refresh();
		});
	}

	renderTabs() {
		const tabs = [
			{ id: "overview", label: __("Overview & Graphs") },
			{ id: "summary", label: __("Sales Order Summary") },
			{ id: "detail", label: __("Item / Work Order Breakdown") },
			{ id: "delays", label: __("Delays & Live Work") },
			{ id: "forecast", label: __("Forecasting") },
		];
		this.$tabs.html(
			tabs
				.map(
					(t) => `
				<button type="button" class="apd-tab ${
					this.state.tab === t.id ? "is-active" : ""
				}" data-tab="${t.id}">
					${frappe.utils.escape_html(t.label)}
				</button>`
				)
				.join("")
		);
		this.$tabs.find(".apd-tab").on("click", (e) => {
			this.state.tab = $(e.currentTarget).data("tab");
			this.renderTabs();
			this.renderActiveTab();
		});
	}

	refresh() {
		this.$content.html(`<div class="ap-loading text-muted">${__("Loading dashboard metrics...")}</div>`);
		frappe.call({
			method: "armoplast.manufacturing.dashboard.get_dashboard_data",
			args: {
				company: this.state.company || undefined,
				from_date: this.state.from_date || undefined,
				to_date: this.state.to_date || undefined,
				customer: this.state.customer || undefined,
				status: this.state.status || "All",
				horizon_days: this.state.horizon_days,
			},
			callback: (r) => {
				this.data = r.message || {};
				this.renderKpis();
				this.renderActiveTab();
			},
			error: () => {
				this.$content.html(`<div class="ap-empty">${__("Unable to load dashboard data.")}</div>`);
			},
		});
	}

	fmtCurr(v) {
		const curr = (this.data && this.data.kpis && this.data.kpis.currency) || "AED";
		return format_currency(flt(v), curr);
	}

	matchesSearch(row, fields) {
		if (!this.state.search) return true;
		const hay = fields.map((f) => cstr(row[f] || "")).join(" ").toLowerCase();
		return hay.includes(this.state.search);
	}

	renderKpis() {
		const k = (this.data && this.data.kpis) || {};
		const cards = [
			{
				label: __("Active & Delayed Orders"),
				val: `${cint(k.active_orders)} ${__("Active")}`,
				sub: `${cint(k.delayed_orders)} ${__("Delayed")}${
					k.avg_delay_days ? ` (${k.avg_delay_days}d avg)` : ""
				}`,
				tone: cint(k.delayed_orders) > 0 ? "red" : "blue",
				tab: "delays",
			},
			{
				label: __("Actual vs BOM Cost"),
				val: this.fmtCurr(k.actual_mfg_cost),
				sub: `${__("BOM")}: ${this.fmtCurr(k.bom_planned_cost)} · ${__("Var")}: ${
					flt(k.cost_variance) > 0 ? "+" : ""
				}${this.fmtCurr(k.cost_variance)}`,
				tone: flt(k.cost_variance) > 0.01 ? "red" : "green",
				tab: "detail",
			},
			{
				label: __("Job Card Time Variance"),
				val: `${flt(k.actual_mins, 0)} min`,
				sub: `${__("Planned")}: ${flt(k.planned_mins, 0)}m · ${
					flt(k.time_variance_mins) > 0 ? "+" : ""
				}${flt(k.time_variance_mins, 1)}m`,
				tone: flt(k.time_variance_mins) > 0 ? "orange" : "green",
				tab: "detail",
			},
			{
				label: __("Invoiced Revenue / SO"),
				val: this.fmtCurr(k.invoiced_revenue || k.selling_value),
				sub: `${__("SO Selling")}: ${this.fmtCurr(k.selling_value)}`,
				tone: "blue",
				tab: "summary",
			},
			{
				label: __("Actual Profit & Margin"),
				val: this.fmtCurr(k.actual_profit),
				sub: `${flt(k.gross_margin_pct, 1)}% ${__("Gross Margin")}`,
				tone: flt(k.actual_profit) >= 0 ? "green" : "red",
				tab: "summary",
			},
			{
				label: __("Forecast & Shortages"),
				val: this.fmtCurr(k.forecast_pipeline_revenue),
				sub: `${cint(k.pending_so_no_wo)} ${__("SOs Need WO")} · ${cint(
					k.forecast_shortage_items
				)} ${__("RM Short")}`,
				tone: cint(k.forecast_shortage_items) > 0 ? "orange" : "gray",
				tab: "forecast",
			},
		];

		this.$kpis.html(
			cards
				.map(
					(c, i) => `
				<button type="button" class="apd-kpi tone-${c.tone}" data-tab="${c.tab}" data-idx="${i}">
					<span class="apd-kpi-lbl">${frappe.utils.escape_html(c.label)}</span>
					<span class="apd-kpi-val">${frappe.utils.escape_html(c.val)}</span>
					<span class="apd-kpi-sub">${frappe.utils.escape_html(c.sub)}</span>
				</button>`
				)
				.join("")
		);

		this.$kpis.find(".apd-kpi").on("click", (e) => {
			this.state.tab = $(e.currentTarget).data("tab");
			this.renderTabs();
			this.renderActiveTab();
		});
	}

	renderActiveTab() {
		if (!this.data) return;
		if (this.state.tab === "overview") this.renderOverviewTab();
		else if (this.state.tab === "summary") this.renderSummaryTab();
		else if (this.state.tab === "detail") this.renderDetailTab();
		else if (this.state.tab === "delays") this.renderDelaysTab();
		else if (this.state.tab === "forecast") this.renderForecastTab();
	}

	renderOverviewTab() {
		const active = (this.data.active_and_delayed || []).slice(0, 6);
		const detail = (this.data.detail_rows || []).filter((r) => r.actual_total_cost != null).slice(0, 6);
		const esc = (v) => frappe.utils.escape_html(cstr(v || ""));

		this.$content.html(`
			<div class="apd-charts-grid">
				<div class="apd-card">
					<div class="apd-card-head">
						<span>${__("BOM Cost vs Actual Mfg Cost vs Selling & Profit")}</span>
						<button type="button" class="btn btn-xs btn-default apd-jump" data-tab="summary">${__(
							"Sales Order Summary"
						)}</button>
					</div>
					<div id="apd-chart-cost-profit" class="apd-chart-box"></div>
				</div>
				<div class="apd-card">
					<div class="apd-card-head">
						<span>${__("Variance Drivers (Material vs Job Card Operating)")}</span>
						<button type="button" class="btn btn-xs btn-default apd-jump" data-tab="detail">${__(
							"Item Breakdown"
						)}</button>
					</div>
					<div id="apd-chart-variance" class="apd-chart-box"></div>
				</div>
				<div class="apd-card">
					<div class="apd-card-head">
						<span>${__("Schedule & Delivery Health")}</span>
						<button type="button" class="btn btn-xs btn-default apd-jump" data-tab="delays">${__(
							"Delays & Live Work"
						)}</button>
					</div>
					<div id="apd-chart-health" class="apd-chart-box"></div>
				</div>
				<div class="apd-card">
					<div class="apd-card-head">
						<span>${__("Workstation Capacity Forecast (Hours)")}</span>
						<button type="button" class="btn btn-xs btn-default apd-jump" data-tab="forecast">${__(
							"Full Forecast"
						)}</button>
					</div>
					<div id="apd-chart-ws" class="apd-chart-box"></div>
				</div>
			</div>

			<div class="apd-overview-split">
				<div class="apd-card">
					<div class="apd-card-head">
						<span>${__("Priority Active & Delayed Work Orders")}</span>
						<button type="button" class="btn btn-xs btn-default apd-jump" data-tab="delays">${__(
							"View All"
						)}</button>
					</div>
					${
						active.length
							? `<div class="table-responsive"><table class="table table-bordered table-condensed apd-table">
								<thead><tr>
									<th>${__("Work Order")}</th><th>${__("Customer / SO")}</th><th>${__("SO Delivery")}</th><th class="text-right">${__(
									"Progress"
							  )}</th><th>${__("Alert")}</th>
								</tr></thead>
								<tbody>${active
									.map(
										(r) => `<tr class="apd-drill-row" data-wo="${esc(r.work_order)}">
										<td><b>${esc(r.work_order)}</b><div class="text-muted small">${esc(r.item_name)}</div></td>
										<td>${esc(r.customer)}<div class="text-muted small">${esc(r.sales_order)}</div></td>
										<td>${r.so_delivery_date ? esc(frappe.datetime.str_to_user(r.so_delivery_date)) : "—"}</td>
										<td class="text-right">${r.progress_pct}%</td>
										<td>${
											r.is_delayed
												? `<span class="indicator-pill red">${
														r.days_overdue > 0 ? __("{0}d Overdue", [r.days_overdue]) : __("At Risk")
												  }</span>`
												: `<span class="indicator-pill blue">${__("On Track")}</span>`
										}</td>
									</tr>`
									)
									.join("")}</tbody>
							  </table></div>`
							: `<div class="text-muted small">${__("No active Work Orders in this filter.")}</div>`
					}
				</div>

				<div class="apd-card">
					<div class="apd-card-head">
						<span>${__("Completed Costing & Profit Snapshot")}</span>
						<button type="button" class="btn btn-xs btn-default apd-jump" data-tab="detail">${__(
							"View All"
						)}</button>
					</div>
					${
						detail.length
							? `<div class="table-responsive"><table class="table table-bordered table-condensed apd-table">
								<thead><tr>
									<th>${__("Work Order")}</th><th class="text-right">${__("BOM Plan")}</th><th class="text-right">${__(
									"Actual Mfg"
							  )}</th><th class="text-right">${__("Actual Profit")}</th><th class="text-right">${__("Margin")}</th>
								</tr></thead>
								<tbody>${detail
									.map(
										(r) => `<tr class="apd-drill-row" data-wo="${esc(r.work_order)}">
										<td><b>${esc(r.work_order)}</b><div class="text-muted small">${esc(r.sales_order || r.production_item)}</div></td>
										<td class="text-right">${this.fmtCurr(r.bom_total_cost)}</td>
										<td class="text-right">${this.fmtCurr(r.actual_total_cost)}</td>
										<td class="text-right ${flt(r.actual_profit) >= 0 ? "text-success" : "text-danger"}"><b>${this.fmtCurr(
											r.actual_profit
										)}</b></td>
										<td class="text-right">${r.gross_margin_pct != null ? `${r.gross_margin_pct}%` : "—"}</td>
									</tr>`
									)
									.join("")}</tbody>
							  </table></div>`
							: `<div class="text-muted small">${__("No completed production entries yet in this filter.")}</div>`
					}
				</div>
			</div>
		`);

		this.mountCharts();
		this.bindCommonEvents();
	}

	mountCharts() {
		const ch = (this.data && this.data.charts) || {};
		const renderChart = (sel, data, type, colors, emptyMsg) => {
			const el = document.querySelector(sel);
			if (!el) return;
			const hasValues =
				data &&
				Array.isArray(data.labels) &&
				data.labels.length &&
				(data.datasets || []).some((ds) => (ds.values || []).some((v) => flt(v) !== 0));
			if (!hasValues) {
				$(el).html(`<div class="apd-chart-empty text-muted">${emptyMsg}</div>`);
				return;
			}
			new frappe.Chart(el, {
				data,
				type,
				height: 240,
				colors,
				axisOptions: { xAxisMode: "tick", shortenYAxisNumbers: 1 },
				barOptions: { spaceRatio: 0.35 },
			});
		};

		renderChart(
			"#apd-chart-cost-profit",
			ch.cost_profit,
			"bar",
			["#64748b", "#f59e0b", "#3b82f6", "#16a34a"],
			__("Complete at least one Work Order to view cost vs profit comparison.")
		);
		renderChart(
			"#apd-chart-variance",
			ch.variance,
			"bar",
			["#ef4444", "#8b5cf6"],
			__("No cost variances recorded yet.")
		);
		renderChart(
			"#apd-chart-health",
			ch.schedule_health,
			"donut",
			["#3b82f6", "#ef4444", "#16a34a", "#f97316"],
			__("No scheduled orders in selected range.")
		);
		renderChart(
			"#apd-chart-ws",
			ch.workstation_load,
			"bar",
			["#0ea5e9", "#10b981"],
			__("No Job Card hours logged or remaining.")
		);
	}

	renderSummaryTab() {
		const esc = (v) => frappe.utils.escape_html(cstr(v || ""));
		const rows = (this.data.summary_rows || []).filter((r) =>
			this.matchesSearch(r, ["sales_order", "customer", "work_orders", "invoices", "boms"])
		);
		this.$content.html(`
			<div class="apd-card">
				<div class="apd-card-head">
					<div>
						<span>${__("Sales Order Summary (Click any row to drill down)")}</span>
						<span class="text-muted small" style="margin-left:8px;">${rows.length} ${__("Orders")}</span>
					</div>
					<div style="display:flex;gap:6px;">
						<button type="button" class="btn btn-xs btn-default apd-jump" data-tab="detail">${__(
							"Switch to Item Breakdown"
						)}</button>
						<button type="button" class="btn btn-xs btn-default apd-open-report">${__(
							"Open Full Report"
						)}</button>
					</div>
				</div>
				<div class="table-responsive">
					<table class="table table-bordered table-hover table-condensed apd-table">
						<thead><tr>
							<th>${__("Sales Order / Customer")}</th>
							<th>${__("Status")}</th>
							<th>${__("Work Orders")}</th>
							<th class="text-right">${__("BOM Plan")}</th>
							<th class="text-right">${__("Actual Mfg")}</th>
							<th class="text-right">${__("Cost Var")}</th>
							<th class="text-right">${__("SO Value")}</th>
							<th class="text-right">${__("Invoiced")}</th>
							<th class="text-right">${__("Actual Profit")}</th>
							<th class="text-right">${__("Margin %")}</th>
							<th>${__("Linked Docs")}</th>
						</tr></thead>
						<tbody>${
							rows.length
								? rows
										.map((r) => {
											const varAmt = r.total_cost_variance;
											return `
										<tr class="apd-drill-row" data-so="${esc(r.sales_order)}" data-wo="${esc(
												r.sales_order ? "" : r.work_orders
											)}">
											<td>
												<b>${esc(r.sales_order || "Internal")}</b>
												<div class="text-muted small">${esc(r.customer)}</div>
											</td>
											<td>
												<span class="indicator-pill ${
													r.status === "Completed" ? "green" : r.is_delayed ? "red" : "blue"
												}">${esc(r.status)}</span>
											</td>
											<td class="small">${esc(r.work_orders)}</td>
											<td class="text-right">${this.fmtCurr(r.bom_total_cost)}</td>
											<td class="text-right">${
												r.actual_total_cost != null ? this.fmtCurr(r.actual_total_cost) : "—"
											}</td>
											<td class="text-right ${
												flt(varAmt) > 0.01 ? "text-danger" : flt(varAmt) < -0.01 ? "text-success" : ""
											}">${varAmt != null ? this.fmtCurr(varAmt) : "—"}</td>
											<td class="text-right">${r.selling_value != null ? this.fmtCurr(r.selling_value) : "—"}</td>
											<td class="text-right">${
												r.invoiced_revenue != null ? this.fmtCurr(r.invoiced_revenue) : "—"
											}</td>
											<td class="text-right ${flt(r.actual_profit) >= 0 ? "text-success" : "text-danger"}"><b>${
												r.actual_profit != null ? this.fmtCurr(r.actual_profit) : "—"
											}</b></td>
											<td class="text-right">${r.gross_margin_pct != null ? `${r.gross_margin_pct}%` : "—"}</td>
											<td class="small text-muted">
												${r.purchase_receipts ? `PR: ${esc(r.purchase_receipts)}<br>` : ""}
												${r.stock_entries ? `SE: ${esc(r.stock_entries)}<br>` : ""}
												${r.invoices ? `INV: ${esc(r.invoices)}` : ""}
											</td>
										</tr>`;
										})
										.join("")
								: `<tr><td colspan="11" class="text-center text-muted">${__("No matching orders.")}</td></tr>`
						}</tbody>
					</table>
				</div>
			</div>
		`);
		this.bindCommonEvents();
	}

	renderDetailTab() {
		const esc = (v) => frappe.utils.escape_html(cstr(v || ""));
		const rows = (this.data.detail_rows || []).filter((r) =>
			this.matchesSearch(r, ["work_order", "sales_order", "customer", "production_item", "item_name", "invoices"])
		);
		this.$content.html(`
			<div class="apd-card">
				<div class="apd-card-head">
					<div>
						<span>${__("Item / Work Order Breakdown (Click any row to drill down)")}</span>
						<span class="text-muted small" style="margin-left:8px;">${rows.length} ${__("Work Orders")}</span>
					</div>
					<div style="display:flex;gap:6px;">
						<button type="button" class="btn btn-xs btn-default apd-jump" data-tab="summary">${__(
							"Switch to Sales Order Summary"
						)}</button>
						<button type="button" class="btn btn-xs btn-default apd-open-report">${__(
							"Open Full Report"
						)}</button>
					</div>
				</div>
				<div class="table-responsive">
					<table class="table table-bordered table-hover table-condensed apd-table">
						<thead><tr>
							<th>${__("Work Order / Item")}</th>
							<th>${__("Sales Order")}</th>
							<th class="text-right">${__("Qty / Prod")}</th>
							<th class="text-right">${__("BOM Mat / Act")}</th>
							<th class="text-right">${__("JC Mins (P/A)")}</th>
							<th class="text-right">${__("JC Cost (P/A)")}</th>
							<th class="text-right">${__("Total Var")}</th>
							<th class="text-right">${__("Selling / Inv")}</th>
							<th class="text-right">${__("Actual Profit")}</th>
							<th class="text-right">${__("Margin %")}</th>
							<th>${__("Action")}</th>
						</tr></thead>
						<tbody>${
							rows.length
								? rows
										.map(
											(r) => `
										<tr class="apd-drill-row" data-wo="${esc(r.work_order)}">
											<td>
												<b>${esc(r.work_order)}</b> <span class="indicator-pill ${
												r.status === "Completed" ? "green" : r.is_delayed ? "red" : "blue"
											}">${esc(r.status)}</span>
												<div class="text-muted small">${esc(r.item_name)} (${esc(r.production_item)})</div>
											</td>
											<td>
												${esc(r.sales_order || "—")}
												<div class="text-muted small">${esc(r.customer)}</div>
											</td>
											<td class="text-right">${flt(r.produced_qty, 2)} / ${flt(r.qty, 2)}</td>
											<td class="text-right">
												${this.fmtCurr(r.bom_material_cost)}
												<div class="small">${
													r.actual_material_cost != null ? this.fmtCurr(r.actual_material_cost) : "—"
												}</div>
											</td>
											<td class="text-right">
												${flt(r.planned_mins, 0)}m
												<div class="small">${r.actual_mins != null ? `${flt(r.actual_mins, 0)}m` : "—"}</div>
											</td>
											<td class="text-right">
												${this.fmtCurr(r.bom_operating_cost)}
												<div class="small">${
													r.actual_operating_cost != null ? this.fmtCurr(r.actual_operating_cost) : "—"
												}</div>
											</td>
											<td class="text-right ${
												flt(r.total_cost_variance) > 0.01
													? "text-danger"
													: flt(r.total_cost_variance) < -0.01
													? "text-success"
													: ""
											}"><b>${
												r.total_cost_variance != null ? this.fmtCurr(r.total_cost_variance) : "—"
											}</b></td>
											<td class="text-right">
												${r.selling_value != null ? this.fmtCurr(r.selling_value) : "—"}
												<div class="text-muted small">${
													r.invoiced_revenue != null ? `Inv: ${this.fmtCurr(r.invoiced_revenue)}` : ""
												}</div>
											</td>
											<td class="text-right ${flt(r.actual_profit) >= 0 ? "text-success" : "text-danger"}"><b>${
												r.actual_profit != null ? this.fmtCurr(r.actual_profit) : "—"
											}</b></td>
											<td class="text-right">${r.gross_margin_pct != null ? `${r.gross_margin_pct}%` : "—"}</td>
											<td>
												<a href="/app/armoplast-production/${encodeURIComponent(
													r.work_order
												)}" target="_blank" class="btn btn-xs btn-default">${__("Open")}</a>
											</td>
										</tr>`
										)
										.join("")
								: `<tr><td colspan="11" class="text-center text-muted">${__("No Work Orders found.")}</td></tr>`
						}</tbody>
					</table>
				</div>
			</div>
		`);
		this.bindCommonEvents();
	}

	renderDelaysTab() {
		const esc = (v) => frappe.utils.escape_html(cstr(v || ""));
		const fmtD = (d) => (d ? frappe.datetime.str_to_user(d) : "—");
		let rows = (this.data.active_and_delayed || []).filter((r) =>
			this.matchesSearch(r, ["work_order", "sales_order", "customer", "item_name"])
		);
		if (this.state.delays_only) {
			rows = rows.filter((r) => r.is_delayed);
		}
		this.$content.html(`
			<div class="apd-card">
				<div class="apd-card-head">
					<div>
						<span>${__("Delays, Bottlenecks & Active Shop-Floor Work")}</span>
						<span class="text-muted small" style="margin-left:8px;">${rows.length} ${__("Open")}</span>
					</div>
					<label style="display:flex;align-items:center;gap:6px;font-weight:500;font-size:12px;margin:0;cursor:pointer;">
						<input type="checkbox" class="apd-delays-only" ${this.state.delays_only ? "checked" : ""}>
						${__("Show Delayed / At-Risk Only")}
					</label>
				</div>
				<div class="table-responsive">
					<table class="table table-bordered table-hover table-condensed apd-table">
						<thead><tr>
							<th>${__("Work Order")}</th>
							<th>${__("Customer / SO")}</th>
							<th>${__("Status & Progress")}</th>
							<th>${__("Planned Start / End")}</th>
							<th>${__("SO Delivery Date")}</th>
							<th>${__("Risk / Delay Reason")}</th>
							<th>${__("Action")}</th>
						</tr></thead>
						<tbody>${
							rows.length
								? rows
										.map((r) => {
											const reasons = [];
											if (r.days_overdue > 0) reasons.push(__("{0}d Overdue", [r.days_overdue]));
											if (r.schedule_slip) reasons.push(__("Planned End > SO Delivery"));
											if (r.shortage_count > 0) reasons.push(__("{0} Material Shortage(s)", [r.shortage_count]));
											return `
										<tr class="apd-drill-row" data-wo="${esc(r.work_order)}">
											<td><b>${esc(r.work_order)}</b><div class="text-muted small">${esc(r.item_name)}</div></td>
											<td>${esc(r.customer || "Internal")}<div class="text-muted small">${esc(r.sales_order)}</div></td>
											<td>
												<span class="indicator-pill ${r.status === "In Process" ? "orange" : "blue"}">${esc(
												r.status
											)}</span>
												<div class="small">${flt(r.produced_qty, 2)} / ${flt(r.qty, 2)} (${
												r.progress_pct
											}%) · ${cint(r.open_job_cards)} ${__("Open JC")}</div>
											</td>
											<td class="small">${esc(fmtD(r.planned_start_date))} → ${esc(fmtD(r.planned_end_date))}</td>
											<td class="small">
												<b>${esc(fmtD(r.so_delivery_date || r.expected_delivery_date))}</b>
												${
													r.days_remaining != null && r.days_remaining >= 0
														? `<div class="text-muted">${__("{0}d left", [r.days_remaining])}</div>`
														: ""
												}
											</td>
											<td>${
												reasons.length
													? reasons
															.map((rs) => `<span class="indicator-pill red" style="margin:2px;">${esc(rs)}</span>`)
															.join("")
													: `<span class="indicator-pill green">${__("On Track")}</span>`
											}</td>
											<td>
												<a href="/app/armoplast-production/${encodeURIComponent(
													r.work_order
												)}" target="_blank" class="btn btn-xs btn-primary">${__("Open Workspace")}</a>
											</td>
										</tr>`;
										})
										.join("")
								: `<tr><td colspan="7" class="text-center text-muted">${__(
										"No open or delayed Work Orders match."
								  )}</td></tr>`
						}</tbody>
					</table>
				</div>
			</div>
		`);
		this.$content.find(".apd-delays-only").on("change", (e) => {
			this.state.delays_only = $(e.currentTarget).is(":checked");
			this.renderDelaysTab();
		});
		this.bindCommonEvents();
	}

	renderForecastTab() {
		const esc = (v) => frappe.utils.escape_html(cstr(v || ""));
		const fmtD = (d) => (d ? frappe.datetime.str_to_user(d) : "—");
		const fc = (this.data && this.data.forecast) || {};
		const pendingSos = fc.pending_sales_orders || [];
		const matDem = fc.material_demand || [];
		const wsLoad = fc.workstation_load || [];

		this.$content.html(`
			<div class="apd-forecast-grid">
				<div class="apd-card">
					<div class="apd-card-head">
						<span>${__("Pending Sales Orders Pipeline & Work Order Status")}</span>
						<a href="/app/sales-order?docstatus=1&armo_wo_status=Work%20Order%20Not%20Created" target="_blank" class="btn btn-xs btn-default">${__(
							"Filter Unplanned SOs"
						)}</a>
					</div>
					<div class="table-responsive">
						<table class="table table-bordered table-condensed apd-table">
							<thead><tr>
								<th>${__("Sales Order")}</th><th>${__("Customer")}</th><th>${__("Delivery")}</th><th>${__(
									"WO Status"
							  )}</th><th class="text-right">${__("Pending Value")}</th>
							</tr></thead>
							<tbody>${
								pendingSos.length
									? pendingSos
											.map(
												(s) => `<tr>
												<td><a href="/app/sales-order/${encodeURIComponent(
													s.sales_order
												)}" target="_blank"><b>${esc(s.sales_order)}</b></a></td>
												<td>${esc(s.customer_name)}</td>
												<td class="small">${esc(fmtD(s.delivery_date))}</td>
												<td><span class="indicator-pill ${
													s.armo_wo_status === "Work Order Created"
														? "green"
														: s.armo_wo_status === "Partially Created"
														? "orange"
														: "red"
												}">${esc(s.armo_wo_status)}</span></td>
												<td class="text-right">${this.fmtCurr(s.pending_amount)}</td>
											</tr>`
											)
											.join("")
									: `<tr><td colspan="5" class="text-center text-muted">${__(
											"All active Sales Orders are fulfilled."
									  )}</td></tr>`
							}</tbody>
						</table>
					</div>
				</div>

				<div class="apd-card">
					<div class="apd-card-head">
						<span>${__("Workstation Capacity Forecast (Open Job Cards)")}</span>
					</div>
					<div class="table-responsive">
						<table class="table table-bordered table-condensed apd-table">
							<thead><tr>
								<th>${__("Workstation")}</th><th class="text-right">${__("Open JCs")}</th><th class="text-right">${__(
									"Remaining Hrs"
							  )}</th><th class="text-right">${__("Logged Hrs")}</th>
							</tr></thead>
							<tbody>${
								wsLoad.length
									? wsLoad
											.map(
												(w) => `<tr>
												<td><b>${esc(w.workstation)}</b></td>
												<td class="text-right">${w.open_cards}</td>
												<td class="text-right"><b>${w.remaining_hours} h</b></td>
												<td class="text-right text-muted">${w.logged_hours} h</td>
											</tr>`
											)
											.join("")
									: `<tr><td colspan="4" class="text-center text-muted">${__(
											"No workstation load recorded."
									  )}</td></tr>`
							}</tbody>
						</table>
					</div>
				</div>
			</div>

			<div class="apd-card">
				<div class="apd-card-head">
					<span>${__("Raw Material Demand Forecast (Open WOs + Unplanned SO BOMs vs Stock & Incoming POs)")}</span>
				</div>
				<div class="table-responsive">
					<table class="table table-bordered table-condensed apd-table">
						<thead><tr>
							<th>${__("Raw Material")}</th>
							<th class="text-right">${__("Open WO Need")}</th>
							<th class="text-right">${__("Unplanned SO Need")}</th>
							<th class="text-right">${__("Total Demand")}</th>
							<th class="text-right">${__("In Stock")}</th>
							<th class="text-right">${__("Incoming PR/PO")}</th>
							<th class="text-right">${__("Net Shortage")}</th>
						</tr></thead>
						<tbody>${
							matDem.length
								? matDem
										.map(
											(m) => `<tr>
											<td><b>${esc(m.item_name)}</b><div class="text-muted small">${esc(m.item_code)} · ${esc(
												m.uom
											)}</div></td>
											<td class="text-right">${m.open_wo_qty}</td>
											<td class="text-right">${m.pending_so_qty}</td>
											<td class="text-right"><b>${m.total_demand}</b></td>
											<td class="text-right">${m.in_stock}</td>
											<td class="text-right text-primary">${m.incoming_qty}</td>
											<td class="text-right">${
												m.net_shortage > 0
													? `<span class="indicator-pill red">${m.net_shortage}</span>`
													: `<span class="indicator-pill green">0</span>`
											}</td>
										</tr>`
										)
										.join("")
								: `<tr><td colspan="7" class="text-center text-muted">${__(
										"No upcoming material demand."
								  )}</td></tr>`
						}</tbody>
					</table>
				</div>
			</div>
		`);
		this.bindCommonEvents();
	}

	bindCommonEvents() {
		this.$content.find(".apd-jump").on("click", (e) => {
			this.state.tab = $(e.currentTarget).data("tab");
			this.renderTabs();
			this.renderActiveTab();
		});
		this.$content.find(".apd-open-report").on("click", () => {
			frappe.set_route("query-report", "Work Order Costing and Variance");
		});
		this.$content.find(".apd-drill-row").on("click", (e) => {
			if ($(e.target).closest("a, button").length) return;
			const wo = $(e.currentTarget).data("wo");
			const so = $(e.currentTarget).data("so");
			this.openDrilldown(wo || null, so || null);
		});
	}

	openDrilldown(workOrder, salesOrder) {
		this.$backdrop.fadeIn(120);
		this.$drawer.show().attr("aria-hidden", "false").html(`
			<div class="ap-loading text-muted">${__("Loading cost & variance drill-down...")}</div>
		`);

		frappe.call({
			method: "armoplast.manufacturing.dashboard.get_order_drilldown",
			args: {
				work_order: workOrder || undefined,
				sales_order: salesOrder || undefined,
			},
			callback: (r) => {
				const d = r.message;
				if (!d) return;
				this.renderDrawer(d, workOrder, salesOrder);
			},
		});
	}

	renderDrawer(d, workOrder, salesOrder) {
		const esc = (v) => frappe.utils.escape_html(cstr(v || ""));
		const docs = d.documents || {};
		const docPills = (list, routePrefix, labelPrefix) =>
			(list || [])
				.map(
					(id) =>
						`<a href="/app/${routePrefix}/${encodeURIComponent(
							id
						)}" target="_blank" class="apd-doc-chip">${esc(labelPrefix)}: ${esc(id)}</a>`
				)
				.join("");

		const allDocsHtml = [
			docPills(docs.sales_order, "sales-order", "SO"),
			docPills(docs.work_orders, "work-order", "WO"),
			docPills(docs.material_requests, "material-request", "MR"),
			docPills(docs.purchase_receipts, "purchase-receipt", "PR"),
			docPills(docs.stock_entries, "stock-entry", "SE"),
			docPills(docs.delivery_notes, "delivery-note", "DN"),
			docPills(docs.invoices, "sales-invoice", "INV"),
		]
			.filter(Boolean)
			.join("");

		const primaryWo = workOrder || (docs.work_orders && docs.work_orders[0]);
		const title = workOrder || salesOrder || __("Order Drill-Down");

		this.$drawer.html(`
			<div class="apd-drawer-head">
				<div>
					<h4 style="margin:0;font-weight:700;">${esc(title)}</h4>
					<div class="text-muted small">${__("BOM Planned vs Actual Materials, Job Cards & Documents")}</div>
				</div>
				<button type="button" class="btn btn-xs btn-default apd-close-drawer">×</button>
			</div>
			<div class="apd-drawer-actions">
				${
					primaryWo
						? `<a href="/app/armoplast-production/${encodeURIComponent(
								primaryWo
						  )}" target="_blank" class="btn btn-xs btn-primary">${__("Open Production Workspace")}</a>`
						: ""
				}
				<button type="button" class="btn btn-xs btn-default apd-drawer-report">${__(
					"Open Costing Report"
				)}</button>
			</div>

			<div class="apd-drawer-sec">
				<div class="apd-sec-title">${__("Linked Documents")}</div>
				<div class="apd-doc-chips">${
					allDocsHtml || `<span class="text-muted small">${__("No linked documents")}</span>`
				}</div>
			</div>

			<div class="apd-drawer-sec">
				<div class="apd-sec-title">${__("Materials: BOM Planned vs Actual Consumed")}</div>
				<div class="table-responsive">
					<table class="table table-bordered table-condensed apd-table">
						<thead><tr>
							<th>${__("Item")}</th><th class="text-right">${__("Plan Qty/Cost")}</th><th class="text-right">${__(
								"Act Qty/Cost"
						  )}</th><th class="text-right">${__("Cost Var")}</th>
						</tr></thead>
						<tbody>${(d.materials || [])
							.map(
								(m) => `<tr>
								<td><b>${esc(m.item_name)}</b><div class="text-muted small">${esc(m.item_code)}</div></td>
								<td class="text-right">${m.planned_qty}<div class="small text-muted">${this.fmtCurr(
									m.planned_cost
								)}</div></td>
								<td class="text-right">${m.actual_qty}<div class="small">${this.fmtCurr(m.actual_cost)}</div></td>
								<td class="text-right ${
									m.cost_variance > 0.01 ? "text-danger" : m.cost_variance < -0.01 ? "text-success" : ""
								}"><b>${this.fmtCurr(m.cost_variance)}</b></td>
							</tr>`
							)
							.join("")}</tbody>
					</table>
				</div>
			</div>

			<div class="apd-drawer-sec">
				<div class="apd-sec-title">${__("Operations / Job Cards: Planned vs Actual")}</div>
				<div class="table-responsive">
					<table class="table table-bordered table-condensed apd-table">
						<thead><tr>
							<th>${__("Operation / JC")}</th><th class="text-right">${__("Mins (P/A)")}</th><th class="text-right">${__(
								"Cost (P/A)"
						  )}</th><th class="text-right">${__("Var")}</th>
						</tr></thead>
						<tbody>${
							(d.operations || []).length
								? (d.operations || [])
										.map(
											(o) => `<tr>
											<td>
												<a href="/app/job-card/${encodeURIComponent(o.job_card)}" target="_blank"><b>${esc(
												o.operation
											)}</b></a>
												<div class="text-muted small">${esc(o.workstation)} · ${esc(o.status)}</div>
											</td>
											<td class="text-right">${o.planned_mins} / <b>${o.actual_mins}</b></td>
											<td class="text-right">${this.fmtCurr(o.planned_cost)} / ${this.fmtCurr(o.actual_cost)}</td>
											<td class="text-right ${
												o.cost_variance > 0.01 ? "text-danger" : o.cost_variance < -0.01 ? "text-success" : ""
											}">${this.fmtCurr(o.cost_variance)}</td>
										</tr>`
										)
										.join("")
								: `<tr><td colspan="4" class="text-center text-muted">${__(
										"No Job Card operations."
								  )}</td></tr>`
						}</tbody>
					</table>
				</div>
			</div>
		`);

		this.$drawer.find(".apd-close-drawer").on("click", () => this.closeDrawer());
		this.$drawer.find(".apd-drawer-report").on("click", () => {
			this.closeDrawer();
			frappe.set_route(
				"query-report",
				"Work Order Costing and Variance",
				workOrder ? { work_order: workOrder } : salesOrder ? { sales_order: salesOrder } : {}
			);
		});
	}

	closeDrawer() {
		this.$drawer.hide().attr("aria-hidden", "true");
		this.$backdrop.fadeOut(100);
	}
}
