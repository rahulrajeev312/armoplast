// Estimation Pipeline Report — /app/estimation-report
// Opportunity -> Estimation -> Quotation -> outcome. All numbers come from armoplast.estimation.report (server).

const ARMR = "armoplast.estimation.report.";

frappe.pages["estimation-report"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Estimation Pipeline Report"), single_column: true });
	wrapper.armr = new ArmoPipelineReport(page, wrapper);
};
frappe.pages["estimation-report"].on_page_show = function (wrapper) {
	wrapper.armr && wrapper.armr.on_show();
};

const r_esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
const r_num = (v, d = 2) => format_number(flt(v), null, d);
const r_call = (method, args) =>
	new Promise((resolve, reject) =>
		frappe.call({ method: ARMR + method, args: args || {}, type: "POST", callback: (r) => resolve(r.message), error: (e) => reject(e) })
	);
const r_store = {
	get(key, fb) {
		try {
			return JSON.parse(localStorage.getItem(`armr:${frappe.session.user}:${key}`)) ?? fb;
		} catch (e) {
			return fb;
		}
	},
	set(key, v) {
		try {
			localStorage.setItem(`armr:${frappe.session.user}:${key}`, JSON.stringify(v));
		} catch (e) {
			/* convenience only */
		}
	},
};
const STAGE_GLYPH = { green: "✓", red: "✕", blue: "●", orange: "◐", purple: "◔", grey: "○" };
const LINKS = { opportunity: (v) => `/app/opportunity/${encodeURIComponent(v)}`, estimation: (v) => `/app/smart-estimation/${encodeURIComponent(v)}`, quotation: (v) => `/app/quotation/${encodeURIComponent(v)}` };

class ArmoPipelineReport {
	constructor(page, wrapper) {
		this.page = page;
		this.wrapper = wrapper;
		this.meta = null;
		this.data = null;
		this.page_no = 1;
		this.page_size = r_store.get("page-size", 25);
		this.sort = r_store.get("sort", { by: "opportunity_date", order: "desc" });
		this.hidden_cols = null;
		this.f = this.defaults();
		this.$root = $(`<div class="armr"></div>`).appendTo(page.main);
		this.make_toolbar();
		this.make_layout();
		this.ready = r_call("get_report_meta").then((m) => {
			this.meta = m;
			this.f.company = this.f.company ?? m.company ?? "";
			const saved = r_store.get("filters", null);
			if (saved) this.f = Object.assign(this.f, saved);
			this.hidden_cols = new Set(r_store.get("hidden-cols", null) || m.columns.filter((c) => !c.visible).map((c) => c.key));
			this.build_filters();
			this.refresh();
		}).catch(() => this.render_error());
	}

	defaults() {
		return {
			date_preset: "this_month", from_date: "", to_date: "", date_basis: "opportunity", company: null, opportunity: "", party_type: "",
			customer: "", sales_owner: "", estimator: "", stage: [], estimation_status: "", quotation_status: "", margin_min: "", margin_max: "",
			price_min: "", price_max: "", days_min: "", days_max: "", latest_only: 1, include_awaiting: 1, search: "",
		};
	}

	on_show() {
		const opts = frappe.route_options || {};
		frappe.route_options = null;
		if (Object.keys(opts).length && this.meta) {
			Object.assign(this.f, opts);
			this.sync_controls();
			this.refresh();
		}
	}

	// ------------------------------------------------------------------ toolbar
	make_toolbar() {
		this.page.set_primary_action(__("Excel"), () => this.export("export_excel"), "es-line-download");
		this.btn_pdf = this.page.add_button(__("PDF"), () => this.export_pdf());
		this.btn_refresh = this.page.add_button(__("Refresh"), () => this.refresh(true));
		this.page.add_menu_item(__("Reset Filters"), () => this.reset());
		this.page.add_menu_item(__("Choose Columns"), () => this.choose_columns());
		this.page.add_menu_item(__("Open Smart Estimation"), () => frappe.set_route("smart-estimation"));
		this.page.add_menu_item(__("Estimation List"), () => frappe.set_route("List", "Armoplast Estimation"));
	}

