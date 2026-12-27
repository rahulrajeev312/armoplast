frappe.pages["armoplast-production"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("Armoplast Production"),
		single_column: true,
	});

	new ArmoplastProductionBoard(page);
};

class ArmoplastProductionBoard {
	constructor(page) {
		this.page = page;
		this.state = {
			date_filter: "this_week",
			from_date: "",
			to_date: "",
			status: "open",
			search: "",
		};
		this.data = { work_orders: [], kpis: {} };
		this.searchTimer = null;

		this.setupActions();
		this.renderShell();
		frappe.require("/assets/armoplast/js/work_order_quick_manufacture.js");
		this.refresh();
	}

	setupActions() {
		this.page.set_primary_action(
			__("From Sales Orders"),
			() => {
				frappe.set_route("List", "Sales Order", { docstatus: 1 });
			},
			"add"
		);
		this.page.set_secondary_action(__("Refresh"), () => this.refresh(), "refresh");
	}

	renderShell() {
		const $main = $(this.page.main);
		$main.html(`
			<div class="ap-prod-shell">
				<div class="ap-prod-kpis"></div>

				<div class="ap-prod-toolbar">
					<div class="ap-date-pills" role="tablist"></div>
					<div class="ap-toolbar-controls">
						<div class="ap-custom-dates" style="display:none;">
							<input type="date" class="form-control input-sm ap-from-date" title="${__(
								"From Date"
							)}">
							<span class="text-muted">→</span>
							<input type="date" class="form-control input-sm ap-to-date" title="${__(
								"To Date"
							)}">
						</div>
						<select class="ap-status-select">
							<option value="open">${__("Open Orders")}</option>
							<option value="draft">${__("Draft")}</option>
							<option value="in_process">${__("In Process")}</option>
							<option value="completed">${__("Completed")}</option>
							<option value="all">${__("All Statuses")}</option>
						</select>
						<div class="ap-search-wrap">
							<input type="search" class="form-control input-sm ap-search-input"
								placeholder="${__("Search WO, SO, Customer, Item...")}">
						</div>
					</div>
				</div>

				<div class="ap-prod-meta"></div>
				<div class="ap-prod-groups"></div>
			</div>
		`);

		this.$kpis = $main.find(".ap-prod-kpis");
		this.$pills = $main.find(".ap-date-pills");
		this.$customDates = $main.find(".ap-custom-dates");
		this.$fromDate = $main.find(".ap-from-date");
		this.$toDate = $main.find(".ap-to-date");
		this.$status = $main.find(".ap-status-select");
		this.$search = $main.find(".ap-search-input");
		this.$meta = $main.find(".ap-prod-meta");
		this.$groups = $main.find(".ap-prod-groups");

		this.bindToolbarEvents();
		this.renderDatePills();
	}

	bindToolbarEvents() {
		this.$status.on("change", () => {
			this.state.status = this.$status.val();
			this.refresh();
		});

		this.$fromDate.on("change", () => {
			this.state.from_date = this.$fromDate.val();
			if (this.state.date_filter === "custom") this.refresh();
		});

		this.$toDate.on("change", () => {
			this.state.to_date = this.$toDate.val();
			if (this.state.date_filter === "custom") this.refresh();
		});

		this.$search.on("input", () => {
			clearTimeout(this.searchTimer);
			this.searchTimer = setTimeout(() => {
				this.state.search = this.$search.val().trim();
				this.refresh();
			}, 250);
		});
	}

	renderDatePills() {
		const presets = [
			{ id: "this_week", label: __("This Week") },
			{ id: "today", label: __("Today") },
			{ id: "upcoming", label: __("Upcoming") },
			{ id: "overdue", label: __("Overdue") },
			{ id: "unscheduled", label: __("Unscheduled") },
			{ id: "all", label: __("All") },
			{ id: "custom", label: __("Custom Range") },
		];
		this.$pills.html(
			presets
				.map(
					(p) => `
				<button type="button" class="ap-pill ${
					this.state.date_filter === p.id ? "is-active" : ""
				}" data-filter="${p.id}">
					${frappe.utils.escape_html(p.label)}
				</button>`
				)
				.join("")
		);
		this.$pills.find(".ap-pill").on("click", (e) => {
			const filter = $(e.currentTarget).data("filter");
			this.state.date_filter = filter;
			this.$customDates.toggle(filter === "custom");
			this.renderDatePills();
			this.refresh();
		});
	}

