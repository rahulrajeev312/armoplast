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
		const open = !!r_store.get("filters-open", false);
		this.$root.html(`
			<section class="armr-card armr-filters" aria-label="${__("Filters")}">
				<div class="armr-period">
					<div class="armr-chips" role="group" aria-label="${__("Period")}"></div>
					<div class="armr-range"></div>
				</div>
				<div class="armr-custom" hidden>
					<div data-f="from_date"></div><div data-f="to_date"></div>
				</div>
				<div class="armr-quick">
					<div class="armr-quick__f armr-quick__search" data-f="search"></div>
					<div class="armr-quick__f" data-f="company"></div>
					<div class="armr-quick__f" data-f="sales_owner"></div>
					<div class="armr-quick__f" data-f="estimator"></div>
					<button type="button" class="btn btn-default btn-sm armr-ftoggle" aria-expanded="${open}" aria-controls="armr-panel">
						${frappe.utils.icon("es-line-filter", "sm")}<span>${__("More filters")}</span><span class="armr-badge" hidden></span>
					</button>
				</div>
				<div class="armr-panel" id="armr-panel" ${open ? "" : "hidden"}>
					<div class="armr-grid">
						<div data-f="date_basis"></div><div data-f="opportunity"></div><div data-f="customer"></div>
						<div data-f="party_type"></div><div data-f="estimation_status"></div><div data-f="quotation_status"></div>
					</div>
					<div class="armr-grid armr-grid--num">
						<div data-f="margin_min"></div><div data-f="margin_max"></div><div data-f="price_min"></div>
						<div data-f="price_max"></div><div data-f="days_min"></div><div data-f="days_max"></div>
					</div>
					<div class="armr-stagefilter" role="group" aria-label="${__("Status")}"></div>
					<div class="armr-checks"><div data-f="latest_only"></div><div data-f="include_awaiting"></div></div>
				</div>
				<div class="armr-active" hidden></div>
			</section>
			<div class="armr-alerts"></div>
			<section class="armr-kpis" aria-label="${__("Summary")}"></section>
			<section class="armr-card armr-funnel" aria-label="${__("Pipeline by stage")}"></section>
			<section class="armr-card armr-tablecard" aria-label="${__("Results")}">
				<div class="armr-tbar">
					<div class="armr-count" aria-live="polite"></div>
					<div class="armr-tbar__right">
						<label class="armr-size">${__("Rows")} <select class="form-control input-xs">${[25, 50, 100, 250].map((n) => `<option value="${n}" ${n === this.page_size ? "selected" : ""}>${n}</option>`).join("")}</select></label>
						<button class="btn btn-xs btn-default armr-cols">${frappe.utils.icon("es-line-columns", "xs")} ${__("Columns")}</button>
					</div>
				</div>
				<div class="armr-tablewrap"><table class="armr-table" role="grid"></table></div>
				<div class="armr-mlist"></div>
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
		this.$root.find(".armr-ftoggle").on("click", (e) => {
			const now = e.currentTarget.getAttribute("aria-expanded") !== "true";
			e.currentTarget.setAttribute("aria-expanded", now);
			this.$root.find(".armr-panel").prop("hidden", !now);
			r_store.set("filters-open", now);
		});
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
		// the quick bar shows no labels, so the placeholder names the field and screen readers get an aria-label
		const ph = { search: __("Search opportunity, quotation, customer…"), sales_owner: __("Sales owner"), estimator: __("Estimator") };
		["search", "company", "sales_owner", "estimator"].forEach((k) => {
			const c = this.ctl[k];
			c.$input.attr("aria-label", c.df.label);
			if (ph[k]) c.$input.attr("placeholder", ph[k]);
		});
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
		this.$root.find(".armr-kpis, .armr-funnel").addClass("is-loading");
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
		this.render_kpis();
		this.render_funnel();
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

	card(key) {
		return (this.data.cards || []).find((c) => c.key === key) || {};
	}

	render_kpis() {
		const d = this.data, all = this.card("all"), gp = this.card("margin"), cost = this.card("cost"), speed = this.card("speed");
		const price = flt(gp.amount) + flt(cost.amount);
		const pct = price ? (flt(gp.amount) / price) * 100 : null;
		const won = d.rows.filter((r) => r.stage === "Won").length;
		const decided = d.rows.filter((r) => ["Won", "Lost", "Expired"].includes(r.stage)).length;
		const win = decided ? (won / decided) * 100 : null;
		const warn = flt(this.meta.margin_warning);
		const tiles = [
			{ key: "pipeline", label: __("Pipeline value"), big: this.money(all.amount || 0),
				sub: __("{0} opportunities · {1} rows", [all.count || 0, d.rows.length]) },
			{ key: "gp", label: __("Expected gross profit"), big: this.money(gp.amount || 0), neg: flt(gp.amount) < 0,
				sub: pct == null ? __("no priced estimates") : __("{0}% margin on {1}", [r_num(pct, 1), this.money(price)]),
				sub2: cost.amount ? `<span title="${r_esc(cost.sub || "")}">${__("Estimated cost {0}", [this.money(cost.amount)])}</span>` : "",
				meter: pct, tone: pct == null ? "" : pct < 0 ? "red" : pct < warn ? "amber" : "green" },
			{ key: "win", label: __("Win rate"), big: win == null ? "—" : `${r_num(win, 1)}<small>%</small>`,
				sub: decided ? __("{0} won of {1} decided", [won, decided]) : __("no decided quotations yet"), meter: win, tone: "green" },
			{ key: "speed", label: __("Avg days to quote"), big: speed.amount == null ? "—" : `${r_num(speed.amount, 1)} <small>${__("days")}</small>`,
				sub: r_esc(speed.sub || "") },
		];
		this.$root.find(".armr-kpis").removeClass("is-loading").html(tiles.map((t) => `
			<div class="armr-kpi ${t.neg ? "is-neg" : ""}" data-kpi="${t.key}">
				<span class="armr-kpi__label">${t.label}</span>
				<span class="armr-kpi__big">${t.big}</span>
				${t.meter != null ? `<span class="armr-meter armr-meter--${t.tone}" role="presentation"><i style="width:${Math.max(0, Math.min(100, t.meter))}%"></i></span>` : ""}
				<span class="armr-kpi__sub">${t.sub}</span>
				${t.sub2 ? `<span class="armr-kpi__sub">${t.sub2}</span>` : ""}
			</div>`).join(""));
	}

	render_funnel() {
		const flow = ["awaiting", "estimating", "qdraft", "quoted"], outcome = ["won", "notwon"];
		const active = (this.f.stage || []).slice().sort().join("|");
		const max = Math.max(1, ...flow.concat(outcome).map((k) => this.card(k).count || 0));
		const seg = (k) => {
			const c = this.card(k);
			if (!c.key) return "";
			const on = !!active && (c.stages || []).slice().sort().join("|") === active;
			return `<button type="button" class="armr-seg armr-seg--${c.tone} ${on ? "is-on" : ""} ${active && !on ? "is-dim" : ""}" data-card="${c.key}" aria-pressed="${on}">
				<span class="armr-seg__label">${r_esc(c.label)}</span>
				<span class="armr-seg__count">${c.count || 0}</span>
				<span class="armr-seg__amt">${c.amount != null ? this.money(c.amount) : "&nbsp;"}</span>
				<span class="armr-seg__bar" role="presentation"><i style="width:${((c.count || 0) / max) * 100}%"></i></span>
				<span class="armr-seg__sub">${r_esc(c.sub || "")}</span>
			</button>`;
		};
		this.$root.find(".armr-funnel").removeClass("is-loading").html(`
			<div class="armr-funnel__head">
				<span class="armr-funnel__title">${__("Pipeline by stage")}</span>
				<span class="armr-muted">${active ? `${__("Filtered to one stage")} · <button type="button" class="btn btn-xs btn-link armr-allstages" data-card="all">${__("Show all stages")}</button>` : __("Click a stage to filter the table")}</span>
			</div>
			<div class="armr-flow">
				<span class="armr-flow__group armr-flow__group--a">${__("In progress")}</span>
				<span class="armr-flow__group armr-flow__group--b">${__("Outcome")}</span>
				${flow.map(seg).join("")}${outcome.map(seg).join("")}
			</div>`);
		this.$root.find(".armr-funnel [data-card]").on("click", (e) => {
			const key = e.currentTarget.dataset.card, c = this.card(key);
			const same = key === "all" ? !(this.f.stage || []).length : (this.f.stage || []).slice().sort().join("|") === (c.stages || []).slice().sort().join("|");
			this.f.stage = same || key === "all" ? [] : c.stages.slice();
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

	active_filters() {
		const def = this.defaults(), out = [];
		const label = (k) => (this.ctl && this.ctl[k] ? this.ctl[k].df.label : k);
		Object.keys(def).forEach((k) => {
			if (["date_preset", "from_date", "to_date"].includes(k)) return; // the period chips already show these
			const v = this.f[k];
			if (k === "company") {
				if ((v || "") !== ((this.meta && this.meta.company) || "")) out.push({ k, text: `${label(k)}: ${v || __("All")}` });
				return;
			}
			if (k === "stage") {
				if ((v || []).length) out.push({ k, text: `${__("Status")}: ${v.map((s) => __(s)).join(", ")}` });
				return;
			}
			if ((v ?? "") === (def[k] ?? "") || (Array.isArray(v) && !v.length)) return;
			let shown = v;
			if (this.ctl && this.ctl[k] && this.ctl[k].df.fieldtype === "Check") shown = flt(v) ? __("Yes") : __("No");
			if (k === "date_basis") shown = ((this.meta.date_bases || []).find((b) => b.value === v) || {}).label || v;
			out.push({ k, text: `${label(k)}: ${shown}` });
		});
		return out;
	}

	render_active() {
		const list = this.active_filters();
		const panel_keys = ["date_basis", "opportunity", "customer", "party_type", "estimation_status", "quotation_status", "margin_min", "margin_max",
			"price_min", "price_max", "days_min", "days_max", "latest_only", "include_awaiting", "stage"];
		const in_panel = list.filter((a) => panel_keys.includes(a.k)).length;
		this.$root.find(".armr-badge").text(in_panel).prop("hidden", !in_panel);
		const $a = this.$root.find(".armr-active").prop("hidden", !list.length);
		$a.html(list.length ? list.map((a) => `<span class="armr-fchip">${r_esc(a.text)}<button type="button" data-clear="${a.k}" aria-label="${__("Remove filter {0}", [r_esc(a.text)])}">×</button></span>`).join("")
			+ `<button type="button" class="btn btn-xs btn-link armr-reset">${__("Clear all")}</button>` : "");
		$a.find("[data-clear]").on("click", (e) => {
			const k = e.currentTarget.dataset.clear;
			this.f[k] = k === "company" ? (this.meta && this.meta.company) || "" : this.defaults()[k];
			this.page_no = 1;
			this.sync_controls();
			this.refresh();
		});
		$a.find(".armr-reset").on("click", () => this.reset());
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

	align(c) {
		return ["money", "percent"].includes(c.type) ? "armr-r" : ["date", "int", "stage"].includes(c.type) ? "armr-c" : "";
	}

	render_table() {
		const rows = this.data.rows;
		const cols = this.visible_cols();
		const total = rows.length;
		const pages = Math.max(1, Math.ceil(total / this.page_size));
		this.page_no = Math.min(this.page_no, pages);
		const start = (this.page_no - 1) * this.page_size;
		const slice = rows.slice(start, start + this.page_size);
		const cur = this.data.currency;
		const head = cols.map((c) => {
			const sorted = this.sort.by === c.key;
			const label = c.type === "money" ? `${c.label} <span class="armr-cur">${r_esc(cur)}</span>` : c.label;
			return `<th class="${this.align(c)}" aria-sort="${sorted ? (this.sort.order === "asc" ? "ascending" : "descending") : "none"}">
				<button type="button" class="armr-sort" data-sort="${c.key}"><span class="armr-sort__t">${label}</span><span class="armr-arrow" aria-hidden="true">${sorted ? (this.sort.order === "asc" ? "▲" : "▼") : "↕"}</span></button></th>`;
		}).join("");
		// rows of the same opportunity that follow each other (its revisions) repeat the opportunity + customer quietly
		const body = slice.map((r, i) => {
			const prev = i ? slice[i - 1] : start ? rows[start - 1] : null;
			const rep = prev && prev.opportunity === r.opportunity;
			return `<tr class="${rep ? "is-rep" : ""}">${cols.map((c) => `<td class="${this.align(c)} ${c.type === "link" ? "armr-nowrap" : ""} ${c.key === "customer_name" ? "armr-cust" : ""} armr-col-${c.key}" ${c.key === "customer_name" && r.customer_name ? `title="${r_esc(r.customer_name)}"` : ""}>${this.cell(c, r)}</td>`).join("")}</tr>`;
		}).join("");
		// totals over every filtered row (not just this page)
		const sum = (k) => rows.reduce((a, r) => a + (r[k] == null ? 0 : flt(r[k])), 0);
		const priced = rows.filter((r) => r.price != null && r.cost != null);
		const p = priced.reduce((a, r) => a + r.price, 0), co = priced.reduce((a, r) => a + r.cost, 0);
		const days = rows.filter((r) => r.days_to_quote != null).map((r) => r.days_to_quote);
		const foot = cols.map((c, i) => {
			let t = i === 0 ? `${__("Total")} <span class="armr-muted">${__("{0} rows", [total])}</span>` : "";
			if (["cost", "price", "gp", "materials_cost", "operations_cost"].includes(c.key)) t = `<bdi class="armr-money ${c.key === "gp" && sum(c.key) < 0 ? "armr-neg" : ""}">${r_num(sum(c.key))}</bdi>`;
			if (c.key === "margin") t = p ? `${r_num(((p - co) / p) * 100)}%` : "—";
			if (c.key === "days_to_quote") t = days.length ? r_num(days.reduce((a, b) => a + b, 0) / days.length, 1) : "—";
			return `<td class="${i === 0 ? "" : this.align(c) || "armr-c"}">${t}</td>`;
		}).join("");
		const empty = `<div class="armr-empty">${frappe.utils.icon("es-line-search", "lg")}<b>${__("No rows match these filters")}</b><span>${__("Try a wider period or clear some filters.")}</span><button class="btn btn-sm btn-default armr-reset">${__("Reset filters")}</button></div>`;
		this.$root.find(".armr-table").html(`<thead><tr>${head}</tr></thead><tbody>${body || `<tr><td colspan="${cols.length}">${empty}</td></tr>`}</tbody>${total ? `<tfoot><tr>${foot}</tr></tfoot>` : ""}`);
		this.render_mobile(slice, empty);
		this.$root.find(".armr-tablecard .armr-reset").on("click", () => this.reset());
		this.$root.find("[data-sort]").on("click", (e) => {
			const k = e.currentTarget.dataset.sort;
			this.sort = this.sort.by === k ? { by: k, order: this.sort.order === "asc" ? "desc" : "asc" } : { by: k, order: ["opportunity_date", "submitted_on", "cost", "price", "gp", "margin", "days_to_quote"].includes(k) ? "desc" : "asc" };
			r_store.set("sort", this.sort);
			this.sort_rows();
			this.render_table();
		});
		this.$root.find(".armr-count").html(total ? __("Showing {0}–{1} of {2} rows", [start + 1, Math.min(total, start + this.page_size), `<b>${total}</b>`]) : __("0 rows"));
		this.render_pager(pages);
	}

	render_mobile(slice, empty) {
		const col = (k) => this.meta.columns.find((c) => c.key === k);
		const val = (k, r) => this.cell(col(k), r);
		this.$root.find(".armr-mlist").html(slice.length ? slice.map((r) => `
			<article class="armr-m">
				<div class="armr-m__top">${val("opportunity", r)}${val("stage", r)}</div>
				<div class="armr-m__cust">${r_esc(r.customer_name || "")}</div>
				<div class="armr-m__meta">${r.opportunity_date ? frappe.datetime.str_to_user(r.opportunity_date) : ""}${r.quotation ? ` · ${val("quotation", r)}` : ""}</div>
				${r.price != null || r.cost != null ? `<dl class="armr-m__nums">
					<div><dt>${__("Price")}</dt><dd>${val("price", r)}</dd></div>
					<div><dt>${__("Gross profit")}</dt><dd>${val("gp", r)}</dd></div>
					<div><dt>${__("Margin")}</dt><dd>${val("margin", r)}</dd></div>
				</dl>` : ""}
			</article>`).join("") : empty);
	}

	render_pager(pages) {
		const $p = this.$root.find(".armr-pager");
		if (pages <= 1) return $p.html("");
		const cur = this.page_no, nums = new Set([1, pages, cur - 1, cur, cur + 1].filter((n) => n >= 1 && n <= pages));
		let last = 0, html = "";
		[...nums].sort((a, b) => a - b).forEach((n) => {
			if (n - last > 1) html += `<span class="armr-pager__gap">…</span>`;
			html += `<button class="armr-pg ${n === cur ? "is-on" : ""}" data-pg="${n}" ${n === cur ? 'aria-current="page"' : ""}>${n}</button>`;
			last = n;
		});
		$p.html(`<button class="armr-pg" data-pg="prev" ${cur === 1 ? "disabled" : ""} aria-label="${__("Previous page")}">‹</button>${html}<button class="armr-pg" data-pg="next" ${cur === pages ? "disabled" : ""} aria-label="${__("Next page")}">›</button>`);
		$p.find("[data-pg]").on("click", (e) => {
			const v = e.currentTarget.dataset.pg;
			this.page_no = v === "next" ? cur + 1 : v === "prev" ? cur - 1 : +v;
			this.render_table();
			this.$root.find(".armr-tablecard")[0].scrollIntoView({ block: "start", behavior: "smooth" });
		});
	}

	render_skeleton() {
		this.$root.find(".armr-mlist").html("");
		this.$root.find(".armr-table").html(`<tbody>${[1, 2, 3, 4].map(() => `<tr class="armr-skel"><td><span></span><span></span><span></span><span></span></td></tr>`).join("")}</tbody>`);
	}

	render_error() {
		this.$root.find(".armr-mlist").html("");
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