	// ------------------------------------------------------------------ layout
	make_layout() {
		this.$root.html(`
			<section class="armr-card armr-filters" aria-label="${__("Filters")}">
				<div class="armr-period">
					<div class="armr-chips" role="group" aria-label="${__("Period")}"></div>
					<div class="armr-range"></div>
				</div>
				<div class="armr-custom" hidden>
					<div data-f="from_date"></div><div data-f="to_date"></div>
				</div>
				<details class="armr-filterbox" ${window.innerWidth <= 768 ? "" : "open"}>
				<summary><span>${__("Filters")}</span> <span class="armr-active-n"></span></summary>
				<div class="armr-grid">
					<div data-f="date_basis"></div><div data-f="company"></div><div data-f="opportunity"></div><div data-f="customer"></div>
					<div data-f="party_type"></div><div data-f="sales_owner"></div><div data-f="estimator"></div><div data-f="search"></div>
					<div data-f="estimation_status"></div><div data-f="quotation_status"></div>
				</div>
				<div class="armr-stagefilter" role="group" aria-label="${__("Status")}"></div>
				<details class="armr-more"><summary>${__("More filters")}</summary>
					<div class="armr-grid armr-grid--num">
						<div data-f="margin_min"></div><div data-f="margin_max"></div><div data-f="price_min"></div>
						<div data-f="price_max"></div><div data-f="days_min"></div><div data-f="days_max"></div>
					</div>
				</details>
				<div class="armr-checks"><div data-f="latest_only"></div><div data-f="include_awaiting"></div>
					<div class="armr-active"></div></div>
				</details>
			</section>
			<div class="armr-alerts"></div>
			<section class="armr-cards" aria-label="${__("Summary")}"></section>
			<section class="armr-card armr-tablecard" aria-label="${__("Results")}">
				<div class="armr-tbar">
					<div class="armr-count" aria-live="polite"></div>
					<div class="armr-tbar__right">
						<label class="armr-size">${__("Rows")} <select class="form-control input-xs">${[25, 50, 100, 250].map((n) => `<option value="${n}" ${n === this.page_size ? "selected" : ""}>${n}</option>`).join("")}</select></label>
						<button class="btn btn-xs btn-default armr-cols">${__("Columns")}</button>
					</div>
				</div>
				<div class="armr-tablewrap"><table class="armr-table" role="grid"></table></div>
				<div class="armr-pager"></div>
			</section>
		`);
		this.render_chips();
		this.$root.find(".armr-size select").on("change", (e) => {
			this.page_size = +e.target.value;
			r_store.set("page-size", this.page_size);
			this.page_no = 1;
			this.render_table();
		});
		this.$root.find(".armr-cols").on("click", () => this.choose_columns());
		this.render_skeleton();
	}

	render_chips() {
		const presets = [["today", __("Today")], ["this_week", __("This Week")], ["last_week", __("Last Week")], ["this_month", __("This Month")],
			["last_month", __("Last Month")], ["this_quarter", __("This Quarter")], ["last_quarter", __("Last Quarter")], ["this_year", __("This Year")],
			["last_year", __("Last Year")], ["all_time", __("All Time")], ["custom", __("Custom")]];
		this.$root.find(".armr-chips").html(presets.map(([v, l]) => `<button type="button" class="armr-chip" data-preset="${v}" aria-pressed="${this.f.date_preset === v}">${l}</button>`).join(""));
		this.$root.find(".armr-chip").on("click", (e) => {
			this.set("date_preset", e.currentTarget.dataset.preset);
			this.$root.find(".armr-chip").each((_, b) => b.setAttribute("aria-pressed", b.dataset.preset === this.f.date_preset));
			this.$root.find(".armr-custom").prop("hidden", this.f.date_preset !== "custom");
		});
	}