	refresh() {
		this.$groups.html(`
			<div class="ap-loading text-muted">${__("Loading production schedule...")}</div>
		`);
		frappe.call({
			method: "armoplast.manufacturing.schedule.get_production_schedule",
			args: {
				date_filter: this.state.date_filter,
				from_date: this.state.from_date || undefined,
				to_date: this.state.to_date || undefined,
				status: this.state.status,
				search: this.state.search || undefined,
			},
			callback: (r) => {
				this.data = r.message || { work_orders: [], kpis: {} };
				this.renderKpis();
				this.renderMeta();
				this.renderGroups();
			},
			error: () => {
				this.$groups.html(
					`<div class="ap-empty">${__("Unable to load production schedule.")}</div>`
				);
			},
		});
	}

	renderKpis() {
		const kpis = this.data.kpis || {};
		const cards = [
			{
				label: __("Planned This Week"),
				value: cint(kpis.this_week),
				filter: "this_week",
				tone: "blue",
			},
			{
				label: __("In Process"),
				value: cint(kpis.in_process),
				status: "in_process",
				tone: "orange",
			},
			{
				label: __("Overdue"),
				value: cint(kpis.overdue),
				filter: "overdue",
				tone: cint(kpis.overdue) > 0 ? "red" : "gray",
			},
			{
				label: __("Unscheduled"),
				value: cint(kpis.unscheduled),
				filter: "unscheduled",
				tone: "gray",
			},
		];
		this.$kpis.html(
			cards
				.map(
					(c, idx) => `
				<button type="button" class="ap-kpi-card tone-${c.tone}" data-idx="${idx}">
					<span class="ap-kpi-label">${frappe.utils.escape_html(c.label)}</span>
					<span class="ap-kpi-value">${c.value}</span>
				</button>`
				)
				.join("")
		);
		this.$kpis.find(".ap-kpi-card").on("click", (e) => {
			const c = cards[cint($(e.currentTarget).data("idx"))];
			if (c.filter) {
				this.state.date_filter = c.filter;
				this.state.status = "open";
				this.$status.val("open");
				this.$customDates.hide();
				this.renderDatePills();
			} else if (c.status) {
				this.state.date_filter = "all";
				this.state.status = c.status;
				this.$status.val(c.status);
				this.$customDates.hide();
				this.renderDatePills();
			}
			this.refresh();
		});
	}

	renderMeta() {
		const count = (this.data.work_orders || []).length;
		const weekLabel =
			this.data.week_start && this.data.week_end
				? `${frappe.datetime.str_to_user(
						this.data.week_start
				  )} – ${frappe.datetime.str_to_user(this.data.week_end)}`
				: "";
		this.$meta.html(`
			<span><b>${count}</b> ${count === 1 ? __("Work Order") : __("Work Orders")}</span>
			${
				this.state.date_filter === "this_week" && weekLabel
					? `<span class="text-muted">· ${__("Week")}: ${frappe.utils.escape_html(
							weekLabel
					  )}</span>`
					: ""
			}
		`);
	}

	renderGroups() {
		const rows = this.data.work_orders || [];
		if (!rows.length) {
			this.$groups.html(`
				<div class="ap-empty">
					<div style="font-weight:600;margin-bottom:4px;">${__(
						"No Work Orders match this view"
					)}</div>
					<div class="text-muted">${__(
						"Try switching to All / Unscheduled, or create a scheduled Work Order from a Sales Order."
					)}</div>
				</div>
			`);
			return;
		}

		const groups = [];
		const byKey = new Map();
		rows.forEach((wo) => {
			const dayKey = wo.planned_start_day || "__unscheduled__";
			if (!byKey.has(dayKey)) {
				const group = {
					key: dayKey,
					label: this.formatDayHeader(dayKey),
					items: [],
				};
				byKey.set(dayKey, group);
				groups.push(group);
			}
			byKey.get(dayKey).items.push(wo);
		});

		this.$groups.html(
			groups
				.map(
					(g) => `
				<section class="ap-date-group">
					<div class="ap-date-header">
						<span class="ap-date-title">${frappe.utils.escape_html(g.label)}</span>
						<span class="ap-date-count">${g.items.length}</span>
					</div>
					<div class="ap-card-grid">
						${g.items.map((wo) => this.renderCard(wo)).join("")}
					</div>
				</section>`
				)
				.join("")
		);

		this.bindCardEvents();
	}

