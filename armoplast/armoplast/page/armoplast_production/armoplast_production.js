frappe.pages["armoplast-production"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("Armoplast Production"),
		single_column: true,
	});

	wrapper.__ap_controller = new ArmoplastProductionController(page);
};

frappe.pages["armoplast-production"].on_page_show = function (wrapper) {
	if (wrapper.__ap_controller) {
		wrapper.__ap_controller.syncRoute();
	}
};

class ArmoplastProductionController {
	constructor(page) {
		this.page = page;
		this.activeView = null;
		this.currentKey = null;
		this.syncRoute();
	}

	syncRoute() {
		const route = frappe.get_route() || [];
		const workOrder = route[1] ? decodeURIComponent(route[1]) : "";
		const viewKey = workOrder ? `detail:${workOrder}` : "board";

		if (this.currentKey === viewKey && this.activeView) {
			if (typeof this.activeView.refreshLive === "function") {
				this.activeView.refreshLive(true);
			}
			return;
		}

		if (this.activeView && typeof this.activeView.destroy === "function") {
			this.activeView.destroy();
		}

		this.currentKey = viewKey;
		$(this.page.main).empty();
		this.page.clear_actions();

		if (workOrder) {
			this.page.set_title(__("Production — {0}", [workOrder]));
			this.activeView = new ArmoplastWorkOrderWorkspace(this.page, workOrder);
		} else {
			this.page.set_title(__("Armoplast Production"));
			this.activeView = new ArmoplastProductionBoard(this.page);
		}
	}
}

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
		this.refresh();
	}

	destroy() {
		clearTimeout(this.searchTimer);
	}

	setupActions() {
		this.page.set_primary_action(
			__("From Sales Orders"),
			() =>
				frappe.set_route("List", "Sales Order", {
					docstatus: 1,
					armo_wo_status: "Work Order Not Created",
				}),
			"add"
		);
		this.page.set_secondary_action(__("Refresh"), () => this.refresh(), "refresh");
		this.page.add_inner_button(__("Production Dashboard"), () => {
			frappe.set_route("armoplast-production-dashboard");
		});
		this.page.add_inner_button(__("Costing & Profit Report"), () => {
			frappe.set_route("query-report", "Work Order Costing and Variance");
		});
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
			{ label: __("Planned This Week"), value: cint(kpis.this_week), filter: "this_week", tone: "blue" },
			{ label: __("In Process"), value: cint(kpis.in_process), status: "in_process", tone: "orange" },
			{ label: __("Overdue"), value: cint(kpis.overdue), filter: "overdue", tone: cint(kpis.overdue) > 0 ? "red" : "gray" },
			{ label: __("Unscheduled"), value: cint(kpis.unscheduled), filter: "unscheduled", tone: "gray" },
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
				? `${frappe.datetime.str_to_user(this.data.week_start)} – ${frappe.datetime.str_to_user(
						this.data.week_end
				  )}`
				: "";
		this.$meta.html(`
			<span><b>${count}</b> ${count === 1 ? __("Work Order") : __("Work Orders")}</span>
			${
				this.state.date_filter === "this_week" && weekLabel
					? `<span class="text-muted">· ${__("Week")}: ${frappe.utils.escape_html(weekLabel)}</span>`
					: ""
			}
			<span class="text-muted">· ${__("Click any card to open production details in a new tab")}</span>
		`);
	}

	renderGroups() {
		const rows = this.data.work_orders || [];
		if (!rows.length) {
			this.$groups.html(`
				<div class="ap-empty">
					<div style="font-weight:600;margin-bottom:4px;">${__("No Work Orders match this view")}</div>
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
				const group = { key: dayKey, label: this.formatDayHeader(dayKey), items: [] };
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
			wo.docstatus === 2 || ["Completed", "Stopped", "Closed", "Cancelled"].includes(wo.status);

		const pct = Math.min(100, Math.max(0, Math.round(flt(wo.progress_pct))));
		const soDelivery = wo.sales_order_delivery_date;
		const endDay = (wo.planned_end_date || "").slice(0, 10);
		const missesSoDate = Boolean(soDelivery && endDay && endDay > soDelivery);
		const detailUrl = `/app/armoplast-production/${encodeURIComponent(wo.name)}`;

		return `
		<article class="ap-prod-card ap-clickable-card ${wo.is_overdue ? "is-overdue" : ""}" data-wo="${esc(
			wo.name
		)}" data-url="${esc(detailUrl)}">
			<div class="ap-card-top">
				<div class="ap-card-ids">
					<a href="${esc(detailUrl)}" target="_blank" class="ap-wo-link">${esc(wo.name)}</a>
					${wo.is_overdue ? `<span class="indicator-pill red">${__("Overdue")}</span>` : ""}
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
						  )}" target="_blank" class="ap-so-link">${esc(wo.sales_order)}</a>`
						: ""
				}
			</div>

			<div class="ap-card-progress">
				<div class="ap-progress-row">
					<span>${__("Progress")}: <b>${flt(wo.produced_qty, 2)}</b> / ${flt(wo.qty, 2)} ${esc(
			wo.stock_uom || ""
		)}</span>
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
					${cint(wo.open_job_cards) > 0 ? `<span>· ${cint(wo.open_job_cards)} ${__("Open JC")}</span>` : ""}
				</div>
				<div class="ap-card-actions">
					<button type="button" class="btn btn-xs btn-default ap-btn-dates" data-wo="${esc(
						wo.name
					)}">${__("Edit Dates")}</button>
					<a href="${esc(detailUrl)}" target="_blank" class="btn btn-xs ${
			closed ? "btn-default" : "btn-primary"
		} ap-btn-open">
						${closed ? __("View Details") : __("Open & Manufacture")}
					</a>
				</div>
			</div>
		</article>`;
	}

	bindCardEvents() {
		const byName = new Map((this.data.work_orders || []).map((w) => [w.name, w]));

		this.$groups.find(".ap-clickable-card").on("click", (e) => {
			if ($(e.target).closest("a, button").length) return;
			const url = $(e.currentTarget).data("url");
			if (url) window.open(url, "_blank");
		});

		this.$groups.find(".ap-btn-dates").on("click", (e) => {
			e.stopPropagation();
			const name = $(e.currentTarget).data("wo");
			const wo = byName.get(name);
			if (wo) this.openEditDatesDialog(wo);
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

class ArmoplastWorkOrderWorkspace {
	constructor(page, workOrder) {
		this.page = page;
		this.workOrderName = workOrder;
		this.data = null;
		this.materials = [];
		this.workstations = [];
		this.selectedEmployees = [];
		this.timeMode = "Total Batch Time (mins)";
		this.producedQty = 0;
		this.baseProducedQty = 1;
		this.finishedAt = frappe.datetime.now_datetime();
		this.fgWarehouse = "";
		this.skipTransfer = 1;
		this.flashedItems = new Set();
		this.isSubmitting = false;
		this.pollTimer = null;
		this.saveTimer = null;
		this.isSaving = false;
		this.hasDirtyDraft = false;
		this.lastSavedAt = null;

		this.$main = $(this.page.main);
		this.$main.html(`<div class="ap-loading text-muted">${__("Loading Work Order workspace...")}</div>`);

		this.bindRealtime();
		this.loadFull();
	}

	destroy() {
		clearInterval(this.pollTimer);
		clearTimeout(this.saveTimer);
		if (this.hasDirtyDraft && !this.isSubmitting) {
			this.saveDraft(true);
		}
		if (this._realtimeHandler) {
			frappe.realtime.off("armoplast_production_stock_updated", this._realtimeHandler);
		}
		if (this._focusHandler) {
			window.removeEventListener("focus", this._focusHandler);
			document.removeEventListener("visibilitychange", this._focusHandler);
		}
		if (this._unloadHandler) {
			window.removeEventListener("beforeunload", this._unloadHandler);
		}
	}

	bindRealtime() {
		this._realtimeHandler = (payload) => {
			if (!payload) return;
			const wos = payload.work_orders || [];
			const itemCodes = new Set(this.materials.map((m) => m.item_code));
			const touchesItem = (payload.items || []).some((ic) => itemCodes.has(ic));
			if (wos.includes(this.workOrderName) || touchesItem || !wos.length) {
				this.refreshLive(true);
			}
		};
		frappe.realtime.on("armoplast_production_stock_updated", this._realtimeHandler);

		this._focusHandler = () => {
			if (!document.hidden) {
				this.refreshLive(true);
			}
		};
		window.addEventListener("focus", this._focusHandler);
		document.addEventListener("visibilitychange", this._focusHandler);

		this._unloadHandler = () => {
			if (this.hasDirtyDraft && !this.isSubmitting) {
				this.saveDraft(true);
			}
		};
		window.addEventListener("beforeunload", this._unloadHandler);

		this.pollTimer = setInterval(() => {
			if (!document.hidden && !this.isSubmitting) {
				this.refreshLive(true);
			}
		}, 10000);
	}

	setupActions() {
		this.page.clear_actions();
		const wo = (this.data && this.data.work_order) || {};
		if (!wo.is_closed && wo.docstatus < 2) {
			this.page.set_primary_action(
				__("Submit & Complete Production"),
				() => this.submitProduction(),
				"check"
			);
			this.page.add_inner_button(__("Save Draft"), () => this.saveDraft(false));
		}
		this.page.set_secondary_action(
			__("Refresh Stock"),
			() => this.refreshLive(false),
			"refresh"
		);
		this.page.add_inner_button(__("← Production Board"), () => {
			frappe.set_route("armoplast-production");
		});
		this.page.add_inner_button(__("Open Work Order Form"), () => {
			window.open(`/app/work-order/${encodeURIComponent(this.workOrderName)}`, "_blank");
		});
	}

	loadFull() {
		frappe.call({
			method: "armoplast.manufacturing.quick_manufacture.get_manufacture_entry",
			args: { work_order: this.workOrderName },
			callback: (r) => {
				if (!r.message) return;
				this.data = r.message;
				const wo = this.data.work_order || {};
				const draft = (!wo.is_closed && this.data.draft) || null;
				this.baseProducedQty = flt(wo.remaining_qty || wo.qty || 1, 3);
				this.producedQty = draft && flt(draft.produced_qty) > 0 ? flt(draft.produced_qty, 3) : this.baseProducedQty;
				this.finishedAtCustom = Boolean(draft && draft.finished_at_custom);
				this.finishedAt =
					this.finishedAtCustom && draft && draft.finished_at
						? draft.finished_at
						: this.data.suggested_finished_at || this.data.now || frappe.datetime.now_datetime();
				this.fgWarehouse = (draft && draft.fg_warehouse) || wo.fg_warehouse || "";
				this.skipTransfer = draft && draft.skip_transfer !== undefined ? cint(draft.skip_transfer) : cint(wo.skip_transfer);
				const rawMode = (draft && draft.time_entry_mode) || "";
				this.timeMode = rawMode.includes("Per Unit")
					? "Per Unit Hours (hrs × Qty)"
					: "Total Batch Hours (hrs)";
				this.selectedEmployees = (draft && Array.isArray(draft.employees)) ? [...draft.employees] : [];
				this.lastSavedAt = (draft && draft.saved_at) || null;
				this.hasDirtyDraft = false;

				const wsCfg = this.data.workstation_config || {};
				const inh = wsCfg.inhouse || {};
				const out = wsCfg.outsource || {};
				const cardLabels = (this.data.workstations || [])
					.flatMap((w) => w.cards || [])
					.map((c) => (typeof c === "string" ? c : c && (c.operation ? `${c.name} (${c.operation})` : c.name)))
					.filter(Boolean);
				const plannedHrs = flt(wsCfg.planned_hours, 3);
				const draftWsMap = new Map(
					((draft && draft.workstations) || []).map((w) => [w.role || w.workstation || "", w])
				);
				const legacyHasRole = draft && Array.isArray(draft.workstations) && draft.workstations.some((w) => w.role);
				const legacyTotalHrs =
					draft && Array.isArray(draft.workstations) && !legacyHasRole
						? draft.workstations.reduce(
								(sum, w) =>
									sum +
									(w.skip
										? 0
										: "entered_hours" in w
										? flt(w.entered_hours)
										: flt(w.entered_minutes) / 60),
								0
						  )
						: null;

				const savedInh = draftWsMap.get("inhouse") || draftWsMap.get(inh.workstation || "");
				const savedOut = draftWsMap.get("outsource") || draftWsMap.get(out.workstation || "");
				const inhDefaultHrs =
					savedInh != null
						? "entered_hours" in savedInh
							? flt(savedInh.entered_hours, 3)
							: flt(flt(savedInh.entered_minutes) / 60, 3)
						: legacyTotalHrs != null
						? flt(legacyTotalHrs, 3)
						: plannedHrs;
				const outDefaultHrs =
					savedOut != null
						? "entered_hours" in savedOut
							? flt(savedOut.entered_hours, 3)
							: flt(flt(savedOut.entered_minutes) / 60, 3)
						: 0;

				this.workstations = [
					{
						role: "inhouse",
						label: __("In House"),
						badge: __("Default"),
						workstation: inh.workstation || "In House",
						hour_rate: flt(inh.hour_rate),
						planned_hours: plannedHrs,
						cards: cardLabels,
						entered_hours: inhDefaultHrs,
						skip: savedInh ? cint(savedInh.skip) : 0,
					},
					{
						role: "outsource",
						label: __("Outsource"),
						badge: __("Optional"),
						workstation: out.workstation || "Outsource",
						hour_rate: flt(out.hour_rate),
						planned_hours: 0,
						cards: [],
						entered_hours: outDefaultHrs,
						skip: savedOut ? cint(savedOut.skip) : 0,
					},
				];

				this.extraWarehouse = wo.source_warehouse || "";
				const binByKey = new Map(Object.entries(this.data.draft_bin_qty || {}));
				(this.data.materials || []).forEach((m) => {
					const k = `${m.item_code}::${m.source_warehouse || wo.source_warehouse || ""}`;
					if (!binByKey.has(k)) binByKey.set(k, flt(m.available_qty, 3));
				});
				if (draft && Array.isArray(draft.materials) && draft.materials.length) {
					const liveBaseByItem = new Map((this.data.materials || []).map((m) => [m.item_code, m]));
					this.materials = draft.materials.map((dm) => {
						const live = liveBaseByItem.get(dm.item_code) || {};
						const wh = dm.source_warehouse || live.source_warehouse || wo.source_warehouse || "";
						const binKey = `${dm.item_code}::${wh}`;
						return {
							...live,
							...dm,
							source_warehouse: wh,
							qty: flt(dm.qty, 3),
							base_qty: flt(dm.base_qty || live.qty || dm.qty, 6),
							available_qty: binByKey.has(binKey) ? flt(binByKey.get(binKey), 3) : 0,
							edited: Boolean(dm.edited),
							is_extra: Boolean(dm.is_extra),
							selected: Boolean(dm.selected),
						};
					});
				} else {
					this.materials = (this.data.materials || []).map((m) => ({
						...m,
						qty: flt(m.qty, 3),
						base_qty: flt(m.qty, 6),
						available_qty: flt(m.available_qty, 3),
						edited: false,
						selected: flt(m.qty) > flt(m.available_qty) + 1e-6,
					}));
				}

				this.setupActions();
				this.renderWorkspace();
				if (draft) {
					this.refreshLive(true);
				}
			},
			error: () => {
				this.$main.html(
					`<div class="ap-empty">${__("Could not load Work Order {0}.", [
						frappe.utils.escape_html(this.workOrderName),
					])}</div>`
				);
			},
		});
	}

	buildDraftPayload() {
		return {
			produced_qty: flt(this.producedQty),
			fg_warehouse: this.fgWarehouse || "",
			finished_at: this.finishedAt || "",
			finished_at_custom: Boolean(this.finishedAtCustom),
			skip_transfer: cint(this.skipTransfer),
			time_entry_mode: this.timeMode || "Total Batch Hours (hrs)",
			employees: this.selectedEmployees || [],
			workstations: (this.workstations || []).map((ws) => ({
				role: ws.role || "",
				workstation: ws.workstation || "",
				entered_hours: flt(ws.entered_hours),
				skip: cint(ws.skip),
			})),
			materials: (this.materials || []).map((m) => ({
				item_code: m.item_code,
				item_name: m.item_name || m.item_code,
				stock_uom: m.stock_uom || "Nos",
				required_qty: flt(m.required_qty),
				qty: flt(m.qty),
				base_qty: flt(m.base_qty),
				source_warehouse: m.source_warehouse || "",
				is_extra: Boolean(m.is_extra),
				edited: Boolean(m.edited),
				selected: Boolean(m.selected),
			})),
		};
	}

	scheduleAutoSave() {
		const wo = (this.data && this.data.work_order) || {};
		if (wo.is_closed || wo.docstatus >= 2 || this.isSubmitting) return;
		this.hasDirtyDraft = true;
		this.updateSaveIndicator("pending");
		clearTimeout(this.saveTimer);
		this.saveTimer = setTimeout(() => this.saveDraft(true), 800);
	}

	saveDraft(silent) {
		const wo = (this.data && this.data.work_order) || {};
		if (!this.data || wo.is_closed || wo.docstatus >= 2 || this.isSubmitting) return;
		clearTimeout(this.saveTimer);
		this.saveTimer = null;
		this.isSaving = true;
		this.updateSaveIndicator("saving");

		frappe.call({
			method: "armoplast.manufacturing.quick_manufacture.save_production_draft",
			type: "POST",
			args: {
				work_order: this.workOrderName,
				payload: JSON.stringify(this.buildDraftPayload()),
			},
			callback: (r) => {
				this.isSaving = false;
				this.hasDirtyDraft = false;
				if (r.message && r.message.saved_at) {
					this.lastSavedAt = r.message.saved_at;
				}
				this.updateSaveIndicator("saved");
				if (!silent) {
					frappe.show_alert({ message: __("Production draft saved"), indicator: "green" });
				}
			},
			error: () => {
				this.isSaving = false;
				this.updateSaveIndicator("error");
			},
		});
	}

	updateSaveIndicator(mode) {
		const $el = this.$main.find(".ap-save-badge");
		if (!$el.length) return;
		const wo = (this.data && this.data.work_order) || {};
		if (wo.is_closed) {
			$el.hide();
			return;
		}
		$el.show();
		if (mode === "saving") {
			$el.text(__("Saving draft...")).removeClass("is-saved is-warn").addClass("is-saving");
		} else if (mode === "pending") {
			$el.text(__("Unsaved edits...")).removeClass("is-saved is-saving").addClass("is-warn");
		} else if (mode === "error") {
			$el.text(__("Auto-save failed")).removeClass("is-saved is-saving").addClass("is-warn");
		} else if (this.lastSavedAt) {
			$el.text(__("Draft Saved {0}", [String(this.lastSavedAt).slice(11, 19)])).removeClass("is-saving is-warn").addClass("is-saved");
		} else {
			$el.text(__("Auto-save on")).removeClass("is-saving is-warn is-saved");
		}
	}

	refreshLive(silent) {
		if (!this.data || this.isSubmitting) return;
		const pairs = this.materials.map((m) => ({
			item_code: m.item_code,
			source_warehouse: m.source_warehouse || this.data.work_order.source_warehouse,
			qty: m.qty,
		}));
		frappe.call({
			method: "armoplast.manufacturing.quick_manufacture.get_live_production_snapshot",
			args: {
				work_order: this.workOrderName,
				items_warehouses: JSON.stringify(pairs),
			},
			callback: (r) => {
				const snap = r.message;
				if (!snap) return;

				const stockByKey = new Map();
				(snap.stock || []).forEach((s) => {
					stockByKey.set(`${s.item_code}::${s.source_warehouse}`, flt(s.available_qty, 3));
				});

				const arrived = [];
				this.materials.forEach((m) => {
					const wh = m.source_warehouse || this.data.work_order.source_warehouse || "";
					const key = `${m.item_code}::${wh}`;
					if (stockByKey.has(key)) {
						const nextQty = stockByKey.get(key);
						if (nextQty > flt(m.available_qty, 3) + 1e-6) {
							arrived.push(`${m.item_code}: +${flt(nextQty - flt(m.available_qty, 3), 2)}`);
							this.flashedItems.add(m.item_code);
						}
						m.available_qty = nextQty;
					}
				});

				this.data.material_requests = snap.material_requests || [];
				this.data.timeline = snap.timeline || [];
				this.data.stock_entries = snap.stock_entries || [];

				const wasClosed = this.data.work_order.is_closed;
				Object.assign(this.data.work_order, snap.work_order || {});
				if (wasClosed !== this.data.work_order.is_closed) {
					this.loadFull();
					return;
				}
				if (!this.finishedAtCustom) {
					const nextDt = snap.suggested_finished_at || snap.now || frappe.datetime.now_datetime();
					if (nextDt && nextDt !== this.finishedAt) {
						this.finishedAt = nextDt;
						if (this.dtCtrl) {
							this._updatingDtCtrl = true;
							this.dtCtrl.set_value(nextDt);
							this._updatingDtCtrl = false;
						}
					}
				}

				this.renderTimeline();
				this.syncMaterialsLiveUI();
				this.renderSidebar();
				this.updateLiveIndicator();

				if (arrived.length) {
					frappe.show_alert({
						message: __("Stock updated from receipt: {0}", [arrived.join(", ")]),
						indicator: "green",
					});
					setTimeout(() => {
						this.flashedItems.clear();
						this.syncMaterialsLiveUI();
					}, 4500);
				} else if (!silent) {
					frappe.show_alert({ message: __("Live stock & GRN status refreshed"), indicator: "blue" });
				}
			},
		});
	}

	updateLiveIndicator() {
		const $ts = this.$main.find(".ap-live-time");
		if ($ts.length) {
			$ts.text(__("Synced {0}", [frappe.datetime.now_time().slice(0, 8)]));
		}
	}

	renderWorkspace() {
		const esc = (v) => frappe.utils.escape_html(cstr(v || ""));
		const fmtDate = (d) => (d ? frappe.datetime.str_to_user(d) : "—");
		const wo = this.data.work_order || {};
		const pct = flt(wo.qty) > 0 ? Math.min(100, Math.round((flt(wo.produced_qty) / flt(wo.qty)) * 100)) : 0;
		const statusTone = wo.status === "Completed" ? "green" : wo.docstatus === 0 ? "gray" : "blue";

		this.$main.html(`
			<div class="ap-detail-shell">
				<div class="ap-hero-card">
					<div class="ap-hero-main">
						<div class="ap-hero-badges">
							<a href="/app/work-order/${encodeURIComponent(wo.name)}" target="_blank" class="ap-hero-wo">${esc(
			wo.name
		)}</a>
							<span class="indicator-pill ${statusTone}">${esc(wo.docstatus === 0 ? __("Draft") : wo.status)}</span>
							<span class="indicator-pill gray">${wo.skip_transfer ? __("Direct Stores → FG") : __("WIP Flow")}</span>
							<span class="ap-live-badge"><span class="ap-live-dot"></span><span class="ap-live-time">${__(
								"Live Sync"
							)}</span></span>
							<span class="ap-save-badge"></span>
						</div>
						<h3 class="ap-hero-title">${esc(wo.item_name || wo.production_item)}</h3>
						<div class="ap-hero-sub text-muted">
							${esc(wo.production_item)}
							${wo.bom_no ? ` · ${__("BOM")}: <a href="/app/bom/${encodeURIComponent(wo.bom_no)}" target="_blank">${esc(wo.bom_no)}</a>` : ""}
							${wo.customer_name || wo.customer ? ` · ${__("Customer")}: <b>${esc(wo.customer_name || wo.customer)}</b>` : ""}
							${wo.sales_order ? ` · ${__("SO")}: <a href="/app/sales-order/${encodeURIComponent(wo.sales_order)}" target="_blank"><b>${esc(wo.sales_order)}</b></a>` : ""}
						</div>
					</div>
					<div class="ap-hero-stats">
						<div class="ap-hero-progress">
							<div class="ap-progress-row">
								<span>${__("Produced")}: <b>${flt(wo.produced_qty, 2)}</b> / ${flt(wo.qty, 2)} ${esc(wo.stock_uom)}</span>
								<span><b>${pct}%</b></span>
							</div>
							<div class="progress" style="height:7px;margin-top:5px;">
								<div class="progress-bar ${pct >= 100 ? "bg-success" : ""}" style="width:${pct}%;"></div>
							</div>
						</div>
						<div class="ap-hero-dates">
							<div><span class="ap-date-lbl">${__("Created")}</span><b>${esc(fmtDate(wo.creation))}</b></div>
							<div><span class="ap-date-lbl">${__("Planned Start")}</span><b>${esc(fmtDate((wo.planned_start_date || "").slice(0, 10)))}</b></div>
							<div><span class="ap-date-lbl">${__("Planned End")}</span><b>${esc(fmtDate((wo.planned_end_date || "").slice(0, 10)))}</b></div>
							<div><span class="ap-date-lbl">${__("SO Delivery")}</span><b>${esc(fmtDate(wo.sales_order_delivery_date || wo.expected_delivery_date))}</b></div>
						</div>
					</div>
				</div>

				<div class="ap-timeline-card">
					<div class="ap-timeline-header">${__("Order Lifecycle & Procurement Timeline")}</div>
					<div class="ap-timeline-track"></div>
				</div>

				<div class="ap-detail-layout">
					<div class="ap-detail-main">
						${wo.is_closed ? this.renderCompletedBanner() : this.renderExecutionCardShell()}
						<div class="ap-panel-card ap-materials-panel"></div>
					</div>
					<aside class="ap-detail-sidebar"></aside>
				</div>
			</div>
		`);

		this.renderTimeline();
		this.updateSaveIndicator();
		if (!wo.is_closed) {
			this.initExecutionControls();
			this.renderWorkstationsTable();
		}
		this.renderMaterialsTable();
		this.renderSidebar();
	}

	renderCompletedBanner() {
		const esc = (v) => frappe.utils.escape_html(cstr(v || ""));
		const entries = this.data.stock_entries || [];
		const links = entries.length
			? entries
					.map(
						(se) =>
							`<a href="/app/stock-entry/${encodeURIComponent(
								se.name
							)}" target="_blank" class="badge badge-light" style="border:1px solid var(--border-color);padding:5px 8px;">${esc(
								se.name
							)} (${esc(se.purpose)} · ${esc(frappe.datetime.str_to_user(se.posting_date))})</a>`
					)
					.join(" ")
			: `<span class="text-muted">${__("No submitted Stock Entries")}</span>`;
		return `
			<div class="ap-panel-card">
				<div class="ap-panel-title">${__("Production Completed")}</div>
				<p class="text-muted" style="margin-bottom:10px;">${__(
					"This Work Order is closed. Posted Stock Entries are listed below, and Purchase Material Requests remain live in the sidebar."
				)}</p>
				<div style="display:flex;flex-wrap:wrap;gap:6px;">${links}</div>
			</div>
		`;
	}

	renderExecutionCardShell() {
		return `
			<div class="ap-panel-card">
				<div class="ap-panel-header-row">
					<div class="ap-panel-title">${__("1 · Production Output & Time Entry")}</div>
				</div>
				<div class="ap-exec-grid">
					<div class="ap-ctrl-qty"></div>
					<div class="ap-ctrl-fgwh"></div>
					<div class="ap-ctrl-dt"></div>
				</div>
				<div class="ap-exec-grid ap-exec-secondary">
					<div class="ap-ctrl-skip"></div>
					<div class="ap-ctrl-mode"></div>
					<div class="ap-ctrl-ops"></div>
				</div>
				<div class="ap-ws-section"></div>
			</div>
		`;
	}

	initExecutionControls() {
		const wo = this.data.work_order || {};

		const qtyCtrl = frappe.ui.form.make_control({
			df: {
				fieldtype: "Float",
				fieldname: "produced_qty",
				label: __("Qty to Manufacture ({0})", [wo.stock_uom || "Nos"]),
				default: this.producedQty,
				reqd: 1,
				onchange: () => {
					const newQty = flt(qtyCtrl.get_value());
					this.producedQty = newQty;
					if (newQty > 0 && this.baseProducedQty > 0) {
						const ratio = newQty / this.baseProducedQty;
						this.materials.forEach((row) => {
							if (!row.edited && !row.is_extra) {
								row.qty = flt(row.base_qty * ratio, 3);
							}
						});
						this.renderMaterialsTable();
					}
					this.renderWorkstationsTable();
					this.scheduleAutoSave();
				},
			},
			parent: this.$main.find(".ap-ctrl-qty"),
			render_input: true,
		});
		qtyCtrl.set_value(this.producedQty);

		const fgCtrl = frappe.ui.form.make_control({
			df: {
				fieldtype: "Link",
				fieldname: "fg_warehouse",
				label: __("Finished Goods Warehouse"),
				options: "Warehouse",
				default: this.fgWarehouse,
				reqd: 1,
				get_query: () => ({ filters: { company: wo.company, is_group: 0 } }),
				onchange: () => {
					const val = fgCtrl.get_value();
					if (val !== this.fgWarehouse) {
						this.fgWarehouse = val;
						this.scheduleAutoSave();
					}
				},
			},
			parent: this.$main.find(".ap-ctrl-fgwh"),
			render_input: true,
		});
		fgCtrl.set_value(this.fgWarehouse);

		this.dtCtrl = frappe.ui.form.make_control({
			df: {
				fieldtype: "Datetime",
				fieldname: "finished_at",
				label: __("Completion Date & Time"),
				description: __("Auto-updates to latest stock time unless edited"),
				default: this.finishedAt,
				reqd: 1,
				onchange: () => {
					if (this._updatingDtCtrl) return;
					const val = this.dtCtrl.get_value();
					if (val && val !== this.finishedAt) {
						this.finishedAt = val;
						this.finishedAtCustom = true;
						this.scheduleAutoSave();
					}
				},
			},
			parent: this.$main.find(".ap-ctrl-dt"),
			render_input: true,
		});
		this._updatingDtCtrl = true;
		this.dtCtrl.set_value(this.finishedAt);
		this._updatingDtCtrl = false;

		const skipCtrl = frappe.ui.form.make_control({
			df: {
				fieldtype: "Check",
				fieldname: "skip_transfer",
				label: __("Direct Manufacture (Stores → FG, skip WIP)"),
				default: this.skipTransfer,
				read_only: wo.docstatus === 1 ? 1 : 0,
				onchange: () => {
					const nextSkip = cint(skipCtrl.get_value());
					if (nextSkip !== this.skipTransfer) {
						this.skipTransfer = nextSkip;
						this.scheduleAutoSave();
					}
				},
			},
			parent: this.$main.find(".ap-ctrl-skip"),
			render_input: true,
		});
		skipCtrl.set_value(this.skipTransfer);

		const modeCtrl = frappe.ui.form.make_control({
			df: {
				fieldtype: "Select",
				fieldname: "time_entry_mode",
				label: __("Time Input Mode"),
				options: ["Total Batch Hours (hrs)", "Per Unit Hours (hrs × Qty)"],
				default: this.timeMode,
				onchange: () => {
					const nextMode = modeCtrl.get_value();
					if (!nextMode || nextMode === this.timeMode) return;
					this.timeMode = nextMode;
					const isPerUnit = nextMode === "Per Unit Hours (hrs × Qty)";
					const pQty = Math.max(flt(this.producedQty) || 1, 0.0001);
					this.workstations.forEach((ws) => {
						ws.entered_hours = isPerUnit
							? flt(ws.entered_hours / pQty, 4)
							: flt(ws.entered_hours * pQty, 4);
					});
					this.renderWorkstationsTable();
					this.scheduleAutoSave();
				},
			},
			parent: this.$main.find(".ap-ctrl-mode"),
			render_input: true,
		});
		modeCtrl.set_value(this.timeMode);

		const $ops = this.$main.find(".ap-ctrl-ops");
		$ops.html(`
			<div class="frappe-control">
				<label class="control-label">${__("Operators (Optional)")}</label>
				<div class="ap-op-picker"></div>
				<div class="ap-op-chips"></div>
			</div>
		`);
		const opCtrl = frappe.ui.form.make_control({
			df: {
				fieldtype: "Link",
				options: "Employee",
				fieldname: "add_employee",
				placeholder: __("Leave blank or add employee..."),
				onchange: () => {
					const emp = opCtrl.get_value();
					if (emp && !this.selectedEmployees.includes(emp)) {
						this.selectedEmployees.push(emp);
						opCtrl.set_value("");
						renderChips();
						this.scheduleAutoSave();
					}
				},
			},
			parent: $ops.find(".ap-op-picker"),
			render_input: true,
		});
		opCtrl.refresh();

		const renderChips = () => {
			const $chips = $ops.find(".ap-op-chips");
			if (!this.selectedEmployees.length) {
				$chips.html(`<span class="text-muted" style="font-size:11px;">${__("Optional — total operation time submits cleanly without employee.")}</span>`);
				return;
			}
			$chips.html(
				this.selectedEmployees
					.map(
						(emp) => `
					<span class="badge badge-light ap-emp-chip">
						${frappe.utils.escape_html(emp)}
						<a href="#" class="ap-rm-emp text-muted" data-emp="${frappe.utils.escape_html(emp)}">×</a>
					</span>`
					)
					.join("")
			);
			$chips.find(".ap-rm-emp").on("click", (e) => {
				e.preventDefault();
				const emp = $(e.currentTarget).data("emp");
				this.selectedEmployees = this.selectedEmployees.filter((x) => x !== emp);
				renderChips();
				this.scheduleAutoSave();
			});
		};
		renderChips();
	}

	renderTimeline() {
		const esc = (v) => frappe.utils.escape_html(cstr(v || ""));
		const steps = this.data.timeline || [];
		const $track = this.$main.find(".ap-timeline-track");
		$track.html(
			steps
				.map(
					(s, idx) => `
				<div class="ap-tl-step is-${esc(s.state || "pending")}">
					<div class="ap-tl-node-row">
						<span class="ap-tl-dot">${s.state === "done" ? "✓" : s.state === "warn" ? "!" : idx + 1}</span>
						${idx < steps.length - 1 ? `<span class="ap-tl-line"></span>` : ""}
					</div>
					<div class="ap-tl-title">${esc(s.title)}</div>
					<div class="ap-tl-date">${s.date ? esc(frappe.datetime.str_to_user(s.date)) : "—"}</div>
					<div class="ap-tl-detail text-muted">${esc(s.detail)}</div>
				</div>`
				)
				.join("")
		);
	}

	renderWorkstationsTable() {
		const esc = (v) => frappe.utils.escape_html(cstr(v || ""));
		const $wrap = this.$main.find(".ap-ws-section");
		if (!$wrap.length) return;

		const cfg = (this.data && this.data.workstation_config) || {};
		const currency = cfg.currency || "AED";
		const fmtAmt = (val) => format_currency(flt(val), currency);
		const isPerUnit = this.timeMode === "Per Unit Hours (hrs × Qty)";
		const producedQty = Math.max(flt(this.producedQty) || 0, 0);

		let sumHrs = 0;
		let sumCost = 0;

		const rows = this.workstations
			.map((ws, idx) => {
				const entered = Math.max(flt(ws.entered_hours), 0);
				const totalHrs = ws.skip ? 0 : isPerUnit ? flt(entered * producedQty, 3) : flt(entered, 3);
				const rowCost = flt(totalHrs * flt(ws.hour_rate), 2);
				sumHrs += totalHrs;
				sumCost += rowCost;

				const cardLabel = (ws.cards || []).join(", ");
				const rolePill =
					ws.role === "inhouse"
						? `<span class="indicator-pill green">${esc(ws.badge || __("Default"))}</span>`
						: `<span class="indicator-pill gray">${esc(ws.badge || __("Optional"))}</span>`;
				const wsSubtitle =
					ws.workstation && ws.workstation !== ws.label ? `${ws.workstation}` : "";

				return `
				<tr data-idx="${idx}">
					<td>
						<div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
							<span style="font-weight:600;">${esc(ws.label)}</span>
							${rolePill}
						</div>
						${
							wsSubtitle || cardLabel
								? `<div class="text-muted" style="font-size:11px;">${esc(
										[wsSubtitle, cardLabel].filter(Boolean).join(" · ")
								  )}</div>`
								: ""
						}
					</td>
					<td class="text-right">
						${
							flt(ws.hour_rate) > 0
								? `<span style="font-weight:500;">${fmtAmt(ws.hour_rate)}</span> <span class="text-muted small">/ hr</span>`
								: `<a href="/app/armoplast-estimation-settings" target="_blank" class="text-warning small">${__(
										"Set in Settings"
								  )}</a>`
						}
					</td>
					<td class="text-right text-muted">${
						flt(ws.planned_hours) > 0 ? `${flt(ws.planned_hours, 2)} hrs` : "—"
					}</td>
					<td style="width:140px;">
						<input type="number" step="0.1" min="0" class="form-control input-xs text-right ap-ws-hrs"
							data-idx="${idx}" value="${entered}" ${ws.skip ? "disabled" : ""}>
					</td>
					<td class="text-right" style="white-space:nowrap;">
						<span class="ap-ws-total badge badge-light">${
							ws.skip ? __("Skipped") : `${flt(totalHrs, 2)} hrs · ${fmtAmt(rowCost)}`
						}</span>
					</td>
					<td class="text-center" style="width:54px;">
						<input type="checkbox" class="ap-ws-skip" data-idx="${idx}" ${ws.skip ? "checked" : ""}>
					</td>
				</tr>`;
			})
			.join("");

		$wrap.html(`
			<div class="ap-panel-header-row" style="margin:12px 0 6px;">
				<div class="ap-sub-heading" style="margin:0;">${__("Workstation Hours & Costing (In-House / Outsource)")}</div>
				<div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
					<button type="button" class="btn btn-xs btn-default ap-ws-swap-outsource" title="${__(
						"Move all hours to Outsource workstation"
					)}">${__("Use Outsource Only")}</button>
					<a href="/app/armoplast-estimation-settings" target="_blank" class="btn btn-xs btn-default">${__(
						"Rate Settings"
					)}</a>
				</div>
			</div>
			<div class="table-responsive">
				<table class="table table-bordered table-condensed ap-compact-table">
					<thead>
						<tr>
							<th>${__("Workstation")}</th>
							<th class="text-right">${__("Hour Cost")}</th>
							<th class="text-right">${__("Planned")}</th>
							<th class="text-right">${isPerUnit ? __("Per Unit (hrs)") : __("Total Hours (hrs)")}</th>
							<th class="text-right">${__("Booked Hours & Cost")}</th>
							<th class="text-center">${__("Skip")}</th>
						</tr>
					</thead>
					<tbody>${rows}</tbody>
				</table>
			</div>
			<div class="ap-ws-summary">
				<span>${__("Total Time")}: <b class="ap-ws-sum-hrs">${flt(sumHrs, 2)} hrs</b></span>
				<span>${__("Operating Cost")}: <b class="ap-ws-sum-cost">${fmtAmt(sumCost)}</b></span>
			</div>
		`);

		const refreshSummary = () => {
			let tHrs = 0;
			let tCost = 0;
			this.workstations.forEach((ws) => {
				if (ws.skip) return;
				const hrs = isPerUnit
					? flt(Math.max(flt(ws.entered_hours), 0) * producedQty, 3)
					: flt(Math.max(flt(ws.entered_hours), 0), 3);
				tHrs += hrs;
				tCost += flt(hrs * flt(ws.hour_rate), 2);
			});
			$wrap.find(".ap-ws-sum-hrs").text(`${flt(tHrs, 2)} hrs`);
			$wrap.find(".ap-ws-sum-cost").text(fmtAmt(tCost));
		};

		$wrap.find(".ap-ws-hrs").on("input", (e) => {
			const idx = cint($(e.currentTarget).data("idx"));
			const val = Math.max(flt($(e.currentTarget).val()), 0);
			this.workstations[idx].entered_hours = val;
			const totalHrs = isPerUnit ? flt(val * producedQty, 3) : flt(val, 3);
			const rowCost = flt(totalHrs * flt(this.workstations[idx].hour_rate), 2);
			$wrap
				.find(`tr[data-idx="${idx}"] .ap-ws-total`)
				.text(
					this.workstations[idx].skip
						? __("Skipped")
						: `${flt(totalHrs, 2)} hrs · ${fmtAmt(rowCost)}`
				);
			refreshSummary();
			this.scheduleAutoSave();
		});

		$wrap.find(".ap-ws-skip").on("change", (e) => {
			const idx = cint($(e.currentTarget).data("idx"));
			this.workstations[idx].skip = $(e.currentTarget).is(":checked") ? 1 : 0;
			this.renderWorkstationsTable();
			this.scheduleAutoSave();
		});

		$wrap.find(".ap-ws-swap-outsource").on("click", () => {
			const inhRow = this.workstations.find((w) => w.role === "inhouse");
			const outRow = this.workstations.find((w) => w.role === "outsource");
			if (!inhRow || !outRow) return;
			const moveHrs =
				flt(inhRow.entered_hours) > 0
					? flt(inhRow.entered_hours)
					: flt(outRow.entered_hours) > 0
					? flt(outRow.entered_hours)
					: flt(inhRow.planned_hours, 3) || 1;
			inhRow.entered_hours = 0;
			outRow.entered_hours = moveHrs;
			outRow.skip = 0;
			this.renderWorkstationsTable();
			this.scheduleAutoSave();
		});
	}

	_materialBadges(m) {
		const avail = flt(m.available_qty, 3);
		const used = flt(m.qty, 3);
		const shortage = Math.max(flt(used - Math.max(avail, 0), 3), 0);
		const isShort = shortage > 1e-6;
		const ratio = this.baseProducedQty > 0 ? Math.max(flt(this.producedQty), 0) / this.baseProducedQty : 1;
		const expectedBatchQty = flt(flt(m.base_qty) * ratio, 3);
		let statusBadge = "";
		if (m.is_extra) {
			statusBadge = `<span class="indicator-pill purple">${__("Extra")}</span>`;
		} else if (used > expectedBatchQty + 0.0001) {
			statusBadge = `<span class="indicator-pill orange">${__("Over BOM")}</span>`;
		} else if (used < expectedBatchQty - 0.0001) {
			statusBadge = `<span class="indicator-pill green">${__("Under BOM")}</span>`;
		}
		const shortBadge = isShort
			? `<span class="indicator-pill red">${__("Short {0}", [shortage])}</span>`
			: `<span class="indicator-pill green">${__("In Stock")}</span>`;
		return { avail, used, shortage, isShort, statusBadge, shortBadge };
	}

	syncMaterialsLiveUI() {
		const $panel = this.$main.find(".ap-materials-panel");
		if (!$panel.length || !$panel.find("tbody tr[data-idx]").length) {
			this.renderMaterialsTable();
			return;
		}
		this.materials.forEach((m, idx) => {
			const $tr = $panel.find(`tr[data-idx="${idx}"]`);
			if (!$tr.length) return;
			const avail = flt(m.available_qty, 3);
			const justArrived = this.flashedItems.has(m.item_code);
			$tr.toggleClass("ap-row-flash", justArrived);
			$tr.find(".ap-mat-stock-val").html(
				`${avail}${
					justArrived
						? `<span class="badge badge-success" style="margin-left:3px;font-size:10px;">${__(
								"Updated"
						  )}</span>`
						: ""
				}`
			);
			this.updateMaterialsRowAndSummaryUI(idx);
		});
	}

	updateMaterialsRowAndSummaryUI(idx) {
		const $panel = this.$main.find(".ap-materials-panel");
		const m = this.materials[idx];
		if (!$panel.length || !m) return;
		const $tr = $panel.find(`tr[data-idx="${idx}"]`);
		const { isShort, statusBadge, shortBadge } = this._materialBadges(m);

		$tr.find(".ap-mat-status-badge").html(statusBadge);
		$tr.find(".ap-mat-short-badge").html(shortBadge);
		$tr.find(".ap-mat-stock-val")
			.toggleClass("text-danger", isShort)
			.toggleClass("text-success", !isShort);
		$tr.find(".ap-btn-single-mr")
			.toggleClass("btn-warning", isShort)
			.toggleClass("btn-default", !isShort);

		const shortCount = this.materials.filter(
			(row) => flt(row.qty) > Math.max(flt(row.available_qty), 0) + 1e-6
		).length;
		const $hdrBadge = $panel.find(".ap-mat-header-stock-badge");
		if (shortCount > 0) {
			$hdrBadge
				.attr("class", "indicator-pill red ap-mat-header-stock-badge")
				.text(__("{0} Shortage(s)", [shortCount]));
		} else {
			$hdrBadge
				.attr("class", "indicator-pill green ap-mat-header-stock-badge")
				.text(__("Stock Ready"));
		}
		const $selShort = $panel.find(".ap-btn-select-short");
		if (shortCount > 0) {
			$selShort.show().text(__("Select Shortages ({0})", [shortCount]));
		} else {
			$selShort.hide();
		}
	}

	renderMaterialsTable() {
		const esc = (v) => frappe.utils.escape_html(cstr(v || ""));
		const wo = this.data.work_order || {};
		const isClosed = Boolean(wo.is_closed);
		const $panel = this.$main.find(".ap-materials-panel");
		const shortCount = this.materials.filter(
			(m) => flt(m.qty) > Math.max(flt(m.available_qty), 0) + 1e-6
		).length;
		const selectedCount = this.materials.filter((m) => m.selected).length;
		const baseWarehouses = Array.isArray(this.data.warehouses) ? this.data.warehouses : [];

		const rowsHtml = this.materials
			.map((m, idx) => {
				const { avail, used, isShort, statusBadge, shortBadge } = this._materialBadges(m);
				const justArrived = this.flashedItems.has(m.item_code);
				const rowWh = m.source_warehouse || wo.source_warehouse || "";
				const whOptions = Array.from(new Set([rowWh, ...baseWarehouses].filter(Boolean)))
					.map(
						(w) =>
							`<option value="${esc(w)}" ${w === rowWh ? "selected" : ""}>${esc(w)}</option>`
					)
					.join("");

				return `
				<tr data-idx="${idx}" class="${justArrived ? "ap-row-flash" : ""}">
					${
						isClosed
							? ""
							: `<td class="text-center" style="width:34px;">
								<input type="checkbox" class="ap-mat-check" data-idx="${idx}" ${m.selected ? "checked" : ""}>
							   </td>`
					}
					<td>
						<div style="display:flex;flex-wrap:wrap;align-items:center;gap:6px;">
							<a href="/app/item/${encodeURIComponent(m.item_code)}" target="_blank" style="font-weight:600;color:var(--text-color);">${esc(
					m.item_name || m.item_code
				)}</a>
							<span class="ap-mat-status-badge">${statusBadge}</span>
						</div>
						<div class="text-muted" style="font-size:11px;">${esc(m.item_code)} · ${esc(m.stock_uom || "Nos")}</div>
					</td>
					<td style="min-width:165px;">
						${
							isClosed
								? esc(rowWh)
								: whOptions
								? `<select class="form-control input-xs ap-mat-wh" data-idx="${idx}">${whOptions}</select>`
								: `<input type="text" class="form-control input-xs ap-mat-wh" data-idx="${idx}" value="${esc(
										rowWh
								  )}" placeholder="${__("Source Warehouse")}">`
						}
					</td>
					<td class="text-right text-muted">${m.is_extra ? "—" : flt(m.required_qty, 3)}</td>
					<td class="text-right ap-mat-stock-cell">
						<div class="ap-mat-stock-val ${isShort ? "text-danger" : "text-success"}" style="font-weight:600;">
							${avail}
							${justArrived ? `<span class="badge badge-success" style="margin-left:3px;font-size:10px;">${__("Updated")}</span>` : ""}
						</div>
						${isClosed ? "" : `<div class="ap-mat-short-badge" style="margin-top:2px;">${shortBadge}</div>`}
					</td>
					<td style="width:110px;">
						${
							isClosed
								? `<div class="text-right">${flt(m.consumed_qty || used, 3)}</div>`
								: `<input type="number" step="any" min="0" class="form-control input-xs text-right ap-mat-qty" data-idx="${idx}" value="${used}">`
						}
					</td>
					${
						isClosed
							? ""
							: `<td style="white-space:nowrap;text-align:right;">
								<button type="button" class="btn btn-xs ${
									isShort ? "btn-warning" : "btn-default"
								} ap-btn-single-mr" data-idx="${idx}" title="${__("Raise Purchase Material Request")}">
									${__("Request Purchase")}
								</button>
								<button type="button" class="btn btn-xs btn-default ap-mat-rm" data-idx="${idx}" title="${__(
									"Remove from this batch"
								)}">×</button>
							   </td>`
					}
				</tr>`;
			})
			.join("");

		$panel.html(`
			<div class="ap-panel-header-row" style="margin-bottom:10px;">
				<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
					<span class="ap-panel-title" style="margin:0;">${__(
						isClosed ? "Raw Materials Consumed" : "2 · Raw Materials Consumed & Purchase Requests"
					)}</span>
					${
						isClosed
							? ""
							: shortCount > 0
							? `<span class="indicator-pill red ap-mat-header-stock-badge">${__("{0} Shortage(s)", [shortCount])}</span>`
							: `<span class="indicator-pill green ap-mat-header-stock-badge">${__("Stock Ready")}</span>`
					}
				</div>
				${
					isClosed
						? ""
						: `<div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
							<button type="button" class="btn btn-xs btn-default ap-btn-select-short" style="${
								shortCount > 0 ? "" : "display:none;"
							}">${__("Select Shortages ({0})", [shortCount])}</button>
							<button type="button" class="btn btn-xs btn-primary ap-btn-bulk-mr" ${
								selectedCount ? "" : "disabled"
							}>
								+ ${__("Create Purchase MR ({0})", [selectedCount])}
							</button>
						   </div>`
				}
			</div>

			<div class="table-responsive">
				<table class="table table-bordered table-condensed ap-compact-table">
					<thead>
						<tr>
							${
								isClosed
									? ""
									: `<th class="text-center"><input type="checkbox" class="ap-mat-check-all" ${
											this.materials.length && selectedCount === this.materials.length ? "checked" : ""
									  }></th>`
							}
							<th>${__("Raw Material")}</th>
							<th>${__("Warehouse")}</th>
							<th class="text-right">${__("Planned")}</th>
							<th class="text-right">${__("In Stock (Live)")}</th>
							<th class="text-right">${isClosed ? __("Consumed") : __("Actual Used")}</th>
							${isClosed ? "" : `<th class="text-right">${__("Purchase / Action")}</th>`}
						</tr>
					</thead>
					<tbody>${
						rowsHtml ||
						`<tr><td colspan="${isClosed ? 5 : 7}" class="text-center text-muted">${__(
							"No raw materials listed."
						)}</td></tr>`
					}</tbody>
				</table>
			</div>
			${
				isClosed
					? ""
					: `
				<div class="ap-add-material-row">
					<div style="flex:2.2;min-width:210px;" class="ap-add-item"></div>
					<div style="flex:1.4;min-width:165px;" class="ap-add-wh"></div>
					<div style="width:105px;" class="ap-add-qty"></div>
					<div class="ap-add-mat-btn-wrap">
						<button type="button" class="btn btn-sm btn-primary ap-add-mat-btn">+ ${__("Add Material")}</button>
					</div>
					<div class="ap-add-mat-preview"></div>
				</div>`
			}
		`);

		$panel.find(".ap-mat-check-all").on("change", (e) => {
			const checked = $(e.currentTarget).is(":checked");
			this.materials.forEach((m) => (m.selected = checked));
			this.renderMaterialsTable();
		});

		$panel.find(".ap-mat-check").on("change", (e) => {
			const idx = cint($(e.currentTarget).data("idx"));
			this.materials[idx].selected = $(e.currentTarget).is(":checked");
			this.renderMaterialsTable();
		});

		$panel.find(".ap-btn-select-short").on("click", () => {
			this.materials.forEach((m) => {
				m.selected = flt(m.qty) > Math.max(flt(m.available_qty), 0) + 1e-6;
			});
			this.renderMaterialsTable();
		});

		$panel.find(".ap-btn-bulk-mr").on("click", () => {
			const chosen = this.materials.filter((m) => m.selected);
			if (chosen.length) this.openMaterialRequestModal(chosen);
		});

		$panel.find(".ap-btn-single-mr").on("click", (e) => {
			const idx = cint($(e.currentTarget).data("idx"));
			const row = this.materials[idx];
			if (row) this.openMaterialRequestModal([row]);
		});

		if (!isClosed) {
			$panel.find(".ap-mat-qty").on("input change", (e) => {
				const idx = cint($(e.currentTarget).data("idx"));
				const val = Math.max(flt($(e.currentTarget).val()), 0);
				this.materials[idx].qty = val;
				this.materials[idx].edited = true;
				this.updateMaterialsRowAndSummaryUI(idx);
				this.scheduleAutoSave();
			});

			$panel.find(".ap-mat-wh").on("change", (e) => {
				const idx = cint($(e.currentTarget).data("idx"));
				this.materials[idx].source_warehouse = cstr($(e.currentTarget).val()).trim();
				this.refreshLive(true);
				this.scheduleAutoSave();
			});

			$panel.find(".ap-mat-rm").on("click", (e) => {
				const idx = cint($(e.currentTarget).data("idx"));
				this.materials.splice(idx, 1);
				this.renderMaterialsTable();
				this.scheduleAutoSave();
			});

			this.initAddMaterialControls($panel, wo);
		}
	}

	initAddMaterialControls($panel, wo) {
		const $preview = $panel.find(".ap-add-mat-preview");
		const refreshPreview = () => {
			const ic = itemCtrl.get_value();
			const wh = whCtrl.get_value() || wo.source_warehouse || "";
			this.extraWarehouse = wh;
			if (!ic || !wh) {
				$preview.html("");
				return;
			}
			Promise.all([
				frappe.db.get_value("Item", ic, ["item_name", "stock_uom"]),
				frappe.db.get_value("Bin", { item_code: ic, warehouse: wh }, "actual_qty"),
			]).then(([itemRes, binRes]) => {
				if (itemCtrl.get_value() !== ic) return;
				const info = (itemRes && itemRes.message) || {};
				const stock = flt(binRes && binRes.message && binRes.message.actual_qty, 3);
				const cls = stock > 0 ? "text-success" : "text-danger";
				$preview.html(
					`${frappe.utils.escape_html(info.item_name || ic)} (${frappe.utils.escape_html(
						info.stock_uom || "Nos"
					)}) · ${__("Available in {0}:", [frappe.utils.escape_html(wh)])} <b class="${cls}">${stock}</b>`
				);
			});
		};

		const itemCtrl = frappe.ui.form.make_control({
			df: {
				fieldtype: "Link",
				options: "Item",
				fieldname: "extra_item",
				label: __("Extra Item"),
				placeholder: __("Search item code or name..."),
				get_query: () => ({ filters: { is_stock_item: 1, disabled: 0, has_variants: 0 } }),
				onchange: refreshPreview,
			},
			parent: $panel.find(".ap-add-item"),
			render_input: true,
		});
		const defaultWh = this.extraWarehouse || wo.source_warehouse || "";
		const whCtrl = frappe.ui.form.make_control({
			df: {
				fieldtype: "Link",
				options: "Warehouse",
				fieldname: "extra_wh",
				label: __("Warehouse"),
				placeholder: __("Select warehouse..."),
				default: defaultWh,
				get_query: () => ({ filters: { company: wo.company, is_group: 0, disabled: 0 } }),
				onchange: refreshPreview,
			},
			parent: $panel.find(".ap-add-wh"),
			render_input: true,
		});
		const qtyCtrl = frappe.ui.form.make_control({
			df: {
				fieldtype: "Float",
				fieldname: "extra_qty",
				label: __("Qty"),
				placeholder: "1",
				default: 1,
			},
			parent: $panel.find(".ap-add-qty"),
			render_input: true,
		});
		itemCtrl.refresh();
		whCtrl.refresh();
		qtyCtrl.refresh();
		whCtrl.set_value(defaultWh);
		qtyCtrl.set_value(1);

		$panel.find(".ap-add-mat-btn").on("click", () => {
			const item_code = itemCtrl.get_value();
			const qty = flt(qtyCtrl.get_value());
			const source_warehouse = whCtrl.get_value() || wo.source_warehouse || "";
			if (!item_code) {
				frappe.msgprint(__("Select an Item to add."));
				return;
			}
			if (!source_warehouse) {
				frappe.msgprint(__("Select a Warehouse."));
				return;
			}
			if (qty <= 0) {
				frappe.msgprint(__("Quantity must be greater than zero."));
				return;
			}
			this.extraWarehouse = source_warehouse;
			Promise.all([
				frappe.db.get_value("Item", item_code, ["item_name", "stock_uom"]),
				frappe.db.get_value("Bin", { item_code, warehouse: source_warehouse }, "actual_qty"),
			]).then(([itemRes, binRes]) => {
				const info = (itemRes && itemRes.message) || {};
				const availQty = flt(binRes && binRes.message && binRes.message.actual_qty, 3);
				const existing = this.materials.find(
					(m) =>
						m.item_code === item_code &&
						(m.source_warehouse || wo.source_warehouse || "") === source_warehouse
				);
				if (existing) {
					existing.qty = flt(flt(existing.qty) + qty, 3);
					existing.available_qty = availQty;
					existing.edited = true;
					frappe.show_alert({
						message: __("Updated {0} qty to {1}", [item_code, existing.qty]),
						indicator: "blue",
					});
				} else {
					this.materials.push({
						item_code,
						item_name: info.item_name || item_code,
						stock_uom: info.stock_uom || "Nos",
						required_qty: 0,
						available_qty: availQty,
						qty,
						base_qty: qty,
						source_warehouse,
						is_extra: true,
						edited: true,
						selected: flt(qty) > Math.max(availQty, 0) + 1e-6,
					});
					frappe.show_alert({
						message: __("Added {0} × {1}", [qty, info.item_name || item_code]),
						indicator: "green",
					});
				}
				this.renderMaterialsTable();
				this.refreshLive(true);
				this.scheduleAutoSave();
			});
		});
	}

	openMaterialRequestModal(rows) {
		const wo = this.data.work_order || {};
		const reqRows = rows.map((m) => {
			const short = Math.max(flt(m.qty) - Math.max(flt(m.available_qty), 0), 0);
			return {
				item_code: m.item_code,
				item_name: m.item_name || m.item_code,
				uom: m.stock_uom || "Nos",
				warehouse: m.source_warehouse || wo.source_warehouse || "",
				in_stock: flt(m.available_qty, 3),
				qty: short > 0 ? flt(short, 3) : flt(m.qty || 1, 3),
			};
		});

		const todayStr = frappe.datetime.get_today();
		const defaultSched =
			wo.planned_start_date && wo.planned_start_date.slice(0, 10) >= todayStr
				? wo.planned_start_date.slice(0, 10)
				: todayStr;

		const d = new frappe.ui.Dialog({
			title: __("Create Purchase Material Request ({0} {1})", [
				reqRows.length,
				reqRows.length === 1 ? __("Item") : __("Items"),
			]),
			size: "large",
			fields: [
				{
					fieldtype: "Date",
					fieldname: "schedule_date",
					label: __("Required By (Schedule Date)"),
					default: defaultSched,
					reqd: 1,
				},
				{ fieldtype: "Column Break" },
				{
					fieldtype: "Check",
					fieldname: "submit",
					label: __("Submit Material Request immediately (Ready for Purchasing)"),
					default: 1,
				},
				{ fieldtype: "Section Break" },
				{ fieldtype: "HTML", fieldname: "items_html" },
			],
			primary_action_label: __("Raise Purchase Material Request"),
			primary_action: (vals) => {
				const payload = [];
				d.fields_dict.items_html.$wrapper.find("tr[data-idx]").each(function () {
					const idx = cint($(this).data("idx"));
					const q = flt($(this).find(".ap-mr-qty").val());
					const wh = $(this).find(".ap-mr-wh").val().trim();
					if (q > 0) {
						payload.push({
							item_code: reqRows[idx].item_code,
							qty: q,
							warehouse: wh || reqRows[idx].warehouse,
							uom: reqRows[idx].uom,
						});
					}
				});
				if (!payload.length) {
					frappe.msgprint(__("Enter quantity > 0 for at least one item."));
					return;
				}
				frappe.call({
					method: "armoplast.manufacturing.procurement.create_purchase_material_request",
					type: "POST",
					args: {
						work_order: this.workOrderName,
						items: JSON.stringify(payload),
						schedule_date: vals.schedule_date,
						submit: vals.submit ? 1 : 0,
					},
					freeze: true,
					freeze_message: __("Creating Purchase Material Request..."),
					callback: (res) => {
						if (!res.message) return;
						d.hide();
						setTimeout(() => {
							if (!frappe.ui.open_dialogs || !frappe.ui.open_dialogs.length) {
								$(".modal-backdrop").remove();
								$("body").removeClass("modal-open");
							}
						}, 300);
						this.data.material_requests = res.message.material_requests || [];
						this.materials.forEach((m) => (m.selected = false));
						this.refreshLive(true);
						frappe.show_alert({
							message: __("Purchase Material Request {0} created ({1})", [
								res.message.material_request,
								res.message.status,
							]),
							indicator: "green",
						});
					},
				});
			},
		});

		const tableRows = reqRows
			.map(
				(r, idx) => `
			<tr data-idx="${idx}">
				<td>
					<div style="font-weight:500;">${frappe.utils.escape_html(r.item_name)}</div>
					<div class="text-muted" style="font-size:11px;">${frappe.utils.escape_html(r.item_code)} · ${frappe.utils.escape_html(r.uom)}</div>
				</td>
				<td class="text-right text-muted">${r.in_stock}</td>
				<td><input type="text" class="form-control input-xs ap-mr-wh" value="${frappe.utils.escape_html(r.warehouse)}"></td>
				<td style="width:120px;"><input type="number" step="any" min="0" class="form-control input-xs text-right ap-mr-qty" value="${r.qty}"></td>
			</tr>`
			)
			.join("");

		d.fields_dict.items_html.$wrapper.html(`
			<div class="table-responsive">
				<table class="table table-bordered table-condensed" style="font-size:12px;">
					<thead>
						<tr>
							<th>${__("Item")}</th>
							<th class="text-right">${__("In Stock")}</th>
							<th>${__("Target Warehouse")}</th>
							<th class="text-right">${__("Request Qty")}</th>
						</tr>
					</thead>
					<tbody>${tableRows}</tbody>
				</table>
			</div>
		`);
		d.show();
	}

	renderSidebar() {
		const esc = (v) => frappe.utils.escape_html(cstr(v || ""));
		const fmtDate = (d) => (d ? frappe.datetime.str_to_user(d) : "—");
		const mrs = this.data.material_requests || [];
		const $side = this.$main.find(".ap-detail-sidebar");

		const mrStatusTone = (st) => {
			if (st === "Received") return "green";
			if (st === "Partially Received") return "purple";
			if (st === "Ordered" || st === "Partially Ordered") return "blue";
			if (st === "Draft") return "gray";
			return "orange";
		};

		const listHtml = mrs.length
			? mrs
					.map((mr) => {
						const itemsHtml = (mr.items || [])
							.map((it) => {
								const rec = flt(it.received_qty, 2);
								const req = flt(it.qty, 2);
								const pct = req > 0 ? Math.min(100, Math.round((rec / req) * 100)) : 0;
								return `
								<div class="ap-mr-item">
									<div class="ap-mr-item-top">
										<span class="ap-mr-item-name" title="${esc(it.item_name)}">${esc(it.item_name || it.item_code)}</span>
										<span class="text-muted">${rec}/${req} ${esc(it.uom || "")}</span>
									</div>
									<div class="progress" style="height:4px;margin:4px 0;">
										<div class="progress-bar ${pct >= 100 ? "bg-success" : ""}" style="width:${pct}%;"></div>
									</div>
								</div>`;
							})
							.join("");

						const poHtml = (mr.purchase_orders || [])
							.map(
								(po) => `
								<a href="/app/purchase-order/${encodeURIComponent(po.name)}" target="_blank" class="ap-doc-pill is-po">
									PO: ${esc(po.name)} · ${esc(po.status)}
								</a>`
							)
							.join("");

						const prHtml = (mr.purchase_receipts || [])
							.map(
								(pr) => `
								<a href="/app/purchase-receipt/${encodeURIComponent(pr.name)}" target="_blank" class="ap-doc-pill is-pr">
									PR (GRN): ${esc(pr.name)} · +${flt(pr.qty, 2)} (${esc(fmtDate(pr.posting_date))})
								</a>`
							)
							.join("");

						return `
						<div class="ap-mr-card">
							<div class="ap-mr-top">
								<a href="/app/material-request/${encodeURIComponent(mr.name)}" target="_blank" class="ap-mr-link">${esc(
							mr.name
						)}</a>
								<span class="indicator-pill ${mrStatusTone(mr.status)}">${esc(mr.status)}</span>
							</div>
							<div class="ap-mr-dates text-muted">
								<span>${__("Req")}: ${esc(fmtDate(mr.transaction_date))}</span>
								<span>· ${__("By")}: ${esc(fmtDate(mr.schedule_date))}</span>
							</div>
							<div class="ap-mr-items">${itemsHtml}</div>
							${
								poHtml || prHtml
									? `<div class="ap-mr-docs">${poHtml}${prHtml}</div>`
									: `<div class="text-muted" style="font-size:11px;margin-top:6px;">${__(
											"Awaiting Purchase Order / Receipt"
									  )}</div>`
							}
						</div>`;
					})
					.join("")
			: `<div class="ap-empty" style="padding:20px 12px;">
					<div style="font-weight:600;margin-bottom:4px;">${__("No Material Requests Yet")}</div>
					<div class="text-muted" style="font-size:12px;">${__(
						"Click Request Purchase on any material row or select multiple rows to raise a Purchase Material Request."
					)}</div>
			   </div>`;

		$side.html(`
			<div class="ap-panel-card ap-sidebar-card">
				<div class="ap-panel-header-row" style="margin-bottom:10px;">
					<div>
						<div class="ap-panel-title" style="margin:0;">${__("Purchase Requests & GRN")}</div>
						<div class="text-muted" style="font-size:11px;">${__(
							"Updates live when Purchase Receipts arrive"
						)}</div>
					</div>
					<span class="badge badge-light">${mrs.length}</span>
				</div>
				<div class="ap-mr-list">${listHtml}</div>
			</div>
		`);
	}

	submitProduction() {
		const producedQty = flt(this.producedQty);
		if (producedQty <= 0) {
			frappe.msgprint(__("Produced Qty must be greater than zero."));
			return;
		}
		const isPerUnit = this.timeMode === "Per Unit Hours (hrs × Qty)";
		const wsPayload = this.workstations.map((ws) => {
			const entered = Math.max(flt(ws.entered_hours), 0);
			return {
				role: ws.role,
				workstation: ws.workstation,
				total_hours: isPerUnit ? flt(entered * producedQty, 4) : flt(entered, 4),
				employees: this.selectedEmployees,
				skip: cint(ws.skip),
			};
		});
		const wo = this.data.work_order || {};
		const matPayload = this.materials
			.filter((m) => m.item_code && flt(m.qty) > 0)
			.map((m) => ({
				item_code: m.item_code,
				qty: flt(m.qty),
				source_warehouse: m.source_warehouse || wo.source_warehouse,
				uom: m.stock_uom,
			}));

		if (!matPayload.length) {
			frappe.msgprint(__("At least one raw material with Qty > 0 is required."));
			return;
		}

		if (!this.finishedAtCustom) {
			const nowStr = frappe.datetime.now_datetime();
			if (!this.finishedAt || nowStr > this.finishedAt) {
				this.finishedAt = nowStr;
				if (this.dtCtrl) {
					this._updatingDtCtrl = true;
					this.dtCtrl.set_value(nowStr);
					this._updatingDtCtrl = false;
				}
			}
		}
		this.isSubmitting = true;
		frappe.call({
			method: "armoplast.manufacturing.quick_manufacture.complete_manufacturing",
			type: "POST",
			args: {
				work_order: this.workOrderName,
				payload: JSON.stringify({
					produced_qty: producedQty,
					finished_at: this.finishedAt,
					fg_warehouse: this.fgWarehouse,
					skip_transfer: cint(this.skipTransfer),
					workstations: wsPayload,
					materials: matPayload,
				}),
			},
			freeze: true,
			freeze_message: __("Submitting Job Cards & Manufacture Entry..."),
			callback: (res) => {
				this.isSubmitting = false;
				if (!res.message) return;
				const out = res.message;
				const links = [
					`<b>${__("Work Order")}:</b> ${frappe.utils.escape_html(out.work_order)} (${frappe.utils.escape_html(
						out.work_order_status
					)})`,
					`<b>${__("Manufacture Stock Entry")}:</b> <a href="/app/stock-entry/${encodeURIComponent(
						out.stock_entry
					)}" target="_blank">${frappe.utils.escape_html(out.stock_entry)}</a>`,
				];
				if (out.transfer_entry) {
					links.push(
						`<b>${__("WIP Transfer")}:</b> <a href="/app/stock-entry/${encodeURIComponent(
							out.transfer_entry
						)}" target="_blank">${frappe.utils.escape_html(out.transfer_entry)}</a>`
					);
				}
				if (out.job_cards_submitted) {
					links.push(`<b>${__("Job Cards Submitted")}:</b> ${cint(out.job_cards_submitted)}`);
				}
				if (out.adjusted_finished_at) {
					links.push(
						`<b>${__("Completion Time Adjusted")}:</b> ${frappe.utils.escape_html(out.adjusted_finished_at)}`
					);
				}
				frappe.show_alert({
					message: __("Production completed: {0}", [out.stock_entry]),
					indicator: "green",
				});
				frappe.msgprint({
					title: __("Production Completed"),
					indicator: "green",
					message: links.join("<br>"),
				});
				this.loadFull();
			},
			error: () => {
				this.isSubmitting = false;
			},
		});
	}
}