	build_filters() {
		const m = this.meta;
		const mk = (key, df) => {
			const c = frappe.ui.form.make_control({ parent: this.$root.find(`[data-f="${key}"]`), render_input: true,
				df: Object.assign({ fieldname: key, change: () => !this._silent && this.set(key, c.get_value()) }, df) });
			c.refresh();
			// text and number filters apply as you type (Frappe controls only fire on blur)
			if (["Data", "Float"].includes(df.fieldtype)) {
				c.$input.on("input", () => !this._silent && this.set(key, c.$input.val()));
			}
			this.ctl = this.ctl || {};
			this.ctl[key] = c;
			return c;
		};
		const sel = (opts) => ["", ...opts].join("\n");
		mk("from_date", { fieldtype: "Date", label: __("From") });
		mk("to_date", { fieldtype: "Date", label: __("To") });
		mk("date_basis", { fieldtype: "Select", label: __("Date based on"), options: m.date_bases.map((b) => b.value).join("\n") });
		this.$root.find('[data-f="date_basis"] select').html(m.date_bases.map((b) => `<option value="${b.value}">${r_esc(b.label)}</option>`).join(""));
		mk("company", { fieldtype: "Link", options: "Company", label: __("Company"), placeholder: __("All companies") });
		mk("opportunity", { fieldtype: "Link", options: "Opportunity", label: __("Opportunity") });
		mk("customer", { fieldtype: "Data", label: __("Customer / Lead name"), placeholder: __("contains…") });
		mk("party_type", { fieldtype: "Select", label: __("Type"), options: "\nCustomer\nLead" });
		mk("sales_owner", { fieldtype: "Link", options: "User", label: __("Sales Owner") });
		mk("estimator", { fieldtype: "Link", options: "User", label: __("Estimator") });
		mk("search", { fieldtype: "Data", label: __("Search"), placeholder: __("opportunity, quotation, customer…") });
		mk("estimation_status", { fieldtype: "Select", label: __("Estimation Status"), options: sel(m.estimation_statuses) });
		mk("quotation_status", { fieldtype: "Select", label: __("Quotation Status"), options: sel(m.quotation_statuses) });
		[["margin_min", __("Margin % from")], ["margin_max", __("Margin % to")], ["price_min", __("Quoting price from")], ["price_max", __("Quoting price to")],
			["days_min", __("Days to quote from")], ["days_max", __("Days to quote to")]].forEach(([k, l]) => mk(k, { fieldtype: "Float", label: l }));
		mk("latest_only", { fieldtype: "Check", label: __("Latest revision only") });
		mk("include_awaiting", { fieldtype: "Check", label: __("Include opportunities awaiting an estimate") });
		this.sync_controls();
	}

	sync_controls() {
		// Frappe fires each control's change callback asynchronously (and Link controls report their previous
		// value to it), so keep the guard up until every control has settled; otherwise a reset is undone.
		this._silent = true;
		const done = Object.entries(this.ctl || {}).map(([k, c]) => c.set_value(this.f[k] ?? (c.df.fieldtype === "Check" ? 0 : "")));
		Promise.all(done).catch(() => {}).then(() => setTimeout(() => {
			// Frappe's Link control can re-draw its previous value after being cleared; make the visible
			// field match the filter state, whatever the control did in between.
			Object.entries(this.ctl || {}).forEach(([k, c]) => {
				if (!["Link", "Data", "Select"].includes(c.df.fieldtype)) return;
				const want = this.f[k] ?? "";
				if (c.df.fieldtype === "Select" && k === "date_basis") return;
				if (c.$input && c.$input.val() !== want) {
					c.$input.val(want);
					c.value = want;
					c.last_value = want;
				}
			});
			this._silent = false;
		}, 700));
		this.$root.find(".armr-chip").each((_, b) => b.setAttribute("aria-pressed", b.dataset.preset === this.f.date_preset));
		this.$root.find(".armr-custom").prop("hidden", this.f.date_preset !== "custom");
		if (["margin_min", "margin_max", "price_min", "price_max", "days_min", "days_max"].some((k) => this.f[k] !== "" && this.f[k] != null)) this.$root.find(".armr-more").attr("open", true);
		this.render_stage_filter();
	}

	set(key, value) {
		this.f[key] = value;
		this.page_no = 1;
		this.debounced_refresh();
	}

	debounced_refresh() {
		clearTimeout(this._t);
		this._t = setTimeout(() => this.refresh(), 350);
	}

	reset() {
		this.f = Object.assign(this.defaults(), { company: this.meta ? this.meta.company : null });
		this.sort = { by: "opportunity_date", order: "desc" };
		r_store.set("filters", null);
		this.sync_controls();
		this.refresh();
	}