	formatDayHeader(dayKey) {
		if (dayKey === "__unscheduled__") return __("Unscheduled (Needs Dates)");
		const today = this.data.today || frappe.datetime.get_today();
		const tomorrow = frappe.datetime.add_days(today, 1);
		const formatted = frappe.datetime.str_to_user(dayKey);
		const weekday = frappe.datetime.str_to_obj(dayKey).toLocaleDateString(undefined, {
			weekday: "short",
		});
		if (dayKey === today) return `${__("Today")} · ${weekday}, ${formatted}`;
		if (dayKey === tomorrow) return `${__("Tomorrow")} · ${weekday}, ${formatted}`;
		return `${weekday}, ${formatted}`;
	}

	statusTone(wo) {
		if (wo.docstatus === 0) return "gray";
		if (wo.status === "Completed") return "green";
		if (wo.status === "In Process") return "orange";
		if (wo.status === "Not Started") return "blue";
		return "gray";
	}

	renderCard(wo) {
		const esc = (v) => frappe.utils.escape_html(cstr(v || ""));
		const fmtDate = (d) => (d ? frappe.datetime.str_to_user(d) : "—");
		const closed =
			wo.docstatus === 2 ||
			["Completed", "Stopped", "Closed", "Cancelled"].includes(wo.status);

		const pct = Math.min(100, Math.max(0, Math.round(flt(wo.progress_pct))));
		const soDelivery = wo.sales_order_delivery_date;
		const endDay = (wo.planned_end_date || "").slice(0, 10);
		const missesSoDate = Boolean(soDelivery && endDay && endDay > soDelivery);

		return `
		<article class="ap-prod-card ${wo.is_overdue ? "is-overdue" : ""}" data-wo="${esc(wo.name)}">
			<div class="ap-card-top">
				<div class="ap-card-ids">
					<a href="/app/work-order/${encodeURIComponent(wo.name)}" class="ap-wo-link">${esc(
			wo.name
		)}</a>
					${
						wo.is_overdue
							? `<span class="indicator-pill red">${__("Overdue")}</span>`
							: ""
					}
				</div>
				<span class="indicator-pill ${this.statusTone(wo)}">${esc(
			wo.docstatus === 0 ? __("Draft") : wo.status
		)}</span>
			</div>

			<div class="ap-card-item">
				<div class="ap-item-name" title="${esc(wo.item_name)}">${esc(
			wo.item_name || wo.production_item
		)}</div>
				<div class="ap-item-sub text-muted">
					${esc(wo.production_item)}
					${wo.bom_no ? ` · ${esc(wo.bom_no)}` : ""}
				</div>
			</div>

			<div class="ap-card-customer">
				${
					wo.customer_name || wo.customer
						? `<span class="ap-cust-name">${esc(wo.customer_name || wo.customer)}</span>`
						: `<span class="text-muted">${__("Internal / Stock Order")}</span>`
				}
				${
					wo.sales_order
						? `<a href="/app/sales-order/${encodeURIComponent(
								wo.sales_order
						  )}" class="ap-so-link">${esc(wo.sales_order)}</a>`
						: ""
				}
			</div>

			<div class="ap-card-progress">
				<div class="ap-progress-row">
					<span>${__("Progress")}: <b>${flt(wo.produced_qty, 2)}</b> / ${flt(
			wo.qty,
			2
		)} ${esc(wo.stock_uom || "")}</span>
					<span>${pct}%</span>
				</div>
				<div class="progress" style="height:6px;margin:4px 0 0;">
					<div class="progress-bar ${pct >= 100 ? "bg-success" : ""}" style="width:${pct}%;"></div>
				</div>
			</div>

			<div class="ap-dates-grid">
				<div class="ap-date-cell">
					<span class="ap-date-lbl">${__("Planned Start")}</span>
					<span class="ap-date-val">${esc(fmtDate(wo.planned_start_day))}</span>
				</div>
				<div class="ap-date-cell">
					<span class="ap-date-lbl">${__("Planned End")}</span>
					<span class="ap-date-val">${esc(fmtDate(endDay))}</span>
				</div>
				<div class="ap-date-cell">
					<span class="ap-date-lbl">${__("WO Exp. Delivery")}</span>
					<span class="ap-date-val">${esc(fmtDate(wo.expected_delivery_date))}</span>
				</div>
				<div class="ap-date-cell ${missesSoDate ? "is-warn" : ""}">
					<span class="ap-date-lbl">${__("SO Delivery Date")}</span>
					<span class="ap-date-val">${esc(fmtDate(soDelivery))}</span>
				</div>
			</div>

			<div class="ap-card-footer">
				<div class="ap-card-tags text-muted">
					<span>${wo.skip_transfer ? __("Direct FG") : __("WIP Flow")}</span>
					${
						cint(wo.open_job_cards) > 0
							? `<span>· ${cint(wo.open_job_cards)} ${__("Open JC")}</span>`
							: ""
					}
				</div>
				<div class="ap-card-actions">
					<button type="button" class="btn btn-xs btn-default ap-btn-dates" data-wo="${esc(
						wo.name
					)}">
						${__("Edit Dates")}
					</button>
					${
						closed
							? ""
							: `<button type="button" class="btn btn-xs btn-primary ap-btn-complete" data-wo="${esc(
									wo.name
							  )}">
								${__("Complete")}
							</button>`
					}
				</div>
			</div>
		</article>`;
	}

	bindCardEvents() {
		const byName = new Map((this.data.work_orders || []).map((w) => [w.name, w]));

		this.$groups.find(".ap-btn-dates").on("click", (e) => {
			const name = $(e.currentTarget).data("wo");
			const wo = byName.get(name);
			if (!wo) return;
			this.openEditDatesDialog(wo);
		});

		this.$groups.find(".ap-btn-complete").on("click", (e) => {
			const name = $(e.currentTarget).data("wo");
			frappe.require("/assets/armoplast/js/work_order_quick_manufacture.js", () => {
				if (window.armoplast && armoplast.open_quick_manufacture) {
					armoplast.open_quick_manufacture(name, () => this.refresh());
				}
			});
		});
	}

	openEditDatesDialog(wo) {
		const d = new frappe.ui.Dialog({
			title: __("Schedule Dates — {0}", [wo.name]),
			fields: [
				{
					fieldtype: "Datetime",
					fieldname: "planned_start_date",
					label: __("Planned Start Date"),
					default: wo.planned_start_date || frappe.datetime.now_datetime(),
				},
				{
					fieldtype: "Datetime",
					fieldname: "planned_end_date",
					label: __("Planned End Date"),
					default: wo.planned_end_date || "",
				},
				{
					fieldtype: "Date",
					fieldname: "expected_delivery_date",
					label: __("WO Expected Delivery Date"),
					default: wo.expected_delivery_date || wo.sales_order_delivery_date || "",
					description: wo.sales_order_delivery_date
						? __("Sales Order Delivery Date: {0}", [
								frappe.datetime.str_to_user(wo.sales_order_delivery_date),
						  ])
						: "",
				},
			],
			primary_action_label: __("Save Dates"),
			primary_action: (values) => {
				frappe.call({
					method: "armoplast.manufacturing.schedule.update_work_order_dates",
					type: "POST",
					args: {
						work_order: wo.name,
						planned_start_date: values.planned_start_date || "",
						planned_end_date: values.planned_end_date || "",
						expected_delivery_date: values.expected_delivery_date || "",
					},
					freeze: true,
					callback: () => {
						d.hide();
						frappe.show_alert({
							message: __("Dates updated for {0}", [wo.name]),
							indicator: "green",
						});
						this.refresh();
					},
				});
			},
		});
		d.show();
	}
}