	// ------------------------------------------------------------------ loading
	query() {
		const f = Object.assign({}, this.f, { sort_by: this.sort.by, sort_order: this.sort.order });
		return f;
	}

	refresh(manual) {
		if (!this.meta) return;
		const seq = (this._seq = (this._seq || 0) + 1);
		r_store.set("filters", this.f);
		this.render_skeleton();
		this.$root.find(".armr-cards").addClass("is-loading");
		return r_call("get_report", { filters: JSON.stringify(this.query()) }).then((d) => {
			if (seq !== this._seq) return;
			this.data = d;
			this.render();
			if (manual) frappe.show_alert({ message: __("Report refreshed"), indicator: "green" });
		}).catch(() => seq === this._seq && this.render_error());
	}

	// ------------------------------------------------------------------ render
	money(v) {
		return `<bdi class="armr-money"><span class="armr-cur">${r_esc(this.data ? this.data.currency : "")}</span> ${r_num(v)}</bdi>`;
	}

	render() {
		const d = this.data;
		this.render_range();
		this.render_alerts();
		this.render_cards();
		this.render_stage_filter();
		this.render_active();
		this.sort_rows();
		this.render_table();
	}

	render_range() {
		const r = this.data.range;
		const fmt = (x) => (x ? frappe.datetime.str_to_user(x) : "…");
		this.$root.find(".armr-range").html(r.from || r.to ? `<b>${r_esc(r.label)}</b> · ${fmt(r.from)} – ${fmt(r.to)}` : `<b>${__("All Time")}</b>`);
	}

	render_alerts() {
		const d = this.data;
		const out = [];
		if (d.currencies.length > 1) out.push(__("These rows span several currencies ({0}); totals add them together. Filter by Company for exact totals.", [d.currencies.join(", ")]));
		if (d.truncated) out.push(__("Showing the first {0} rows only — narrow the filters.", [this.meta.max_rows]));
		this.$root.find(".armr-alerts").html(out.map((m) => `<div class="armr-alert">${r_esc(m)}</div>`).join(""));
	}

	render_cards() {
		const d = this.data;
		const active = (this.f.stage || []).slice().sort().join("|");
		this.$root.find(".armr-cards").removeClass("is-loading").html(d.cards.map((c) => {
			const clickable = c.key === "all" || !!c.stages;
			const on = c.key === "all" ? !active : c.stages && c.stages.slice().sort().join("|") === active;
			let big, small = "";
			if (c.kind === "days") big = c.amount == null ? "—" : `${r_num(c.amount, 1)} <small>${__("days")}</small>`;
			else if (["margin", "cost"].includes(c.key)) big = this.money(c.amount || 0);
			else {
				big = `${c.count}`;
				small = c.amount != null ? this.money(c.amount) : "";
			}
			const neg = c.key === "margin" && flt(c.amount) < 0;
			return `<${clickable ? "button type=\"button\"" : "div"} class="armr-kpi armr-kpi--${c.tone} ${on ? "is-on" : ""} ${neg ? "is-neg" : ""}" ${clickable ? `data-card="${c.key}" aria-pressed="${!!on}"` : ""}>
				<span class="armr-kpi__label">${r_esc(c.label)}</span>
				<span class="armr-kpi__big">${big}</span>
				${small ? `<span class="armr-kpi__amt">${small}</span>` : ""}
				<span class="armr-kpi__sub">${r_esc(c.sub || "")}</span>
			</${clickable ? "button" : "div"}>`;
		}).join(""));
		this.$root.find("[data-card]").on("click", (e) => {
			const c = d.cards.find((x) => x.key === e.currentTarget.dataset.card);
			const same = c.key === "all" ? !(this.f.stage || []).length : (this.f.stage || []).slice().sort().join("|") === (c.stages || []).slice().sort().join("|");
			this.f.stage = same || c.key === "all" ? [] : c.stages.slice();
			this.page_no = 1;
			this.refresh();
		});
	}

	render_stage_filter() {
		const stages = this.meta ? this.meta.stages : [];
		const counts = {};
		(this.data ? this.data.rows : []).forEach((r) => (counts[r.stage] = (counts[r.stage] || 0) + 1));
		this.$root.find(".armr-stagefilter").html(`<span class="armr-muted">${__("Status")}</span> ` + stages.map((s) => {
			const on = (this.f.stage || []).includes(s.value);
			return `<button type="button" class="armr-stage armr-stage--${s.color} ${on ? "is-on" : ""}" data-stage="${r_esc(s.value)}" aria-pressed="${on}">
				<span aria-hidden="true">${STAGE_GLYPH[s.color]}</span> ${r_esc(__(s.value))}${counts[s.value] ? ` <i>${counts[s.value]}</i>` : ""}</button>`;
		}).join(""));
		this.$root.find("[data-stage]").on("click", (e) => {
			const v = e.currentTarget.dataset.stage, cur = new Set(this.f.stage || []);
			cur.has(v) ? cur.delete(v) : cur.add(v);
			this.f.stage = [...cur];
			this.page_no = 1;
			this.refresh();
		});
	}

	render_active() {
		const def = this.defaults();
		// custom dates only matter while the Custom period is selected
		const keys = Object.keys(def).filter((k) => !["date_preset"].includes(k) && (this.f.date_preset === "custom" || !["from_date", "to_date"].includes(k)));
		let n = 0;
		keys.forEach((k) => {
			const v = this.f[k], dv = def[k];
			if (k === "company") return (n += v && v !== (this.meta && this.meta.company) ? 1 : 0);
			if (Array.isArray(v)) return (n += v.length ? 1 : 0);
			if ((v ?? "") !== (dv ?? "")) n += 1;
		});
		if (this.f.date_preset !== def.date_preset) n += 1;
		this.$root.find(".armr-active-n").text(n ? `· ${__("{0} changed", [n])}` : "");
		this.$root.find(".armr-active").html(n ? `<span class="armr-chipnote">${__("{0} filter(s) changed from default", [n])}</span> <button class="btn btn-xs btn-link armr-reset">${__("Reset")}</button>` : "");
		this.$root.find(".armr-reset").on("click", () => this.reset());
	}

	// ---- table
	visible_cols() {
		return this.meta.columns.filter((c) => !this.hidden_cols.has(c.key));
	}

	sort_rows() {
		const { by, order } = this.sort;
		const dir = order === "asc" ? 1 : -1;
		const rows = this.data.rows;
		const present = rows.filter((r) => r[by] != null), missing = rows.filter((r) => r[by] == null);
		present.sort((a, b) => {
			const x = a[by], y = b[by];
			return (typeof x === "string" ? x.localeCompare(y, undefined, { numeric: true, sensitivity: "base" }) : x - y) * dir;
		});
		this.data.rows = present.concat(missing);
	}

	cell(c, r) {
		const v = r[c.key];
		if (v == null || v === "") return `<span class="armr-muted">${["money", "percent", "int", "date"].includes(c.type) ? "—" : ""}</span>`;
		if (c.type === "link") return `<a href="${LINKS[c.key](v)}" target="_blank" rel="noopener">${r_esc(v)}</a>`;
		if (c.type === "date") return frappe.datetime.str_to_user(v);
		if (c.type === "money") return `<bdi class="armr-money ${c.key === "gp" && v < 0 ? "armr-neg" : ""}">${r_num(v)}</bdi>${c.key === "price" && (r.flags || []).some((f) => /differs/i.test(f)) ? ` <span class="armr-flag" title="${r_esc(r.notes)}" aria-label="${r_esc(r.notes)}">≠</span>` : ""}`;
		if (c.type === "percent") {
			const warn = this.meta.margin_warning;
			const cls = v < 0 ? "armr-neg" : v < warn ? "armr-low" : "armr-good";
			return `<span class="armr-pct ${cls}" title="${v < 0 ? __("Below cost") : v < warn ? __("Below the {0}% margin warning level", [warn]) : ""}">${r_num(v)}%</span>${c.key === "margin" && (r.flags || []).some((f) => /no estimated cost/i.test(f)) ? ` <span class="armr-flag" title="${r_esc(r.notes)}" aria-label="${r_esc(r.notes)}">!</span>` : ""}`;
		}
		if (c.type === "stage") {
			const color = (this.meta.stages.find((s) => s.value === v) || {}).color || "grey";
			return `<span class="armr-stage-pill armr-stage--${color}"><span aria-hidden="true">${STAGE_GLYPH[color]}</span> ${r_esc(__(v))}</span>`;
		}
		if (c.key === "notes") return `<span class="armr-note" title="${r_esc(v)}">${r_esc(v)}</span>`;
		return r_esc(v);
	}

	render_table() {
		const rows = this.data.rows;
		const cols = this.visible_cols();
		const total = rows.length;
		const pages = Math.max(1, Math.ceil(total / this.page_size));
		this.page_no = Math.min(this.page_no, pages);
		const slice = rows.slice((this.page_no - 1) * this.page_size, this.page_no * this.page_size);
		const cur = this.data.currency;
		const head = cols.map((c) => {
			const sorted = this.sort.by === c.key;
			const label = ["money"].includes(c.type) ? `${c.label} <span class="armr-cur">(${r_esc(cur)})</span>` : c.label;
			return `<th class="${["money", "percent"].includes(c.type) ? "armr-r" : ["date", "int", "stage"].includes(c.type) ? "armr-c" : ""}" aria-sort="${sorted ? (this.sort.order === "asc" ? "ascending" : "descending") : "none"}">
				<button type="button" class="armr-sort" data-sort="${c.key}">${label}<span class="armr-arrow" aria-hidden="true">${sorted ? (this.sort.order === "asc" ? "▲" : "▼") : ""}</span></button></th>`;
		}).join("");
		const body = slice.map((r) => `<tr>${cols.map((c) => `<td class="${["money", "percent"].includes(c.type) ? "armr-r" : ["date", "int", "stage"].includes(c.type) ? "armr-c" : c.type === "link" ? "armr-nowrap" : ""}">${this.cell(c, r)}</td>`).join("")}</tr>`).join("");
		// totals over every filtered row (not just this page)
		const sum = (k) => rows.reduce((a, r) => a + (r[k] == null ? 0 : flt(r[k])), 0);
		const priced = rows.filter((r) => r.price != null && r.cost != null);
		const p = priced.reduce((a, r) => a + r.price, 0), co = priced.reduce((a, r) => a + r.cost, 0);
		const days = rows.filter((r) => r.days_to_quote != null).map((r) => r.days_to_quote);
		const foot = cols.map((c, i) => {
			let t = i === 0 ? `<b>${__("Total")}</b> <span class="armr-muted">(${total})</span>` : "";
			if (["cost", "price", "gp", "materials_cost", "operations_cost"].includes(c.key)) t = `<b>${this.money(sum(c.key))}</b>`;
			if (c.key === "margin") t = `<b>${p ? r_num(((p - co) / p) * 100) + "%" : "—"}</b>`;
			if (c.key === "days_to_quote") t = `<b>${days.length ? r_num(days.reduce((a, b) => a + b, 0) / days.length, 1) : "—"}</b>`;
			return `<td class="${["money", "percent"].includes(c.type) ? "armr-r" : "armr-c"}">${t}</td>`;
		}).join("");
		this.$root.find(".armr-table").html(`<thead><tr>${head}</tr></thead><tbody>${body || `<tr><td colspan="${cols.length}"><div class="armr-empty"><b>${__("No rows match these filters")}</b><span>${__("Try a wider period or clear some filters.")}</span><button class="btn btn-sm btn-default armr-reset">${__("Reset filters")}</button></div></td></tr>`}</tbody>${total ? `<tfoot><tr>${foot}</tr></tfoot>` : ""}`);
		this.$root.find(".armr-table .armr-reset").on("click", () => this.reset());
		this.$root.find("[data-sort]").on("click", (e) => {
			const k = e.currentTarget.dataset.sort;
			this.sort = this.sort.by === k ? { by: k, order: this.sort.order === "asc" ? "desc" : "asc" } : { by: k, order: ["opportunity_date", "submitted_on", "cost", "price", "gp", "margin", "days_to_quote"].includes(k) ? "desc" : "asc" };
			r_store.set("sort", this.sort);
			this.sort_rows();
			this.render_table();
		});
		this.$root.find(".armr-count").html(total ? __("{0} row(s) · showing {1}–{2}", [total, (this.page_no - 1) * this.page_size + 1, Math.min(total, this.page_no * this.page_size)]) : __("0 rows"));
		this.$root.find(".armr-pager").html(pages > 1 ? `<button class="btn btn-xs btn-default" data-pg="prev" ${this.page_no === 1 ? "disabled" : ""}>‹ ${__("Prev")}</button>
			<span>${__("Page {0} of {1}", [this.page_no, pages])}</span><button class="btn btn-xs btn-default" data-pg="next" ${this.page_no === pages ? "disabled" : ""}>${__("Next")} ›</button>` : "");
		this.$root.find("[data-pg]").on("click", (e) => {
			this.page_no += e.currentTarget.dataset.pg === "next" ? 1 : -1;
			this.render_table();
			this.$root.find(".armr-tablecard")[0].scrollIntoView({ block: "start", behavior: "smooth" });
		});
	}

	render_skeleton() {
		this.$root.find(".armr-table").html(`<tbody>${[1, 2, 3, 4].map(() => `<tr class="armr-skel"><td><span></span><span></span><span></span><span></span></td></tr>`).join("")}</tbody>`);
	}

	render_error() {
		this.$root.find(".armr-table").html(`<tbody><tr><td><div class="armr-empty"><b>${__("Could not load the report")}</b><span>${__("Check your connection or permissions, then try again.")}</span><button class="btn btn-sm btn-default armr-retry">${__("Retry")}</button></div></td></tr></tbody>`);
		this.$root.find(".armr-retry").on("click", () => (this.meta ? this.refresh() : location.reload()));
	}

	choose_columns() {
		if (!this.meta) return;
		const d = new frappe.ui.Dialog({
			title: __("Choose Columns"),
			fields: this.meta.columns.map((c) => ({ fieldtype: "Check", fieldname: c.key, label: c.label, default: this.hidden_cols.has(c.key) ? 0 : 1 })),
			primary_action_label: __("Apply"),
			primary_action: (v) => {
				const chosen = this.meta.columns.filter((c) => v[c.key]);
				if (!chosen.length) return frappe.msgprint(__("Keep at least one column."));
				this.hidden_cols = new Set(this.meta.columns.filter((c) => !v[c.key]).map((c) => c.key));
				r_store.set("hidden-cols", [...this.hidden_cols]);
				d.hide();
				this.render_table();
			},
			secondary_action_label: __("Defaults"),
			secondary_action: () => {
				this.meta.columns.forEach((c) => d.set_value(c.key, c.visible ? 1 : 0));
			},
		});
		d.show();
	}

	// ------------------------------------------------------------------ export
	export_params() {
		return {
			filters: JSON.stringify(this.query()),
			columns: JSON.stringify(this.visible_cols().map((c) => c.key)),
			sort_by: this.sort.by, sort_order: this.sort.order,
		};
	}

	export(method) {
		if (!this.data) return;
		if (!this.data.rows.length) return frappe.msgprint(__("There are no rows to export for these filters."));
		open_url_post(`/api/method/${ARMR}${method}`, this.export_params());
		frappe.show_alert({ message: __("Preparing {0}…", [method === "export_excel" ? "Excel" : "PDF"]), indicator: "blue" });
	}

	export_pdf() {
		if (!this.data) return;
		if (!this.data.rows.length) return frappe.msgprint(__("There are no rows to export for these filters."));
		if (this.meta.pdf_available) return this.export("export_pdf");
		// server has no PDF engine: open a print-ready view and let the browser save it as PDF
		const w = window.open("", "_blank");
		if (!w) return frappe.msgprint(__("Allow pop-ups for this site to print the report."));
		w.document.write(`<p style="font-family:sans-serif">${__("Preparing print view…")}</p>`);
		r_call("get_print_html", this.export_params()).then((html) => {
			w.document.open();
			w.document.write(html);
			w.document.close();
			w.focus();
			setTimeout(() => w.print(), 500);
		}).catch(() => w.close());
	}
}
