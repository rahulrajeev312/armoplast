// Armoplast Smart Estimation — /app/smart-estimation[/<estimation>]
// All costing is computed on the server (armoplast.estimation.costing); this page only renders it.

const ARMO_API = "armoplast.estimation.api.";
const ARMO_INS = "armoplast.estimation.insights.";
const ARMO_LOCKED = ["Generated", "Revised"];
const ARMO_PRODUCT_FIELDS = [
	"line_id", "item_group", "product_family", "description", "image", "attachments", "length_mm", "width_mm", "height_mm",
	"material_spec", "finish", "engraving", "color", "other_specs", "internal_notes", "quote_qty", "sales_uom",
	"stock_uom", "uom_conversion_factor", "bom_qty", "item_name_override", "pricing_mode", "target_margin",
	"markup", "selling_rate", "additional_cost", "additional_cost_note", "opportunity_requirement", "requirement_hash",
];
const ARMO_REQ_FIELDS = { product_family: "Product / requirement", item_group: "Item Group", quote_qty: "Qty", sales_uom: "UOM",
	description: "Scope", length_mm: "Length (mm)", width_mm: "Width (mm)", height_mm: "Height (mm)", material_spec: "Material",
	finish: "Finish", engraving: "Engraving", color: "Color", other_specs: "Other specs", internal_notes: "Notes for estimator",
	image: "Drawing", attachments: "Files" };
const ARMO_HEADER_FIELDS = ["company", "currency", "opportunity_from", "party_name", "customer_name", "contact_person",
	"contact_mobile", "contact_email", "opportunity_owner", "opportunity_date", "expected_closing"];

frappe.pages["smart-estimation"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Smart Estimation"), single_column: true });
	wrapper.armo = new ArmoEstimationPage(page, wrapper);
};

frappe.pages["smart-estimation"].on_page_show = function (wrapper) {
	wrapper.armo && wrapper.armo.on_show();
};

// ---------------------------------------------------------------------- helpers
function armo_call(method, args, opts = {}) {
	return new Promise((resolve, reject) => {
		frappe.call({
			method: (method.includes(".") ? "" : ARMO_API) + method,
			args: args || {},
			type: "POST",
			freeze: !!opts.freeze,
			freeze_message: opts.freeze_message,
			callback: (r) => resolve(r.message),
			error: (e) => reject(e),
		});
	});
}

const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
const uid = () => (window.crypto && crypto.randomUUID ? crypto.randomUUID().replace(/-/g, "") : frappe.utils.get_random(32));
const clone = (o) => JSON.parse(JSON.stringify(o || {}));
const num = (v) => (v === "" || v == null || isNaN(v) ? 0 : parseFloat(v));
const pct = (v) => `${flt(v || 0, 2).toFixed(2).replace(/\.?0+$/, "") || 0}%`;
const html2text = (h) => $("<div>").html(h || "").text();
const is_image = (url) => /\.(png|jpe?g|gif|webp|svg)(\?|$)/i.test(url || "");
const parse_json = (v, fallback) => {
	try {
		return v ? (typeof v === "string" ? JSON.parse(v) : v) : fallback;
	} catch (e) {
		return fallback;
	}
};
const store = {
	get(key, fallback) {
		try {
			return JSON.parse(localStorage.getItem(`armo:${frappe.session.user}:${key}`)) ?? fallback;
		} catch (e) {
			return fallback;
		}
	},
	set(key, value) {
		try {
			localStorage.setItem(`armo:${frappe.session.user}:${key}`, JSON.stringify(value));
		} catch (e) {
			/* storage unavailable – convenience only */
		}
	},
};

const STATUS_GLYPH = { Incomplete: "○", Ready: "●", "Needs Revision": "!", Generated: "✓", Draft: "○", Revised: "↺" };
function status_chip(status) {
	const cls = {
		Incomplete: "armo-chip--muted", Ready: "armo-chip--solid", "Needs Revision": "armo-chip--error",
		Generated: "armo-chip--ok", Draft: "armo-chip--muted", Revised: "armo-chip--muted",
	}[status] || "armo-chip--muted";
	const s = status || "Draft";
	return `<span class="armo-chip ${cls}"><span aria-hidden="true">${STATUS_GLYPH[s] || "○"}</span> ${esc(__(s))}</span>`;
}

const RATE_BADGE = (source) => {
	if (!source) return { code: "…", title: "" };
	if (source === "Missing") return { code: __("MISSING"), title: __("No estimation rate found"), cls: "error" };
	if (source === "Manual") return { code: __("MANUAL"), title: __("Manual rate (audited)"), cls: "warn" };
	if (source.startsWith("Price List")) return { code: "PL", title: source };
	if (source.startsWith("Valuation")) return { code: "VAL", title: source };
	if (source.startsWith("Last PO")) return { code: "PO", title: source };
	if (source.startsWith("Last Purchase")) return { code: "LPR", title: source };
	return { code: source.slice(0, 4).toUpperCase(), title: source };
};

// single notification area: a new message replaces the previous one; optional action (e.g. Undo)
const ArmoNotify = {
	show(message, kind = "info", action = null, ms = 4500) {
		let $n = $(".armo-notify");
		if (!$n.length) $n = $(`<div class="armo-notify" role="status" aria-live="polite"></div>`).appendTo("body");
		clearTimeout(this._t);
		$n.attr("data-kind", kind).html(`<span>${esc(message)}</span>${action ? `<button class="armo-notify__act">${esc(action.label)}</button>` : ""}<button class="armo-notify__x" aria-label="${__("Dismiss")}">✕</button>`).addClass("is-on");
		$n.find(".armo-notify__act").on("click", () => {
			action.fn();
			this.hide();
		});
		$n.find(".armo-notify__x").on("click", () => this.hide());
		this._t = setTimeout(() => this.hide(), action ? 7000 : ms);
	},
	hide() {
		$(".armo-notify").removeClass("is-on");
	},
};

function armo_lightbox(url, name) {
	const $lb = $(`<div class="armo-lightbox" role="dialog" aria-label="${esc(name || __("Drawing"))}" tabindex="-1">
		<figure>${is_image(url) ? `<img src="${esc(url)}" alt="${esc(name || "")}">` : ""}
		<figcaption>${esc(name || "")} · <a href="${esc(url)}" target="_blank" rel="noopener">${__("Open original")}</a></figcaption></figure>
		<button class="armo-lightbox__x" aria-label="${__("Close")}">✕</button></div>`).appendTo("body");
	// capture Escape before Bootstrap sees it, so closing the lightbox never closes the editor dialog underneath
	const on_key = (e) => {
		if (e.key !== "Escape") return;
		e.stopPropagation();
		e.preventDefault();
		close();
	};
	const close = () => {
		document.removeEventListener("keydown", on_key, true);
		$lb.remove();
	};
	document.addEventListener("keydown", on_key, true);
	$lb.on("click", (e) => (e.target === $lb[0] || $(e.target).is(".armo-lightbox__x")) && close());
	$lb.trigger("focus");
}

// Link dropdowns inside the editor grids live in scroll containers that would clip them.
// Float the list above everything, positioned from its input, and keep it attached while scrolling.
function armo_float_dropdown(control, registry) {
	const $input = control.$input;
	if (!$input || !$input.length) return;
	const place = () => {
		const ul = control.awesomplete && control.awesomplete.ul;
		if (!ul || ul.hasAttribute("hidden") || !document.contains($input[0])) return;
		const r = $input[0].getBoundingClientRect();
		const width = Math.max(r.width, 300);
		const left = Math.max(8, Math.min(r.left, window.innerWidth - width - 8));
		const below = window.innerHeight - r.bottom - 12;
		const above = r.top - 12;
		const flip = below < 160 && above > below; // open upwards when there is little room underneath
		const room = Math.max(120, Math.min(flip ? above : below, 320));
		Object.assign(ul.style, {
			position: "fixed", left: `${left}px`, right: "auto", width: `${width}px`, zIndex: 2000,
			maxHeight: `${room}px`, overflowY: "auto", top: flip ? "auto" : `${r.bottom + 2}px`, bottom: flip ? `${window.innerHeight - r.top + 2}px` : "auto",
		});
	};
	$input.on("awesomplete-open input", () => setTimeout(place, 0));
	registry && registry.push(place);
}

const ARMO_STATE = { settings: {} };

function armo_money(v, currency) {
	const cur = currency || frappe.defaults.get_default("currency");
	if (ARMO_STATE.settings.show_currency_code === 0) return `<bdi>${format_currency(v || 0, cur)}</bdi>`;
	return `<bdi class="armo-money"><span class="armo-cur">${esc(cur)}</span> ${format_number(v || 0, null, 2)}</bdi>`;
}

// ====================================================================== page
class ArmoEstimationPage {
	constructor(page, wrapper) {
		this.page = page;
		this.wrapper = wrapper;
		this.settings = {};
		this.ctx = null;
		this.dirty = false;
		this.busy = false;
		this.selected = new Set();
		this.expanded = new Set();
		this.costing_clipboard = null; // in-memory, scoped to the open estimation
		this.doc = this.blank_doc();
		this.$root = $(`<div class="armo"></div>`).appendTo(page.main);
		this.make_toolbar();
		this.make_layout();
		this.settings_ready = armo_call("get_estimation_settings").then((s) => {
			this.settings = s || {};
			ARMO_STATE.settings = this.settings;
			this.render();
		});
		$(window).on("beforeunload.armo", () => (this.dirty ? __("You have unsaved estimation changes") : undefined));
		$(wrapper).on("hide", () => this.on_hide());
		$(document).on("keydown.armo", (e) => {
			if (frappe.get_route()[0] !== "smart-estimation" || $(".modal.show").length) return;
			if ((e.ctrlKey || e.metaKey) && e.key === "s") {
				e.preventDefault();
				this.save_draft();
			}
		});
	}

	blank_doc() {
		return { name: null, status: "Draft", revision: 1, products: [], materials: [], operations: [], services: [], messages: {}, item_code_preview: {}, revision_chain: [] };
	}

	get locked() {
		return ARMO_LOCKED.includes(this.doc.status);
	}

	money(v) {
		return armo_money(v, this.doc.currency);
	}

	// ------------------------------------------------------------------ routing
	on_show() {
		const route = frappe.get_route();
		const name = route[1];
		const opts = frappe.route_options || {};
		frappe.route_options = null;
		if (name && name !== this.doc.name) {
			this.confirm_discard(() => this.load(name));
		} else if (!name && opts.opportunity) {
			this.confirm_discard(() => {
				this.reset();
				this.opp_control.set_value(opts.opportunity);
			});
		} else if (!name && this.doc.name) {
			this.reset();
		}
	}

	on_hide() {
		// leaving the page with unsaved work: keep it as a draft instead of losing it
		if (!this.dirty || this.locked || !this.doc.opportunity || this.busy) return;
		this.save_draft({ silent: true, no_route: true })
			.then((doc) => doc && ArmoNotify.show(__("Unsaved changes were kept as draft {0}", [doc.name]), "success"))
			.catch(() => {});
	}

	confirm_discard(fn) {
		if (!this.dirty) return fn();
		frappe.confirm(__("Discard unsaved changes to this estimation?"), () => {
			this.dirty = false;
			fn();
		});
	}

	reset() {
		this.costing_clipboard = null;
		this.doc = this.blank_doc();
		this.ctx = null;
		this.dirty = false;
		this.last_result = null;
		this.selected.clear();
		this.set_header_values();
		this.render();
	}

	load(name) {
		this.costing_clipboard = null;
		this.render_skeleton();
		return armo_call("get_estimation", { name }).then((doc) => {
			this.set_doc(doc);
			this.dirty = false;
			this.selected.clear();
			if (this.last_result && this.last_result.estimation !== name) this.last_result = null;
			return doc.opportunity ? this.fetch_context(doc.opportunity, true) : null;
		}).then(() => this.render());
	}

	set_doc(doc) {
		this.doc = Object.assign(this.blank_doc(), doc);
		this.set_header_values();
	}

	// ------------------------------------------------------------------ toolbar
	make_toolbar() {
		this.page.set_primary_action(__("Generate Items, BOMs & Draft Quotation"), () => this.generate(), "es-line-check");
		this.btn_add = this.page.add_button(__("Add Product"), () => this.open_editor(), { icon: "add" });
		this.btn_save = this.page.add_button(__("Save Draft"), () => this.save_draft());
		this.btn_validate = this.page.add_button(__("Validate"), () => this.validate());
		this.btn_revise = this.page.add_button(__("New Revision"), () => this.new_revision());
		this.page.add_menu_item(__("Add from Template / Past Product"), () => this.open_sources());
		this.page.add_menu_item(__("New Estimation"), () => this.confirm_discard(() => frappe.set_route("smart-estimation")));
		this.page.add_menu_item(__("New Revision"), () => this.new_revision());
		this.page.add_menu_item(__("Compare Revisions"), () => this.compare());
		this.page.add_menu_item(__("Linked Documents"), () => this.show_links());
		this.page.add_menu_item(__("Open Estimation Form"), () => this.doc.name && frappe.set_route("Form", "Armoplast Estimation", this.doc.name));
		this.page.add_menu_item(__("Pipeline Report"), () => frappe.set_route("estimation-report"));
		this.page.add_menu_item(__("Estimation List"), () => frappe.set_route("List", "Armoplast Estimation"));
		this.page.add_menu_item(__("Product Templates"), () => frappe.set_route("List", "Armoplast Product Template"));
		this.page.add_menu_item(__("Settings"), () => frappe.set_route("Form", "Armoplast Estimation Settings"));
	}

	// ------------------------------------------------------------------ layout
	make_layout() {
		this.$root.html(`
			<section class="armo-card armo-header" aria-label="${__("Opportunity")}">
				<div class="armo-header__top">
					<div class="armo-field armo-field--opp" data-ctl="opportunity"></div>
					<div class="armo-field" data-ctl="open_estimation"></div>
					<div class="armo-header__status"></div>
				</div>
				<nav class="armo-timeline" aria-label="${__("Revisions")}"></nav>
				<div class="armo-alerts"></div>
				<div class="armo-party"></div>
				<div class="armo-header__terms">
					<div class="armo-field" data-ctl="desired_delivery_date"></div>
					<div class="armo-field" data-ctl="valid_till"></div>
					<div class="armo-field" data-ctl="selling_price_list"></div>
					<div class="armo-field" data-ctl="tc_name"></div>
				</div>
				<div class="armo-reqs"></div>
				<details class="armo-enquiry"><summary>${__("Enquiry notes & attachments")}</summary><div class="armo-enquiry__body"></div></details>
			</section>
			<section class="armo-result" aria-live="polite"></section>
			<section class="armo-card armo-products" aria-label="${__("Products")}">
				<div class="armo-section-head">
					<h4>${__("Products")}</h4>
					<span class="armo-muted armo-products__hint">${__("Each line becomes its own Item + BOM. Drag ⋮⋮ to reorder — the Quotation keeps this order.")}</span>
				</div>
				<div class="armo-bulk" hidden></div>
				<div class="armo-table-wrap"><table class="armo-table armo-ptable" role="grid"></table></div>
				<div class="armo-empty"></div>
			</section>
			<section class="armo-summary" aria-live="polite"></section>
		`);
		const ctl = (key, df) => {
			const c = frappe.ui.form.make_control({ parent: this.$root.find(`[data-ctl="${key}"]`), df, render_input: true });
			c.refresh();
			return c;
		};
		this.opp_control = ctl("opportunity", {
			fieldtype: "Link", options: "Opportunity", fieldname: "opportunity", label: __("Opportunity"), reqd: 1,
			placeholder: __("Search by ID or customer"),
			change: () => this.on_opportunity_change(this.opp_control.get_value()),
		});
		this.open_control = ctl("open_estimation", {
			fieldtype: "Link", options: "Armoplast Estimation", fieldname: "open_estimation", label: __("Open Estimation"),
			placeholder: __("Reopen a saved estimation"),
			change: () => {
				const v = this.open_control.get_value();
				if (v && v !== this.doc.name) frappe.set_route("smart-estimation", v);
				setTimeout(() => this.open_control.set_value(""), 50);
			},
		});
		this.header_controls = {};
		[
			["desired_delivery_date", { fieldtype: "Date", label: __("Desired Delivery Date") }],
			["valid_till", { fieldtype: "Date", label: __("Quotation Valid Till") }],
			["selling_price_list", { fieldtype: "Link", options: "Price List", label: __("Selling Price List"), get_query: () => ({ filters: { selling: 1, enabled: 1 } }) }],
			["tc_name", { fieldtype: "Link", options: "Terms and Conditions", label: __("Terms") }],
		].forEach(([key, df]) => {
			this.header_controls[key] = ctl(key, Object.assign({ fieldname: key, change: () => {
				const v = this.header_controls[key].get_value();
				if ((this.doc[key] || "") !== (v || "")) {
					this.doc[key] = v;
					this.mark_dirty();
				}
			} }, df));
		});
		this.render();
	}

	set_header_values() {
		this._silent = true;
		this.opp_control && this.opp_control.set_value(this.doc.opportunity || "");
		Object.entries(this.header_controls || {}).forEach(([k, c]) => c.set_value(this.doc[k] || ""));
		this._silent = false;
	}

	mark_dirty() {
		if (this._silent) return;
		this.dirty = true;
		this.render_status();
	}

	// ------------------------------------------------------------------ opportunity
	on_opportunity_change(value) {
		if (this._silent || this._reverting) return;
		if (!value || value === this.doc.opportunity) return;
		const apply = () => this.fetch_context(value).then(() => {
			this.costing_clipboard = null;
			this.doc.opportunity = value;
			ARMO_HEADER_FIELDS.forEach((k) => (this.doc[k] = this.ctx[k]));
			this.mark_dirty();
			this.render();
			const pending = (this.ctx.requirements || []).filter((r) => r.estimation_status !== "Quoted");
			if (!this.doc.name && !this.doc.products.length && this.ctx.auto_import_requirements && pending.length) {
				return this.import_requirements(pending.map((r) => r.requirement_id), true);
			}
			if (this.doc.products.length) this.recalc();
		});
		if (this.locked) {
			this.revert_opportunity();
			frappe.msgprint(__("This estimation is locked. Create a New Revision or a New Estimation."));
			return;
		}
		if (this.doc.opportunity && this.doc.products.length) {
			frappe.confirm(
				__("Change Opportunity from {0} to {1}? Products are kept; party details will be refreshed.", [this.doc.opportunity, value]),
				apply,
				() => this.revert_opportunity()
			);
		} else {
			apply();
		}
	}

	revert_opportunity() {
		this._reverting = true;
		this.opp_control.set_value(this.doc.opportunity || "").then(() => (this._reverting = false));
	}

	fetch_context(opportunity, quiet) {
		return armo_call("get_opportunity_context", { opportunity }, { freeze: !quiet }).then((ctx) => {
			this.ctx = ctx;
			if (!this.doc.name) {
				ARMO_HEADER_FIELDS.forEach((k) => (this.doc[k] = ctx[k]));
				if (!this.doc.selling_price_list && ctx.selling_price_list) {
					this.doc.selling_price_list = ctx.selling_price_list;
					this._silent = true;
					this.header_controls.selling_price_list.set_value(ctx.selling_price_list);
					this._silent = false;
				}
			}
			this.render_header();
		});
	}

	// ------------------------------------------------------------------ rendering
	render() {
		this.render_header();
		this.render_timeline();
		this.render_result();
		this.render_products();
		this.render_summary();
		this.render_status();
	}

	render_skeleton() {
		this.$root.find(".armo-empty").hide();
		this.$root.find(".armo-ptable").html(`<tbody>${[1, 2, 3].map(() => `<tr class="armo-skel"><td colspan="11"><span></span><span></span><span></span></td></tr>`).join("")}</tbody>`);
	}

	render_status() {
		const d = this.doc;
		this.$root.find(".armo-header__status").html(`
			${d.name ? `<a class="armo-link armo-mono" href="/app/smart-estimation/${encodeURIComponent(d.name)}">${esc(d.name)}</a>` : `<span class="armo-muted">${__("Not saved yet")}</span>`}
			${this.dirty ? `<span class="armo-chip armo-chip--warn">● ${__("Unsaved")}</span>` : ""}
			${d.name ? `<button class="btn btn-xs btn-default armo-open-drawer">${__("Documents")}</button>` : ""}
		`);
		this.$root.find(".armo-open-drawer").on("click", () => this.show_links());
		const locked = this.locked;
		this.btn_add.toggle(!locked);
		this.btn_save.toggle(!locked);
		this.btn_validate.toggle(!locked);
		this.btn_revise && this.btn_revise.toggle(d.status === "Generated");
		this.page.set_primary_action(
			locked ? __("View Generated Documents") : __("Generate Items, BOMs & Draft Quotation"),
			() => (locked ? this.show_links() : this.generate())
		);
		const color = { Generated: "green", Ready: "blue", Revised: "gray" }[d.status] || (d.issues_count ? "red" : "orange");
		this.page.set_indicator(`${__(d.status || "Draft")} · ${__("Rev {0}", [d.revision || 1])}`, color);
	}

	render_timeline() {
		const chain = this.doc.revision_chain || [];
		const $t = this.$root.find(".armo-timeline");
		if (chain.length < 2) return $t.empty().hide();
		$t.show().html(`<span class="armo-muted">${__("Revisions")}</span>
			<ol>${chain.map((r) => `<li class="${r.name === this.doc.name ? "is-current" : ""}">
				<a href="/app/smart-estimation/${encodeURIComponent(r.name)}" ${r.name === this.doc.name ? 'aria-current="page"' : ""}>
					<b>${__("Rev {0}", [r.revision])}</b> <span>${esc(__(r.status))}</span>
					${r.quotation ? `<span class="armo-mono">${esc(r.quotation)}${r.quotation_status ? ` · ${esc(__(r.quotation_status))}` : ""}</span>` : ""}
					${r.total_quotation_amount ? `<span>${this.money(r.total_quotation_amount)}</span>` : ""}
				</a></li>`).join("")}</ol>
			<button class="btn btn-xs btn-default armo-compare">${__("Compare")}</button>`);
		$t.find(".armo-compare").on("click", () => this.compare());
	}

	render_header() {
		const c = this.ctx || {};
		const d = this.doc;
		const fmt_date = (x) => (x ? frappe.datetime.str_to_user(x) : null);
		const item = (label, value, cls = "") => (value ? `<div class="${cls}"><dt>${label}</dt><dd>${value}</dd></div>` : "");
		const party_href = d.party_name && d.opportunity_from ? `/app/${frappe.router.slug(d.opportunity_from)}/${encodeURIComponent(d.party_name)}` : null;
		const party_name = esc(d.customer_name || d.party_name || "");
		// show the Lead ID only when it differs from the display name (customers are named by their name)
		const party_extra = d.party_name && d.party_name !== d.customer_name ? ` · <span class="armo-mono">${esc(d.party_name)}</span>` : "";
		const contact = [d.contact_person, d.contact_mobile, d.contact_email].filter(Boolean).map(esc).join(" · ");
		this.$root.find(".armo-party").html(!d.opportunity ? `<div class="armo-muted">${__("Select an Opportunity to start.")}</div>` : `
			<dl class="armo-dl">
				${item(__("Customer / Lead"), `<b>${party_href ? `<a href="${party_href}">${party_name}</a>` : party_name}</b> <span class="armo-muted">${esc(__(d.opportunity_from || ""))}${party_extra}</span>`, "armo-dl__wide")}
				${item(__("Contact"), contact || `<span class="armo-muted">${__("No contact on the Opportunity")}</span>`, "armo-dl__wide")}
				${item(__("Company"), esc(d.company))}
				${item(__("Sales Owner"), esc(c.opportunity_owner_name || d.opportunity_owner || ""))}
				${item(__("Opportunity Date"), esc(fmt_date(d.opportunity_date) || ""))}
				${item(__("Expected Closing"), esc(fmt_date(d.expected_closing) || ""))}
				${item(__("Currency"), esc(d.currency))}
			</dl>
			<div class="armo-dl__actions">
				<a class="btn btn-xs btn-default" href="/app/opportunity/${encodeURIComponent(d.opportunity)}" target="_blank" rel="noopener">${__("Open Opportunity")}</a>
				${this.locked ? "" : `<button class="btn btn-xs btn-default armo-refresh-opp">${__("Refresh Details")}</button>`}
			</div>`);
		this.$root.find(".armo-refresh-opp").on("click", () => {
			this.fetch_context(d.opportunity).then(() => {
				ARMO_HEADER_FIELDS.forEach((k) => (this.doc[k] = this.ctx[k]));
				this.mark_dirty();
				this.render_header();
				ArmoNotify.show(__("Opportunity details refreshed"), "success");
			});
		});
		this.render_requirements();
		const warnings = [...(c.warnings || [])];
		let extra_alert = "";
		if (!d.name && c.generated_estimation) {
			const ge = c.generated_estimation;
			extra_alert = `<div class="armo-alert">${__(
				"Opportunity already has Generated Estimation {0}{1}. To revise and cancel & amend that Quotation, open it and click <b>New Revision</b>.",
				[`<a href="/app/smart-estimation/${encodeURIComponent(ge.name)}">${esc(ge.name)}</a>`, ge.quotation ? ` (${esc(ge.quotation)})` : ""]
			)}</div>`;
		}
		this.$root.find(".armo-alerts").html(extra_alert + warnings.map((w) => `<div class="armo-alert">${esc(w)}</div>`).join(""));
		const notes = (c.notes || []).map((n) => `<li>${esc(n.note)} <span class="armo-muted">— ${esc(n.added_by || "")}</span></li>`).join("");
		const items = (c.enquiry_items || []).map((i) => `<li>${esc(i.item_name || i.item_code)} × ${esc(i.qty)} ${esc(i.uom || "")}</li>`).join("");
		const files = (c.attachments || []).map((f) => `<li><a href="${esc(f.file_url)}" target="_blank" rel="noopener">${esc(f.file_name)}</a>${f.is_private ? ` <span class="armo-muted">(${__("private")})</span>` : ""}</li>`).join("");
		const count = (c.notes || []).length + (c.attachments || []).length;
		this.$root.find(".armo-enquiry summary").text(`${__("Enquiry notes & attachments")}${count ? ` (${count})` : ""}`);
		this.$root.find(".armo-enquiry__body").html(`
			<div><h6>${__("Notes")}</h6>${notes ? `<ul>${notes}</ul>` : `<div class="armo-muted">${__("No notes")}</div>`}</div>
			<div><h6>${__("Enquiry Items")}</h6>${items ? `<ul>${items}</ul>` : `<div class="armo-muted">${__("None")}</div>`}</div>
			<div><h6>${__("Attachments")}</h6>${files ? `<ul>${files}</ul>` : `<div class="armo-muted">${__("None")}</div>`}</div>`);
		Object.values(this.header_controls || {}).forEach((ctl) => ctl.$input && ctl.$input.prop("disabled", this.locked));
		this.opp_control && this.opp_control.$input && this.opp_control.$input.prop("disabled", this.locked);
	}

	// ---- sales requirements (Opportunity > Product Requirements)
	render_requirements() {
		const reqs = (this.ctx && this.ctx.requirements) || [];
		const $box = this.$root.find(".armo-reqs");
		if (!reqs.length) return $box.html(this.doc.opportunity ? `<div class="armo-muted armo-reqs__empty">${__("No product requirements on this Opportunity — sales can add them in its Product Requirements tab.")}</div>` : "");
		const here = new Set(this.doc.products.map((p) => p.opportunity_requirement).filter(Boolean));
		const avail = reqs.filter((r) => !here.has(r.requirement_id) && r.estimation_status !== "Quoted");
		const chip = (r) => here.has(r.requirement_id) ? `<span class="armo-chip armo-chip--ok">${__("In this estimation")}</span>`
			: r.estimation_status === "Quoted" ? `<span class="armo-chip">${__("Quoted")} · ${esc(r.armo_estimation || "")}</span>`
			: r.estimation_status === "In Estimation" ? `<span class="armo-chip armo-chip--warn">${__("In {0}", [esc(r.armo_estimation || "")])}</span>`
			: `<span class="armo-chip armo-chip--muted">${__("Pending")}</span>`;
		$box.html(`
			<div class="armo-reqs__head"><h6>${__("Product requirements from sales")} <span class="armo-muted">(${reqs.length})</span></h6>
				${!this.locked && avail.length ? `<button class="btn btn-xs btn-default armo-req-all">${__("Add all ({0})", [avail.length])}</button>` : ""}</div>
			<ul class="armo-reqs__list">${reqs.map((r) => `<li>
				<b>${esc(r.title)}</b> <span class="armo-muted">× ${esc(r.qty)} ${esc(r.uom || "")}${r.required_by ? ` · ${__("by {0}", [esc(frappe.datetime.str_to_user(r.required_by))])}` : ""}${r.target_price ? ` · ${__("target {0}", [this.money(r.target_price)])}` : ""}</span>
				${chip(r)}
				${!this.locked && !here.has(r.requirement_id) && r.estimation_status !== "Quoted" ? `<button class="btn btn-xs btn-link armo-req-add" data-id="${esc(r.requirement_id)}">+ ${__("Add")}</button>` : ""}
			</li>`).join("")}</ul>`);
		$box.find(".armo-req-add").on("click", (e) => this.import_requirements([e.currentTarget.dataset.id]));
		$box.find(".armo-req-all").on("click", () => this.import_requirements(avail.map((r) => r.requirement_id)));
	}

	import_requirements(ids, auto) {
		if (!ids.length || this.locked) return Promise.resolve();
		return frappe.xcall("armoplast.estimation.requirements.get_requirement_lines", { opportunity: this.doc.opportunity, requirement_ids: JSON.stringify(ids) })
			.then((rows) => {
				const here = new Set(this.doc.products.map((p) => p.opportunity_requirement).filter(Boolean));
				const lines = rows.map((r) => r.line).filter((l) => !here.has(l.opportunity_requirement));
				this.doc.products.push(...lines);
				this.mark_dirty();
				return this.recalc().then(() => {
					this.render();
					ArmoNotify.show(auto
						? __("{0} product requirement(s) from sales added — open each line to add materials, operations and pricing", [lines.length])
						: __("{0} requirement(s) added", [lines.length]), "success");
				});
			});
	}

	// ---- generated / result panel
	render_result() {
		const $r = this.$root.find(".armo-result");
		const d = this.doc;
		const r = this.last_result && this.last_result.estimation === d.name ? this.last_result : null;
		if (!d.quotation && !r) return $r.empty().hide();
		const q = (r && r.quotation) || d.quotation;
		const link = (dt, n) => `<a href="/app/${frappe.router.slug(dt)}/${encodeURIComponent(n)}" target="_blank" rel="noopener">${esc(n)}</a>`;
		let head = __("Quotation {0} was generated from this estimation", [q]);
		if (r) {
			head = r.already_generated ? __("Already generated — showing the existing documents")
				: r.quotation_action === "Update Draft" ? __("Draft Quotation {0} updated with this revision", [r.quotation])
					: r.quotation_action === "Cancel & Amend" ? __("Quotation {0} cancelled and amended as {1}", [r.previous_quotation, r.quotation])
						: __("Quotation {0} created with {1} Items and {2} BOMs", [r.quotation, r.items.length, r.boms.length]);
		}
		$r.show().html(`
			<div class="armo-result__card ${r && !r.already_generated ? "is-fresh" : ""}">
				<div class="armo-result__icon" aria-hidden="true">✓</div>
				<div class="armo-result__body">
					<div class="armo-result__title">${esc(head)}</div>
					${r ? `<div class="armo-result__lines">${(r.lines || []).map((l) => `<span>#${l.idx} ${link("Item", l.item_code)} · ${link("BOM", l.bom_no)}${l.bom_docstatus ? "" : ` <em>${__("draft")}</em>`} <i>${esc(l.action)}</i></span>`).join("")}</div>` : ""}
					${r ? (r.warnings || []).map((w) => `<div class="armo-alert">${esc(w)}</div>`).join("") : ""}
				</div>
				<div class="armo-result__actions">
					<a class="btn btn-sm btn-primary" href="/app/quotation/${encodeURIComponent(q)}" target="_blank" rel="noopener">${__("Open Quotation")}</a>
					<button class="btn btn-sm btn-default armo-print">${__("Print")}</button>
					<button class="btn btn-sm btn-default armo-email">${__("Email")}</button>
					${r ? `<button class="btn btn-sm btn-default armo-result-x" aria-label="${__("Dismiss")}">✕</button>` : ""}
				</div>
			</div>`);
		$r.find(".armo-print").on("click", () => window.open(`/printview?doctype=Quotation&name=${encodeURIComponent(q)}&format=${encodeURIComponent("Armoplast Quotation")}&trigger_print=1`, "_blank"));
		$r.find(".armo-email").on("click", () => this.email_quotation(q));
		$r.find(".armo-result-x").on("click", () => {
			this.last_result = null;
			this.render_result();
		});
	}

	email_quotation(q) {
		Promise.all([frappe.model.with_doctype("Quotation"), frappe.model.with_doc("Quotation", q)]).then(([, qdoc]) => {
			const composer = new frappe.views.CommunicationComposer({
				doc: qdoc,
				subject: __("Quotation {0}", [q]),
				recipients: this.doc.contact_email || "",
				attach_document_print: 1,
			});
			// opened without a form, the composer hides "attach print" and leaves the format list empty:
			// fill it ourselves with the Armoplast print format selected
			setTimeout(() => {
				const fields = composer.dialog && composer.dialog.fields_dict;
				if (!fields || !fields.select_print_format) return;
				const formats = frappe.meta.get_print_formats("Quotation");
				$(fields.attach_document_print.wrapper).toggle(true);
				$(fields.attach_document_print.input).prop("checked", true);
				$(fields.select_print_format.input).empty().add_options(formats)
					.val(formats.includes("Armoplast Quotation") ? "Armoplast Quotation" : formats[0]);
				$(fields.select_print_format.wrapper).toggle(true);
			}, 300);
		});
	}

	// ---- products table
	product_rows_html() {
		const d = this.doc;
		const locked = this.locked;
		return d.products.map((p, i) => {
			const code = p.item_code
				? `<a href="/app/item/${encodeURIComponent(p.item_code)}" target="_blank" rel="noopener">${esc(p.item_code)}</a>`
				: `<span class="armo-provisional" title="${__("Provisional – confirmed at generation")}">${esc((d.item_code_preview || {})[p.line_id] || "—")}</span>`;
			const msgs = (d.messages || {})[p.line_id] || [];
			const errors = msgs.filter((m) => m.level === "error");
			const warns = msgs.filter((m) => m.level === "warning");
			const files = parse_json(p.attachments, []);
			const thumb = p.image ? `<img src="${esc(p.image)}" alt="${__("Drawing")}" loading="lazy">` : `<span class="armo-thumb__ph" aria-hidden="true">${esc((p.product_family || p.item_group || "?").slice(0, 1))}</span>`;
			const scope = html2text(p.description).slice(0, 110);
			const open = this.expanded.has(p.line_id);
			const issue_btn = msgs.length ? `<button class="armo-issues-btn ${errors.length ? "is-error" : "is-warn"}" data-act="issues" aria-expanded="${open}">${errors.length ? __("{0} issue(s)", [errors.length]) : __("{0} warning(s)", [warns.length])} ${open ? "▴" : "▾"}</button>` : "";
			return `
			<tr data-idx="${i}" data-line="${p.line_id}" tabindex="0" class="armo-row ${errors.length ? "armo-row--error" : ""} ${this.selected.has(p.line_id) ? "is-selected" : ""}" ${locked ? "" : 'draggable="true"'}>
				<td class="armo-col-sel">${locked ? "" : `<input type="checkbox" class="armo-sel" aria-label="${__("Select line {0}", [i + 1])}" ${this.selected.has(p.line_id) ? "checked" : ""}>`}</td>
				<td class="armo-col-seq">${locked ? "" : `<span class="armo-drag" title="${__("Drag to reorder (or Alt+↑/↓)")}" aria-hidden="true">⋮⋮</span>`}<b>${i + 1}</b></td>
				<td class="armo-col-scope"><div class="armo-scope">
					<button class="armo-thumb" data-act="thumb" aria-label="${__("View drawing")}" ${p.image ? "" : "disabled"}>${thumb}${files.length > 1 ? `<span class="armo-thumb__n">${files.length}</span>` : ""}</button>
					<div>
						<div class="armo-scope__title">${esc(p.item_name_override || p.proposed_item_name || __("New product"))}</div>
						<div class="armo-muted armo-scope__desc" title="${esc(html2text(p.description))}">${esc(scope)}</div>
						${issue_btn}
					</div></div></td>
				<td class="armo-mono armo-col-code" data-label="${__("Item Code")}">${code}</td>
				<td class="armo-col-opt" data-label="${__("Item Group")}">${esc(p.item_group || "—")}</td>
				<td class="armo-num" data-label="${__("Qty")}">${esc(p.quote_qty || 0)} <span class="armo-muted">${esc(p.sales_uom || "")}</span></td>
				<td class="armo-num" data-label="${__("Est. Unit Cost")}">${p.has_missing_cost ? `<span class="armo-chip armo-chip--error">! ${__("Missing Cost")}</span>` : this.money(p.unit_cost_sales_uom)}</td>
				<td class="armo-num armo-strong" data-label="${__("Selling Rate")}">${this.money(p.selling_rate)}</td>
				<td class="armo-num armo-col-opt" data-label="${__("Est. Unit GP")}">${this.money(p.unit_gp)}<div class="armo-muted">${pct(p.gp_percent)}</div></td>
				<td class="armo-num armo-strong" data-label="${__("Line Amount")}">${this.money(p.line_amount)}</td>
				<td class="armo-col-status" data-label="${__("Status")}">${status_chip(p.line_status)}</td>
				<td class="armo-col-actions">
					<button class="btn btn-xs btn-default" data-act="edit">${locked ? __("View") : __("Edit")}</button>
					<div class="dropdown armo-rowmenu">
						<button class="btn btn-xs btn-default" data-toggle="dropdown" aria-haspopup="true" aria-expanded="false" aria-label="${__("More actions for line {0}", [i + 1])}">⋯</button>
						<div class="dropdown-menu dropdown-menu-right">
							${locked ? "" : `<a class="dropdown-item" data-act="dup" href="#">${__("Duplicate")}</a>`}
							<a class="dropdown-item" data-act="template" href="#">${__("Save as Template")}</a>
							${p.item_code ? `<a class="dropdown-item" href="/app/item/${encodeURIComponent(p.item_code)}" target="_blank" rel="noopener">${__("Open Item")}</a>` : ""}
							${p.bom_no ? `<a class="dropdown-item" href="/app/bom/${encodeURIComponent(p.bom_no)}" target="_blank" rel="noopener">${__("Open BOM")}</a>` : ""}
							${locked ? "" : `<div class="dropdown-divider"></div><a class="dropdown-item armo-danger" data-act="remove" href="#">${__("Remove")}</a>`}
						</div>
					</div>
				</td>
			</tr>
			${open ? `<tr class="armo-row-detail"><td></td><td colspan="11">
				<div class="armo-detail">
					${msgs.length ? `<ul>${msgs.map((m) => `<li class="armo-msg armo-msg--${m.level}">${m.level === "error" ? "!" : "⚠"} ${esc(m.message)}</li>`).join("")}</ul>` : ""}
					<div class="armo-detail__meta armo-muted">${__("Item Group")}: ${esc(p.item_group || "—")} · ${__("Est. GP / unit")}: ${this.money(p.unit_gp)} (${pct(p.gp_percent)}) · ${__("Batch cost")}: ${this.money(p.batch_cost)} / ${esc(p.bom_qty || 1)} ${esc(p.stock_uom || "")}</div>
				</div></td></tr>` : ""}`;
		}).join("");
	}

	render_products() {
		const d = this.doc;
		const $t = this.$root.find(".armo-ptable");
		const $empty = this.$root.find(".armo-empty");
		this.render_bulk();
		if (!d.products.length) {
			$t.empty();
			$empty.html(`<div class="armo-empty__box">
				<div class="armo-empty__title">${__("No products yet")}</div>
				<div class="armo-muted">${d.opportunity ? __("Add each custom manufactured product the customer asked for.") : __("Select an Opportunity, then add products.")}</div>
				${d.opportunity && !this.locked ? `<div class="armo-empty__actions"><button class="btn btn-primary btn-sm armo-add-first">${__("Add Product")}</button>
					<button class="btn btn-default btn-sm armo-add-src">${__("From Template / Past Product")}</button></div>` : ""}
			</div>`).show();
			$empty.find(".armo-add-first").on("click", () => this.open_editor());
			$empty.find(".armo-add-src").on("click", () => this.open_sources());
			return;
		}
		$empty.hide();
		const all = d.products.length && d.products.every((p) => this.selected.has(p.line_id));
		$t.html(`<thead><tr>
			<th class="armo-col-sel">${this.locked ? "" : `<input type="checkbox" class="armo-sel-all" aria-label="${__("Select all")}" ${all ? "checked" : ""}>`}</th>
			<th>#</th><th>${__("Product / Scope")}</th><th>${__("Item Code")}</th><th class="armo-col-opt">${__("Item Group")}</th>
			<th class="armo-num">${__("Qty")}</th><th class="armo-num">${__("Est. Unit Cost")}</th><th class="armo-num">${__("Selling Rate")}</th>
			<th class="armo-num armo-col-opt">${__("Est. Unit GP")}</th><th class="armo-num">${__("Line Amount")}</th><th>${__("Status")}</th><th><span class="sr-only">${__("Actions")}</span></th>
		</tr></thead><tbody>${this.product_rows_html()}</tbody>`);
		$t.find(".armo-sel-all").on("change", (e) => {
			d.products.forEach((p) => (e.target.checked ? this.selected.add(p.line_id) : this.selected.delete(p.line_id)));
			this.render_products();
		});
		$t.find("tr.armo-row").each((_, tr) => {
			const idx = +tr.dataset.idx;
			const p = d.products[idx];
			$(tr).on("click", "[data-act]", (e) => {
				e.preventDefault();
				e.stopPropagation();
				const act = e.currentTarget.dataset.act;
				if (act === "edit") this.open_editor(idx);
				if (act === "dup") this.duplicate(idx);
				if (act === "remove") this.remove(idx);
				if (act === "template") this.save_template_from_line(idx);
				if (act === "thumb") armo_lightbox(p.image, p.item_name_override || p.proposed_item_name);
				if (act === "issues") {
					this.expanded.has(p.line_id) ? this.expanded.delete(p.line_id) : this.expanded.add(p.line_id);
					this.render_products();
				}
			});
			$(tr).find(".armo-sel").on("change", (e) => {
				e.target.checked ? this.selected.add(p.line_id) : this.selected.delete(p.line_id);
				$(tr).toggleClass("is-selected", e.target.checked);
				this.render_bulk();
			});
			$(tr).on("dblclick", (e) => !$(e.target).closest("button,a,input,.dropdown").length && this.open_editor(idx));
			$(tr).on("keydown", (e) => {
				if (e.target !== tr) return;
				if (e.key === "Enter") this.open_editor(idx);
				if (e.altKey && (e.key === "ArrowUp" || e.key === "ArrowDown")) {
					e.preventDefault();
					this.move(idx, e.key === "ArrowUp" ? -1 : 1);
				}
			});
			if (!this.locked) this.bind_drag(tr, idx);
		});
	}

	bind_drag(tr, idx) {
		tr.addEventListener("dragstart", (e) => {
			if (!this._drag_from_handle) return e.preventDefault();
			this._drag_idx = idx;
			tr.classList.add("is-dragging");
			e.dataTransfer.effectAllowed = "move";
			e.dataTransfer.setData("text/plain", String(idx));
		});
		tr.addEventListener("dragend", () => {
			tr.classList.remove("is-dragging");
			this._drag_from_handle = false;
		});
		tr.addEventListener("dragover", (e) => {
			if (this._drag_idx == null) return;
			e.preventDefault();
			tr.classList.add("is-dropzone");
		});
		tr.addEventListener("dragleave", () => tr.classList.remove("is-dropzone"));
		tr.addEventListener("drop", (e) => {
			e.preventDefault();
			tr.classList.remove("is-dropzone");
			const from = this._drag_idx;
			this._drag_idx = null;
			if (from == null || from === idx) return;
			const [moved] = this.doc.products.splice(from, 1);
			this.doc.products.splice(idx, 0, moved);
			this.mark_dirty();
			this.render_products();
			ArmoNotify.show(__("Line moved to position {0}", [idx + 1]), "info");
		});
		$(tr).find(".armo-drag").on("mousedown touchstart", () => (this._drag_from_handle = true));
	}

	render_bulk() {
		const $b = this.$root.find(".armo-bulk");
		const n = this.doc.products.filter((p) => this.selected.has(p.line_id)).length;
		if (!n || this.locked) return $b.attr("hidden", true).empty();
		$b.removeAttr("hidden").html(`<b>${__("{0} selected", [n])}</b>
			<button class="btn btn-xs btn-default" data-bulk="margin">${__("Set Target Margin")}</button>
			<button class="btn btn-xs btn-default" data-bulk="group">${__("Set Item Group")}</button>
			<button class="btn btn-xs btn-default" data-bulk="dup">${__("Duplicate")}</button>
			<button class="btn btn-xs btn-default armo-danger" data-bulk="remove">${__("Remove")}</button>
			<button class="btn btn-xs btn-link" data-bulk="clear">${__("Clear selection")}</button>`);
		$b.find("[data-bulk]").on("click", (e) => this.bulk(e.currentTarget.dataset.bulk));
	}

	bulk(action) {
		const lines = this.doc.products.filter((p) => this.selected.has(p.line_id));
		if (action === "clear") {
			this.selected.clear();
			return this.render_products();
		}
		if (action === "margin") {
			return frappe.prompt({ fieldtype: "Percent", fieldname: "m", label: __("Target Margin %"), reqd: 1, default: this.settings.default_target_margin },
				(v) => {
					lines.forEach((p) => Object.assign(p, { pricing_mode: "Target Margin", target_margin: v.m }));
					this.mark_dirty();
					this.recalc().then(() => ArmoNotify.show(__("Target margin {0} applied to {1} line(s)", [pct(v.m), lines.length]), "success"));
				}, __("Set Target Margin"), __("Apply"));
		}
		if (action === "group") {
			return frappe.prompt({ fieldtype: "Link", options: "Item Group", fieldname: "g", label: __("Item Group"), reqd: 1,
				get_query: () => ({ query: "armoplast.estimation.api.item_group_query" }) },
			(v) => {
				lines.forEach((p) => (p.item_group = v.g));
				this.mark_dirty();
				this.recalc().then(() => ArmoNotify.show(__("Item Group set on {0} line(s)", [lines.length]), "success"));
			}, __("Set Item Group"), __("Apply"));
		}
		if (action === "dup") {
			lines.forEach((p) => this.duplicate(this.doc.products.indexOf(p), true));
			this.selected.clear();
			this.mark_dirty();
			return this.recalc().then(() => ArmoNotify.show(__("{0} line(s) duplicated", [lines.length]), "success"));
		}
		if (action === "remove") {
			return frappe.confirm(__("Remove {0} selected line(s)?", [lines.length]), () => {
				const snapshot = clone({ products: this.doc.products, materials: this.doc.materials, operations: this.doc.operations, services: this.doc.services });
				const ids = new Set(lines.map((p) => p.line_id));
				this.doc.products = this.doc.products.filter((p) => !ids.has(p.line_id));
				this.doc.materials = this.doc.materials.filter((r) => !ids.has(r.line_id));
				this.doc.operations = this.doc.operations.filter((r) => !ids.has(r.line_id));
				this.doc.services = (this.doc.services || []).filter((r) => !ids.has(r.line_id));
				this.selected.clear();
				this.mark_dirty();
				this.recalc().then(() => this.render());
				ArmoNotify.show(__("{0} line(s) removed", [lines.length]), "info", { label: __("Undo"), fn: () => this.restore(snapshot) });
			});
		}
	}

	restore(snapshot) {
		Object.assign(this.doc, snapshot);
		this.mark_dirty();
		this.recalc().then(() => this.render());
	}

	render_summary() {
		const d = this.doc;
		const missing = d.products.filter((p) => p.has_missing_cost).length;
		const issues = d.products.filter((p) => ["Incomplete", "Needs Revision"].includes(p.line_status)).length;
		const cost = num(d.total_estimated_cost), value = num(d.total_quotation_amount), gp = num(d.total_estimated_gp);
		const mat = num(d.total_material_cost), ops = num(d.total_operation_cost), svc = num(d.total_service_cost), other = num(d.total_other_cost);
		const share = (part, whole) => (whole > 0 ? pct((part / whole) * 100) : "0%");
		// the bar shows how the quotation value is made up; a loss shows as a cost-only bar with a warning
		const seg = (v) => (value > 0 ? Math.max(0, (Math.max(v, 0) / Math.max(value, cost)) * 100) : 0);
		const bar = d.products.length && (cost > 0 || value > 0) ? `
			<div class="armo-split" role="img" aria-label="${__("Quotation value split: materials {0}, operations {1}, other {2}, profit {3}", [share(mat, value), share(ops, value), share(other, value), share(gp, value)])}">
				<span class="armo-split__seg armo-split__seg--mat" style="width:${seg(mat)}%" title="${__("Raw materials")}: ${share(mat, value)} ${__("of quotation value")}"></span>
				<span class="armo-split__seg armo-split__seg--ops" style="width:${seg(ops)}%" title="${__("Operations")}: ${share(ops, value)} ${__("of quotation value")}"></span>
				${svc > 0 ? `<span class="armo-split__seg armo-split__seg--svc" style="width:${seg(svc)}%" title="${__("External services")}: ${share(svc, value)} ${__("of quotation value")}"></span>` : ""}
				${other > 0 ? `<span class="armo-split__seg armo-split__seg--oth" style="width:${seg(other)}%" title="${__("Overhead & additional")}: ${share(other, value)} ${__("of quotation value")}"></span>` : ""}
				<span class="armo-split__seg armo-split__seg--gp" style="width:${seg(gp)}%" title="${__("Gross profit")}: ${share(gp, value)} ${__("of quotation value")}"></span>
			</div>
			<div class="armo-split__legend">
				<span><i class="armo-split__dot armo-split__seg--mat"></i>${__("Raw materials")} ${share(mat, value)}</span>
				<span><i class="armo-split__dot armo-split__seg--ops"></i>${__("Operations")} ${share(ops, value)}</span>
				${svc > 0 ? `<span><i class="armo-split__dot armo-split__seg--svc"></i>${__("External services")} ${share(svc, value)}</span>` : ""}
				${other > 0 ? `<span><i class="armo-split__dot armo-split__seg--oth"></i>${__("Overhead & additional")} ${share(other, value)}</span>` : ""}
				<span><i class="armo-split__dot armo-split__seg--gp"></i>${gp < 0 ? __("Loss") : __("Profit")} ${share(gp, value)}</span>
				<em>${__("% of quotation value")}</em>
			</div>` : "";
		this.$root.find(".armo-summary").html(`
			<div class="armo-sum__grid">
				<div class="armo-sum__block">
					<h6>${__("Estimated cost")} <span class="armo-sum__count">${d.products.length} ${d.products.length === 1 ? __("product") : __("products")}</span></h6>
					<div class="armo-sum__row"><span>${__("Raw materials")}</span><b>${this.money(mat)}</b><em>${share(mat, cost)}</em></div>
					<div class="armo-sum__row"><span>${__("Operations")}</span><b>${this.money(ops)}</b><em>${share(ops, cost)}</em></div>
					${svc > 0 ? `<div class="armo-sum__row"><span>${__("External services")}</span><b>${this.money(svc)}</b><em>${share(svc, cost)}</em></div>` : ""}
					${other > 0 ? `<div class="armo-sum__row"><span>${__("Overhead & additional")}</span><b>${this.money(other)}</b><em>${share(other, cost)}</em></div>` : ""}
					<div class="armo-sum__row armo-sum__row--total"><span>${__("Total cost")}</span><b>${this.money(cost)}</b><em>100%</em></div>
				</div>
				<div class="armo-sum__block">
					<h6>${__("Quotation & profit")}</h6>
					<div class="armo-sum__row armo-sum__row--total"><span>${__("Quotation value")}</span><b>${this.money(value)}</b><em></em></div>
					<div class="armo-sum__row"><span>${__("Est. gross profit")}</span><b class="${gp < 0 ? "armo-down" : ""}">${this.money(gp)}</b><em class="${gp < 0 ? "armo-down" : ""}">${pct(d.gp_percent)}</em></div>
					<div class="armo-sum__row"><span>${__("Margin — GP as % of price")}</span><b>${pct(d.gp_percent)}</b><em></em></div>
					<div class="armo-sum__row"><span>${__("Markup — GP as % of cost")}</span><b>${pct(d.markup_percent)}</b><em></em></div>
				</div>
			</div>
			${bar}
			<div class="armo-summary__note">${missing ? `<span class="armo-chip armo-chip--error">! ${__("{0} missing cost", [missing])}</span> ` : ""}${issues ? `<span class="armo-chip armo-chip--warn">${__("{0} need attention", [issues])}</span> ` : ""}${gp < 0 ? `<span class="armo-chip armo-chip--error">! ${__("Quoting below cost")}</span> ` : ""}<span>${__("Estimates only — not realised manufacturing cost.")}</span></div>
		`);
	}

	// ------------------------------------------------------------------ product list ops
	payload() {
		const d = this.doc;
		return {
			name: d.name, modified: d.modified, opportunity: d.opportunity,
			desired_delivery_date: d.desired_delivery_date, valid_till: d.valid_till,
			selling_price_list: d.selling_price_list, tc_name: d.tc_name, estimator_notes: d.estimator_notes,
			products: d.products, materials: d.materials, operations: d.operations, services: d.services || [],
		};
	}

	apply_server(doc, keep_dirty) {
		const name = this.doc.name, modified = this.doc.modified;
		this.doc = Object.assign(this.blank_doc(), doc);
		if (doc.is_new) {
			this.doc.name = name;
			this.doc.modified = modified;
		}
		if (!keep_dirty) this.dirty = false;
		this.render();
	}

	recalc() {
		if (!this.doc.opportunity) return Promise.resolve();
		const seq = (this._calc_seq = (this._calc_seq || 0) + 1);
		return armo_call("calculate_estimate", { payload: JSON.stringify(this.payload()) }).then((doc) => {
			if (seq !== this._calc_seq) return;
			const keep = { name: this.doc.name, modified: this.doc.modified, revision_chain: this.doc.revision_chain, quotation: this.doc.quotation };
			const status = this.doc.status;
			this.doc = Object.assign(this.blank_doc(), doc, keep);
			if (!keep.name) this.doc.status = status;
			this.render();
		});
	}

	duplicate(idx, quiet) {
		const src = this.doc.products[idx];
		const line_id = uid();
		const p = Object.assign(clone(src), { line_id, item_code: null, bom_no: null, prev_item_code: null, prev_bom_no: null,
			prev_fingerprint: null, generation_action: null, name: null, item_name_override: null });
		this.doc.services = this.doc.services || [];
		const copy_rows = (t) => this.doc[t].filter((r) => r.line_id === src.line_id).map((r) => Object.assign(clone(r), { line_id, name: null }));
		this.doc.products.splice(idx + 1, 0, p);
		this.doc.materials.push(...copy_rows("materials"));
		this.doc.operations.push(...copy_rows("operations"));
		this.doc.services.push(...copy_rows("services"));
		if (quiet) return;
		this.mark_dirty();
		this.recalc();
		ArmoNotify.show(__("Line duplicated — edit it to make it a distinct scope"), "info");
	}

	remove(idx) {
		const snapshot = clone({ products: this.doc.products, materials: this.doc.materials, operations: this.doc.operations, services: this.doc.services });
		const p = this.doc.products[idx];
		this.doc.products.splice(idx, 1);
		this.doc.materials = this.doc.materials.filter((r) => r.line_id !== p.line_id);
		this.doc.operations = this.doc.operations.filter((r) => r.line_id !== p.line_id);
		this.doc.services = (this.doc.services || []).filter((r) => r.line_id !== p.line_id);
		this.selected.delete(p.line_id);
		this.mark_dirty();
		this.recalc().then(() => this.render());
		if (!this.doc.products.length) this.render();
		ArmoNotify.show(__("Line {0} removed", [idx + 1]), "info", { label: __("Undo"), fn: () => this.restore(snapshot) });
	}

	move(idx, delta) {
		const j = idx + delta;
		const arr = this.doc.products;
		if (j < 0 || j >= arr.length) return;
		[arr[idx], arr[j]] = [arr[j], arr[idx]];
		this.mark_dirty();
		this.render_products();
		this.$root.find(`tr.armo-row[data-idx="${j}"]`).trigger("focus");
	}

	// ------------------------------------------------------------------ templates / past products
	open_sources() {
		if (this.locked) return frappe.msgprint(__("This estimation is locked. Create a New Revision first."));
		if (!this.doc.opportunity) return frappe.msgprint(__("Select an Opportunity first"));
		const d = new frappe.ui.Dialog({
			title: __("Add from Template or Past Product"),
			size: "large",
			fields: [{ fieldtype: "Data", fieldname: "q", label: __("Search"), placeholder: __("Name, family or product…") }, { fieldtype: "HTML", fieldname: "list" }],
		});
		const $list = d.fields_dict.list.$wrapper;
		const search = frappe.utils.debounce(() => {
			$list.html(`<div class="armo-muted">${__("Searching…")}</div>`);
			armo_call(ARMO_INS + "list_product_sources", { txt: d.get_value("q") || "" }).then((rows) => {
				if (!rows.length) return $list.html(`<div class="armo-muted">${__("Nothing found. Save a product as a template from its ⋯ menu or the editor.")}</div>`);
				$list.html(`<div class="armo-sources">${rows.map((r, i) => `<button class="armo-source" data-i="${i}">
					<span class="armo-chip ${r.kind === "template" ? "armo-chip--solid" : "armo-chip--muted"}">${r.kind === "template" ? __("Template") : __("Past")}</span>
					<span><b>${esc(r.title || __("Untitled"))}</b><br><span class="armo-muted">${esc(r.item_group || "")} ${r.subtitle ? "· " + esc(r.subtitle) : ""}</span></span></button>`).join("")}</div>`);
				$list.find(".armo-source").on("click", (e) => {
					const r = rows[+e.currentTarget.dataset.i];
					armo_call(ARMO_INS + "get_product_source", { kind: r.kind, name: r.name, line_id: r.line_id }, { freeze: true }).then((def) => {
						d.hide();
						this.add_definition(def);
					});
				});
			});
		}, 300);
		d.fields_dict.q.$input.on("input", search);
		d.show();
		search();
	}

	add_definition(def) {
		const p = Object.assign({ pricing_mode: this.settings.default_pricing_mode || "Target Margin" }, def.product);
		this.doc.products.push(p);
		this.doc.materials.push(...def.materials);
		this.doc.operations.push(...def.operations);
		this.doc.services = (this.doc.services || []).concat(def.services || []);
		this.mark_dirty();
		this.recalc().then(() => {
			ArmoNotify.show(__("Product added — review quantities and price"), "success");
			this.open_editor(this.doc.products.length - 1);
		});
	}

	save_template_from_line(idx) {
		const p = this.doc.products[idx];
		this.save_template({
			product: p,
			materials: this.doc.materials.filter((r) => r.line_id === p.line_id),
			operations: this.doc.operations.filter((r) => r.line_id === p.line_id),
			services: (this.doc.services || []).filter((r) => r.line_id === p.line_id),
		}, p.product_family || p.proposed_item_name);
	}

	save_template(definition, default_title) {
		frappe.prompt({ fieldtype: "Data", fieldname: "title", label: __("Template Name"), reqd: 1, default: default_title || "" }, (v) => {
			armo_call(ARMO_INS + "save_product_template", { title: v.title, payload: JSON.stringify(definition) })
				.then(() => ArmoNotify.show(__("Template “{0}” saved", [v.title]), "success"));
		}, __("Save as Template"), __("Save"));
	}

	// ------------------------------------------------------------------ persistence
	save_draft(opts = {}) {
		if (this.locked) return Promise.resolve();
		if (!this.doc.opportunity) {
			if (!opts.silent) frappe.msgprint(__("Select an Opportunity first"));
			return Promise.reject();
		}
		if (this.busy) return Promise.reject();
		this.busy = true;
		return armo_call("save_estimation_draft", { payload: JSON.stringify(this.payload()) }, { freeze: !opts.silent, freeze_message: __("Saving draft…") })
			.then((doc) => {
				const was_new = !this.doc.name;
				this.apply_server(doc);
				if (!opts.silent) ArmoNotify.show(__("Estimation {0} saved", [doc.name]), "success");
				if (!opts.no_route && (was_new || frappe.get_route()[1] !== doc.name)) {
					frappe.route_options = null;
					frappe.set_route("smart-estimation", doc.name);
				}
				return doc;
			})
			.finally(() => (this.busy = false));
	}

	ensure_saved() {
		return this.dirty || !this.doc.name ? this.save_draft() : Promise.resolve(this.doc);
	}

	validate() {
		this.ensure_saved().then(() => armo_call("validate_estimation", { name: this.doc.name }, { freeze: true }))
			.then((doc) => {
				this.apply_server(doc);
				if (doc.can_generate) return ArmoNotify.show(__("All lines are ready to generate"), "success");
				// open the issue details of every line that needs attention
				doc.products.forEach((p) => ((doc.messages || {})[p.line_id] || []).length && this.expanded.add(p.line_id));
				this.render_products();
				ArmoNotify.show(__("Some lines need attention — see the highlighted rows"), "warn");
			})
			.catch(() => {});
	}

	show_issues(title) {
		const rows = this.doc.products.map((p, i) => {
			const msgs = (this.doc.messages || {})[p.line_id] || [];
			if (!msgs.length) return "";
			return `<li><b>#${i + 1} ${esc(p.item_name_override || p.proposed_item_name || "")}</b> ${status_chip(p.line_status)}<ul>${msgs.map((m) =>
				`<li class="armo-msg armo-msg--${m.level}">${esc(m.message)}</li>`).join("")}</ul></li>`;
		}).join("");
		frappe.msgprint({ title, indicator: "orange", message: rows ? `<ul class="armo-issues">${rows}</ul>` : "" });
	}

	// ------------------------------------------------------------------ generation
	generate() {
		if (this.locked) return this.show_links();
		if (!this.doc.products.length) return frappe.msgprint(__("Add at least one product first"));
		if (this.busy) return;
		this.ensure_saved()
			.then(() => armo_call("get_generation_preview", { name: this.doc.name }, { freeze: true }))
			.then((pv) => {
				if (pv.missing_permissions && pv.missing_permissions.length) {
					return frappe.msgprint({ title: __("Not permitted"), indicator: "red",
						message: __("You need permission for: {0}", [pv.missing_permissions.join(", ")]) });
				}
				if (pv.quotation && pv.quotation.blocked) {
					return frappe.msgprint({ title: __("Quotation Already Ordered"), indicator: "orange",
						message: esc(pv.quotation.reason || "") });
				}
				const blocked = pv.lines.filter((l) => l.status !== "Ready");
				if (blocked.length) {
					this.doc.messages = pv.messages;
					blocked.forEach((l) => this.expanded.add(l.line_id));
					this.render_products();
					return this.show_issues(__("Fix these lines before generating"));
				}
				const s = pv.summary;
				const qp = pv.quotation || {};
				const q_label = { "Update Draft": __("Update draft {0}", [qp.previous]), "Cancel & Amend": __("Cancel & amend {0}", [qp.previous]) }[qp.action] || __("New draft Quotation");
				const d = new frappe.ui.Dialog({
					title: __("Generate Items, BOMs & Draft Quotation"),
					size: "large",
					fields: [{ fieldtype: "HTML", fieldname: "body" }],
					primary_action_label: __("Generate"),
					primary_action: () => {
						d.get_primary_btn().prop("disabled", true);
						this.run_generation(d.idempotency_key).finally(() => d.hide());
					},
				});
				d.idempotency_key = uid();
				d.fields_dict.body.$wrapper.html(`
					<div class="armo-confirm">
						<div class="armo-confirm__stats">
							<div><b>${s.new_items}</b><span>${__("new Items")}</span></div>
							<div><b>${s.reused_items}</b><span>${__("reused Items")}</span></div>
							<div><b>${s.new_boms}</b><span>${__("new BOMs")}</span></div>
							<div><b>1</b><span>${esc(q_label)}</span></div>
						</div>
						${qp.reason ? `<div class="armo-alert">${esc(qp.reason)}</div>` : ""}
						<table class="armo-table armo-table--compact"><thead><tr><th>#</th><th>${__("Product")}</th><th>${__("Action")}</th><th>${__("Why")}</th></tr></thead>
						<tbody>${pv.lines.map((l) => `<tr><td>${l.idx}</td><td>${esc(l.name)}</td><td>${esc(l.action)}</td><td class="armo-muted">${esc(l.reason)}</td></tr>`).join("")}</tbody></table>
						<p class="armo-muted">${__("Items and BOMs are created with ERPNext validations and your permissions. Existing BOMs are never modified. Later changes need a New Revision.")}</p>
					</div>`);
				d.show();
			})
			.catch(() => {});
	}

	run_generation(key) {
		this.busy = true;
		return armo_call("generate_items_boms_quotation", { estimation: this.doc.name, idempotency_key: key },
			{ freeze: true, freeze_message: __("Creating Items, BOMs and Quotation…") })
			.then((r) => {
				this.last_result = r;
				this.busy = false;
				ArmoNotify.hide();  // the result panel replaces any earlier message
				return this.load(this.doc.name).then(() => {
					const el = this.$root.find(".armo-result")[0];
					el && el.scrollIntoView({ behavior: "smooth", block: "start" });
				});
			})
			.catch(() => {
				this.busy = false;
				return this.load(this.doc.name);
			})
			.finally(() => (this.busy = false));
	}

	new_revision() {
		if (this.doc.status !== "Generated") {
			return frappe.msgprint(__("Only a generated estimation can be revised. Drafts can be edited directly."));
		}
		if (this.doc.is_quotation_ordered) {
			const q = this.doc.active_quotation || this.doc.quotation;
			const qLink = q ? `<a href="/app/quotation/${encodeURIComponent(q)}">${esc(q)}</a>` : "";
			const sos = (this.doc.ordered_sales_orders || []).map((s) => `<a href="/app/sales-order/${encodeURIComponent(s)}">${esc(s)}</a>`).join(", ");
			return frappe.msgprint({
				title: __("Quotation Already Ordered"),
				indicator: "orange",
				message: __("Revision is not possible because Quotation {0} is already ordered{1}. Please cancel the Sales Order first.", [
					qLink || "—",
					sos ? ` (${sos})` : "",
				]),
			});
		}
		const q = this.doc.active_quotation || this.doc.quotation;
		frappe.confirm(__("Create revision {0}? This estimation will be marked Revised. When you generate the revision, Quotation {1} is updated if it is still a draft, or cancelled and amended if it was submitted. BOMs already in use are never changed.", [(this.doc.revision || 1) + 1, q || "—"]), () => {
			armo_call("create_new_estimation_revision", { name: this.doc.name }, { freeze: true }).then((doc) => {
				ArmoNotify.show(__("Revision {0} created", [doc.name]), "success");
				frappe.set_route("smart-estimation", doc.name);
			});
		});
	}

	// ------------------------------------------------------------------ revisions compare
	compare() {
		const chain = this.doc.revision_chain || [];
		if (chain.length < 2) return frappe.msgprint(__("This estimation has no other revisions to compare."));
		const idx = chain.findIndex((r) => r.name === this.doc.name);
		const opts = chain.map((r) => ({ label: `${__("Rev {0}", [r.revision])} · ${r.name} · ${__(r.status)}`, value: r.name }));
		const d = new frappe.ui.Dialog({
			title: __("Compare Revisions"),
			size: "extra-large",
			fields: [
				{ fieldtype: "Select", fieldname: "old", label: __("From"), options: opts, default: chain[Math.max(0, (idx > 0 ? idx : chain.length - 1) - 1)].name },
				{ fieldtype: "Column Break" },
				{ fieldtype: "Select", fieldname: "new", label: __("To"), options: opts, default: chain[idx > 0 ? idx : chain.length - 1].name },
				{ fieldtype: "Section Break" },
				{ fieldtype: "HTML", fieldname: "out" },
			],
		});
		const run = () => {
			const a = d.get_value("old"), b = d.get_value("new");
			if (!a || !b || a === b) return d.fields_dict.out.$wrapper.html(`<div class="armo-muted">${__("Pick two different revisions.")}</div>`);
			armo_call(ARMO_INS + "compare_revisions", { old: a, new: b }).then((r) => d.fields_dict.out.$wrapper.html(this.compare_html(r)));
		};
		d.fields_dict.old.$input.on("change", run);
		d.fields_dict.new.$input.on("change", run);
		d.show();
		// set the defaults explicitly once rendered, then compare
		const def_new = chain[idx > 0 ? idx : chain.length - 1].name;
		const def_old = chain[Math.max(0, chain.findIndex((r) => r.name === def_new) - 1)].name;
		Promise.all([d.set_value("old", def_old), d.set_value("new", def_new)]).then(run);
	}

	compare_html(r) {
		const m = (v) => this.money(v);
		const delta = (a, b) => {
			const x = num(b) - num(a);
			return x ? `<span class="${x > 0 ? "armo-up" : "armo-down"}">${x > 0 ? "▲" : "▼"} ${format_number(Math.abs(x), null, 2)}</span>` : "";
		};
		const lines = r.lines.map((l) => {
			const state = { added: __("Added"), removed: __("Removed"), changed: __("Changed"), same: __("No change") }[l.state];
			const body = [];
			if (l.fields.length) {
				body.push(`<table class="armo-table armo-table--compact"><tbody>${l.fields.map((f) => `<tr><td>${esc(f.label)}</td><td class="armo-num">${esc(f.old ?? "—")}</td><td>→</td><td class="armo-num"><b>${esc(f.new ?? "—")}</b></td><td>${typeof f.new === "number" ? delta(f.old, f.new) : ""}</td></tr>`).join("")}</tbody></table>`);
			}
			if (l.materials.length) {
				body.push(`<h6>${__("Materials")}</h6><ul>${l.materials.map((x) => `<li><b>${esc(x.item_code)}</b>: ${x.old_qty == null ? __("added") : x.new_qty == null ? __("removed") : `${esc(x.old_qty)} → ${esc(x.new_qty)} ${esc(x.uom || "")}`}${x.old_rate != null && x.new_rate != null && x.old_rate !== x.new_rate ? ` · ${__("rate")} ${m(x.old_rate)} → ${m(x.new_rate)}` : ""}</li>`).join("")}</ul>`);
			}
			if (l.operations.length) {
				body.push(`<h6>${__("Operations")}</h6><ul>${l.operations.map((x) => `<li><b>${esc(x.operation)}</b>: ${x.old_minutes == null ? __("added") : x.new_minutes == null ? __("removed") : `${esc(x.old_minutes)} → ${esc(x.new_minutes)} ${__("min/batch")}`}</li>`).join("")}</ul>`);
			}
			if ((l.services || []).length) {
				body.push(`<h6>${__("External services")}</h6><ul>${l.services.map((x) => `<li><b>${esc(x.item_code)}</b>: ${x.old_qty == null ? __("added") : x.new_qty == null ? __("removed") : `${esc(x.old_qty)} → ${esc(x.new_qty)}`}${x.old_rate != null && x.new_rate != null && x.old_rate !== x.new_rate ? ` · ${__("rate")} ${m(x.old_rate)} → ${m(x.new_rate)}` : ""}${x.old_supplier !== x.new_supplier && x.old_supplier && x.new_supplier ? ` · ${esc(x.old_supplier)} → ${esc(x.new_supplier)}` : ""}</li>`).join("")}</ul>`);
			}
			return `<div class="armo-cmp armo-cmp--${l.state}"><div class="armo-cmp__head"><b>${esc(l.title || "")}</b> <span class="armo-chip armo-chip--${l.state === "same" ? "muted" : l.state === "removed" ? "error" : "warn"}">${state}</span></div>${body.join("")}</div>`;
		}).join("");
		return `<div class="armo-cmp__totals">
			<div><span>${__("Rev {0}", [r.old.revision])}</span><b>${m(r.old.total)}</b><em>${pct(r.old.gp_percent)}</em></div>
			<div aria-hidden="true">→</div>
			<div><span>${__("Rev {0}", [r.new.revision])}</span><b>${m(r.new.total)}</b><em>${pct(r.new.gp_percent)}</em></div>
			<div>${delta(r.old.total, r.new.total)}</div></div>${lines}`;
	}

	// ------------------------------------------------------------------ linked documents drawer
	show_links() {
		if (!this.doc.name) return frappe.msgprint(__("Save the estimation first"));
		armo_call("get_estimation_linked_documents", { name: this.doc.name }).then((r) => {
			const link = (dt, n) => (n ? `<a href="/app/${frappe.router.slug(dt)}/${encodeURIComponent(n)}" target="_blank" rel="noopener">${esc(n)}</a>` : "—");
			const q = r.quotation;
			$(".armo-drawer").remove();
			const $d = $(`<aside class="armo-drawer" role="dialog" aria-label="${__("Linked Documents")}" tabindex="-1">
				<header><h5>${__("Linked Documents")}</h5><button class="armo-drawer__x" aria-label="${__("Close")}">✕</button></header>
				<section><h6>${__("Quotation")}</h6>${q ? `<div class="armo-drawer__row">${link("Quotation", q.name)} ${status_chip(q.status)} <span>${this.money(q.grand_total)}</span></div>` : `<div class="armo-muted">${__("Not generated yet")}</div>`}</section>
				<section><h6>${__("Items & BOMs")}</h6>${r.lines.map((l) => `<div class="armo-drawer__row"><b>#${l.idx}</b> ${link("Item", l.item_code)} ${l.bom_no ? `· ${link("BOM", l.bom_no)} ${l.bom_docstatus ? "" : `<span class="armo-chip armo-chip--warn">${__("Draft")}</span>`}` : ""}<div class="armo-muted">${esc(l.action || __("Not generated"))}</div></div>`).join("")}</section>
				<section><h6>${__("Sales Orders")}</h6>${r.sales_orders.length ? r.sales_orders.map((s) => `<div class="armo-drawer__row">${link("Sales Order", s)}</div>`).join("") : `<div class="armo-muted">${__("None yet")}</div>`}</section>
				<section><h6>${__("Work Orders")}</h6>${r.work_orders.length ? r.work_orders.map((w) => `<div class="armo-drawer__row">${link("Work Order", w.name)} · ${esc(w.status)}<div class="armo-muted">${__("BOM")} ${esc(w.bom_no)}</div></div>`).join("") : `<div class="armo-muted">${__("None yet")}</div>`}</section>
				<section><h6>${__("Revisions")}</h6>${(this.doc.revision_chain || []).map((v) => `<div class="armo-drawer__row ${v.name === this.doc.name ? "is-current" : ""}"><a href="/app/smart-estimation/${encodeURIComponent(v.name)}">${__("Rev {0}", [v.revision])} · ${esc(v.name)}</a> ${status_chip(v.status)}${v.quotation ? `<div class="armo-muted">${esc(v.quotation)}</div>` : ""}</div>`).join("") || `<div class="armo-muted">${__("Only this revision")}</div>`}</section>
			</aside>`).appendTo("body");
			const close = () => $d.removeClass("is-open").one("transitionend", () => $d.remove());
			$d.find(".armo-drawer__x").on("click", close);
			$d.on("keydown", (e) => e.key === "Escape" && close());
			$d.find("a").on("click", (e) => !e.currentTarget.target && close());
			requestAnimationFrame(() => $d.addClass("is-open").trigger("focus"));
		});
	}

	// ------------------------------------------------------------------ editor
	open_editor(idx) {
		if (!this.doc.opportunity) return frappe.msgprint(__("Select an Opportunity first"));
		this.settings_ready.then(() => new ArmoProductEditor(this, idx).show());
	}

	commit_product(idx, product, materials, operations, services = []) {
		const line_id = product.line_id;
		if (idx == null) this.doc.products.push(product);
		else this.doc.products[idx] = product;
		this.doc.materials = this.doc.materials.filter((r) => r.line_id !== line_id).concat(materials);
		this.doc.operations = this.doc.operations.filter((r) => r.line_id !== line_id).concat(operations);
		this.doc.services = (this.doc.services || []).filter((r) => r.line_id !== line_id).concat(services);
		this.mark_dirty();
		return this.recalc();
	}
}

// ====================================================================== product editor
class ArmoProductEditor {
	constructor(page, idx) {
		this.page = page;
		this.idx = idx;
		this.settings = page.settings || {};
		this.readonly = page.locked;
		const d = page.doc;
		if (idx == null) {
			this.p = {
				line_id: uid(), pricing_mode: this.settings.default_pricing_mode || "Target Margin",
				target_margin: this.settings.default_target_margin ?? 25, markup: this.settings.default_markup,
				stock_uom: this.settings.default_stock_uom || "Nos", sales_uom: this.settings.default_stock_uom || "Nos",
				uom_conversion_factor: 1, bom_qty: 1, quote_qty: 1,
				item_group: (this.settings.allowed_item_groups || []).length === 1 ? this.settings.allowed_item_groups[0] : null,
			};
			this.materials = [];
			this.operations = [];
			this.services = [];
		} else {
			this.p = clone(d.products[idx]);
			this.materials = clone(d.materials.filter((r) => r.line_id === this.p.line_id));
			this.operations = clone(d.operations.filter((r) => r.line_id === this.p.line_id));
			this.services = clone((d.services || []).filter((r) => r.line_id === this.p.line_id));
		}
		this.files = parse_json(this.p.attachments, []);
		if (this.p.image && !this.files.some((f) => f.url === this.p.image)) this.files.unshift({ url: this.p.image, name: this.p.image.split("/").pop() });
		this.messages = (d.messages || {})[this.p.line_id] || [];
		this.changed = false;
		this.all_items = store.get("material-all-items", false);
		this.collapsed = new Set();
		this.floaters = { mat: [], ops: [], svc: [] };
		this.code_preview = (d.item_code_preview || {})[this.p.line_id];
	}

	show() {
		const title = this.idx == null ? __("New Product") : __("Product #{0}", [this.idx + 1]);
		const d = (this.dialog = new frappe.ui.Dialog({
			title: this.readonly ? title + " · " + __("read-only") : title,
			size: "extra-large",
			fields: [{ fieldtype: "HTML", fieldname: "body" }],
			primary_action_label: this.readonly ? __("Close") : __("Save Product"),
			primary_action: () => (this.readonly ? this.close(true) : this.save(false)),
			secondary_action_label: this.readonly ? null : __("Cancel"),
			secondary_action: () => this.close(),
		}));
		d.$wrapper.addClass("armo-editor-modal");
		if (!this.readonly) {
			d.add_custom_action(__("Save & Add Next"), () => this.save(true), "btn-default armo-save-next");
			d.add_custom_action(__("Save as Template"), () => this.page.save_template(this.definition(), this.p.product_family || this.p.proposed_item_name), "btn-default armo-save-tpl");
		}
		d.$wrapper.on("hide.bs.modal", (e) => {
			if (this.changed && !this.allow_close && !this.readonly) {
				e.preventDefault();
				e.stopImmediatePropagation();
				frappe.confirm(__("Discard changes to this product?"), () => this.close(true));
				return;
			}
			// The dialog is really closing. A previous preview must not update a saved product.
			this._closed = true;
			clearTimeout(this._t);
			this._seq = (this._seq || 0) + 1;
		});
		d.$wrapper.on("hidden.bs.modal", () => this.observer && this.observer.disconnect());
		d.$wrapper.on("keydown", (e) => {
			if ((e.ctrlKey || e.metaKey) && e.key === "Enter" && !this.readonly) {
				e.preventDefault();
				this.save(false);
			}
		});
		this.build(d.fields_dict.body.$wrapper);
		// keep open dropdowns attached to their input while anything in the dialog scrolls or resizes
		const reposition = () => Object.values(this.floaters).flat().forEach((place) => place());
		d.$wrapper[0].addEventListener("scroll", reposition, true);
		window.addEventListener("resize", reposition);
		d.$wrapper.on("hidden.bs.modal", () => window.removeEventListener("resize", reposition));
		d.show();
		this.refresh_outputs();
		this.recalc();
		setTimeout(() => { if (!this._closed) this.observe_sections(); }, 400);
	}

	close(force) {
		if (force) this.allow_close = true;
		this.dialog.hide();
	}

	touch() {
		if (this.readonly || this._closed) return;
		this.changed = true;
		this._seq = (this._seq || 0) + 1; // a response for older input must not replace the current preview
		clearTimeout(this._t);
		this._t = setTimeout(() => this.recalc(), 300);
	}

	definition() {
		return {
			product: Object.assign(this.product_payload(), { attachments: JSON.stringify(this.files) }),
			materials: this.materials.filter((m) => m.item_code),
			operations: this.operations.filter((o) => o.operation),
			services: this.services.filter((v) => v.item_code),
		};
	}

	// --------------------------------------------------------------- item-to-item costing clipboard
	copy_costing() {
		if (this.readonly || this.page.locked || this._closed || this._saving) return;
		// Copy entered row values (and display metadata), never child identities or calculated totals.
		const pick = (rows, key, fields) => clone(rows.filter((r) => r[key]).map((r) => {
			const out = {};
			fields.forEach((f) => { if (r[f] !== undefined) out[f] = r[f]; });
			return out;
		}));
		const materials = pick(this.materials, "item_code", ["item_code", "item_name", "description", "qty", "qty_basis", "uom",
			"stock_uom", "conversion_factor", "_uoms", "rate", "is_manual_rate", "rate_source", "rate_as_of", "waste_percent", "notes"]);
		const operations = pick(this.operations, "operation", ["operation", "workstation", "time_value", "time_uom",
			"time_basis", "hour_rate", "is_manual_rate", "notes"]);
		if (!materials.length && !operations.length) {
			return ArmoNotify.show(__("Add at least one raw material or operation before copying."), "warn");
		}
		this.page.costing_clipboard = { line_id: this.p.line_id, bom_qty: num(this.p.bom_qty) || 1, materials, operations };
		this.refresh_costing_clipboard();
		ArmoNotify.show(__("Copied {0} material(s) and {1} operation(s). Open another product to paste.", [materials.length, operations.length]), "success");
	}

	refresh_costing_clipboard() {
		const c = this.page.costing_clipboard;
		this.$w.find(".armo-paste-costing").prop("disabled", this.readonly || this.page.locked || !c || c.line_id === this.p.line_id);
		this.$w.find(".armo-costing-clipboard-status").text(c ? __("Copied: {0} material(s), {1} operation(s)", [c.materials.length, c.operations.length]) : "");
	}

	paste_costing() {
		const c = this.page.costing_clipboard;
		if (this.readonly || this.page.locked || this._closed || this._saving || !c || c.line_id === this.p.line_id) return;

		const has_manual = [...c.materials, ...c.operations].some((r) => num(r.is_manual_rate));
		const reset_manual = has_manual && !this.settings.can_override_rates;
		const has_batch = c.materials.some((r) => (r.qty_basis || "Per Batch") === "Per Batch")
			|| c.operations.some((r) => (r.time_basis || "Per Batch") === "Per Batch");
		const dest_batch = num(this.p.bom_qty) || 1;
		const warnings = [];
		if (this.materials.some((m) => m.item_code) || this.operations.some((o) => o.operation)) {
			warnings.push(__("Replace this product's existing raw materials and operations with the copied rows?"));
		}
		if (has_batch && c.bom_qty !== dest_batch) {
			warnings.push(__("Source BOM quantity: {0}; destination: {1}. Per-batch material quantities and operation times will be copied unchanged. Review them for the new batch size.", [c.bom_qty, dest_batch]));
		}
		if (reset_manual) {
			warnings.push(__("You do not have permission to apply new manual rates. Copied manual rates will be replaced with automatic rates."));
		}
		const apply = () => {
			if (this.readonly || this.page.locked || this._closed || this._saving || this.page.costing_clipboard !== c) return;
			const copy_rows = (rows, rate_field) => clone(rows).map((r) => {
				r.line_id = this.p.line_id;
				if (reset_manual && num(r.is_manual_rate)) {
					r.is_manual_rate = 0;
					delete r[rate_field];
					delete r.rate_source;
					delete r.rate_as_of;
				}
				return r;
			});
			this.materials = copy_rows(c.materials, "rate");
			this.operations = copy_rows(c.operations, "hour_rate");
			this._seq = (this._seq || 0) + 1; // ignore any in-flight calculation for the removed rows
			// Do not modify the product's scope, qty, pricing settings or external services.
			this.render_materials();
			this.render_operations();
			this.touch();
			ArmoNotify.show(__("Pasted {0} material(s) and {1} operation(s). Review quantities and save the product.", [this.materials.length, this.operations.length]), "success");
		};
		if (warnings.length) frappe.confirm(warnings.join(" "), apply);
		else apply();
	}

	// --------------------------------------------------------------- layout
	section(key, n, title, body, extra = "") {
		return `<section data-sec="${key}" class="armo-esec">
			<button type="button" class="armo-esec__head" data-toggle-sec="${key}" aria-expanded="true">
				<span class="armo-esec__n">${n}</span><span class="armo-esec__title">${title}</span><span class="armo-esec__state" data-state="${key}"></span>
				<span class="armo-esec__chev" aria-hidden="true">▾</span></button>
			${extra}
			<div class="armo-esec__body">${body}</div></section>`;
	}

	build($w) {
		const ro = this.readonly;
		const basic = `
			<div class="armo-req-src"></div>
			<div class="armo-grid armo-grid--3"><div data-f="item_group"></div><div data-f="product_family"></div><div data-f="quote_qty"></div></div>
			<div data-f="description"></div>
			<div class="armo-drawings">
				<div class="armo-drawings__list"></div>
				${ro ? "" : `<label class="armo-drop" tabindex="0">
					<input type="file" multiple accept="image/*,.pdf,.dxf,.dwg,.svg" hidden>
					<span><b>${__("Drop drawings or images here")}</b><br><span class="armo-muted">${__("or click to browse — first image is the thumbnail")}</span></span>
				</label>`}
			</div>
			<div class="armo-identity">
				<div><span>${__("Item Code")}</span><b class="armo-mono armo-id-code"></b></div>
				<div><span>${__("Item Name")}</span><b class="armo-id-name"></b></div>
			</div>
			<div data-f="item_name_override"></div>
			<h6>${__("Technical specification")}</h6>
			<div class="armo-grid armo-grid--4">
				<div data-f="length_mm"></div><div data-f="width_mm"></div><div data-f="height_mm"></div><div data-f="material_spec"></div>
				<div data-f="finish"></div><div data-f="engraving"></div><div data-f="color"></div>
			</div>
			<div class="armo-grid armo-grid--2"><div data-f="other_specs"></div><div data-f="internal_notes"></div></div>
			<h6>${__("Units & BOM batch")}</h6>
			<div class="armo-grid armo-grid--4"><div data-f="sales_uom"></div><div data-f="stock_uom"></div><div data-f="uom_conversion_factor"></div><div data-f="bom_qty"></div></div>`;
		const materials = `
			<div class="armo-grid-tools">
				<span class="armo-muted armo-rate-src-note"></span>
				${ro ? "" : `<label class="armo-toggle"><input type="checkbox" class="armo-all-items" ${this.all_items ? "checked" : ""}> ${__("Search all items")}</label>`}
			</div>
			${ro ? "" : `<div class="armo-recent"></div>`}
			<div class="armo-table-wrap"><table class="armo-table armo-table--grid armo-mat"><thead><tr>
				<th style="min-width:190px">${__("Raw Material")}</th><th class="armo-num">${__("Qty")}</th><th>${__("Basis")}</th>
				<th>${__("UOM")}</th><th class="armo-num">${__("Rate")}</th><th class="armo-num">${__("Waste %")}</th>
				<th class="armo-num">${__("Amount (batch)")}</th><th>${__("Notes")}</th><th><span class="sr-only">${__("Remove")}</span></th></tr></thead><tbody></tbody></table></div>
			${ro ? "" : `<button class="btn btn-xs btn-default armo-add-mat">+ ${__("Add Material")}</button> <span class="armo-muted armo-kbd">${__("Enter on the last field adds a row · Ctrl+Delete removes a row")}</span>`}`;
		const operations = `
			<div class="armo-muted">${__("Time × workstation hourly rate. Per Batch is the default; Per Unit time is multiplied by BOM output qty once.")}</div>
			<div class="armo-table-wrap"><table class="armo-table armo-table--grid armo-ops"><thead><tr>
				<th>${__("Seq")}</th><th style="min-width:160px">${__("Operation")}</th><th style="min-width:160px">${__("Workstation")}</th>
				<th class="armo-num">${__("Time")}</th><th>${__("Unit")}</th><th>${__("Basis")}</th><th class="armo-num">${__("Hourly Rate")}</th>
				<th class="armo-num">${__("Cost (batch)")}</th><th>${__("Notes")}</th><th><span class="sr-only">${__("Remove")}</span></th></tr></thead><tbody></tbody></table></div>
			${ro ? "" : `<button class="btn btn-xs btn-default armo-add-op">+ ${__("Add Operation")}</button>`}`;
		const services = `
			<div class="armo-muted">${__("Work done by another firm — e.g. metal handle fabrication, painting, plating. Rate comes from the supplier's last PO / buying price list, or type the supplier's quote (manual). Cost joins unit cost and the quote price; after the order, draft supplier POs can be raised from the Sales Order.")}</div>
			<div class="armo-table-wrap"><table class="armo-table armo-table--grid armo-svc"><thead><tr>
				<th style="min-width:180px">${__("Service")}</th><th style="min-width:170px">${__("Supplier")}</th><th class="armo-num">${__("Qty")}</th><th>${__("Basis")}</th>
				<th>${__("UOM")}</th><th class="armo-num">${__("Supplier rate")}</th><th class="armo-num">${__("Lead (days)")}</th>
				<th class="armo-num">${__("Amount (batch)")}</th><th>${__("Notes / quote ref")}</th><th><span class="sr-only">${__("Remove")}</span></th></tr></thead><tbody></tbody></table></div>
			${ro ? "" : `<button class="btn btn-xs btn-default armo-add-svc">+ ${__("Add External Service")}</button> <button class="btn btn-xs btn-link armo-new-svc">${__("New service item…")}</button>`}`;
		const pricing = `
			<div class="armo-seg" role="radiogroup" aria-label="${__("Pricing Mode")}">
				${["Target Margin", "Markup", "Selling Rate"].map((m) => `<button type="button" role="radio" data-mode="${m}">${__(m)}</button>`).join("")}
			</div>
			<div class="armo-grid armo-grid--3">
				<div data-f="target_margin"></div><div data-f="markup"></div><div data-f="selling_rate"></div>
				<div data-f="additional_cost"></div><div data-f="additional_cost_note"></div>
			</div>`;
		$w.html(`
		<div class="armo-editor">
			<div class="armo-editor__main">
				${ro ? "" : `<div class="mb-2">
					<button type="button" class="btn btn-sm btn-default armo-copy-costing">${__("Copy Materials & Operations")}</button>
					<button type="button" class="btn btn-sm btn-default armo-paste-costing" disabled>${__("Paste Materials & Operations")}</button>
					<span class="armo-muted ml-2 armo-costing-clipboard-status" role="status"></span>
				</div>`}
				<nav class="armo-editor__nav" aria-label="${__("Sections")}">
					${[["basic", 1, __("Product")], ["materials", 2, __("Raw Materials")], ["operations", 3, __("Operations")], ["services", 4, __("External Services")], ["pricing", 5, __("Pricing")]]
						.map(([k, n, t]) => `<a href="#" data-goto="${k}"><span data-navstate="${k}"></span>${n} ${t}</a>`).join("")}
				</nav>
				${this.section("basic", 1, __("Basic product details"), basic)}
				${this.section("materials", 2, __("Raw materials"), materials)}
				${this.section("operations", 3, __("Operations"), operations)}
				${this.section("services", 4, __("External services (suppliers)"), services)}
				${this.section("pricing", 5, __("Estimation & pricing"), pricing)}
			</div>
			<aside class="armo-editor__cost" aria-live="polite"></aside>
		</div>`);
		this.$w = $w;
		$w.find(".armo-copy-costing").on("click", () => this.copy_costing());
		$w.find(".armo-paste-costing").on("click", () => this.paste_costing());
		this.refresh_costing_clipboard();
		$w.find("[data-goto]").on("click", (e) => {
			e.preventDefault();
			const key = e.currentTarget.dataset.goto;
			this.set_collapsed(key, false);
			const el = $w.find(`[data-sec="${key}"]`)[0];
			el && el.scrollIntoView({ behavior: "smooth", block: "start" });
		});
		$w.find("[data-toggle-sec]").on("click", (e) => {
			const key = e.currentTarget.dataset.toggleSec;
			this.set_collapsed(key, !this.collapsed.has(key));
		});
		this.make_fields();
		this.render_req_source();
		this.render_files();
		this.render_recent();
		this.render_materials();
		this.render_operations();
		this.render_services();
		$w.find(".armo-add-svc").on("click", () => this.add_service());
		$w.find(".armo-new-svc").on("click", () => this.new_service_item());
		$w.find(".armo-add-mat").on("click", () => this.add_material());
		$w.find(".armo-add-op").on("click", () => this.add_operation());
		$w.find(".armo-all-items").on("change", (e) => {
			this.all_items = e.target.checked;
			store.set("material-all-items", this.all_items);
		});
		$w.find(".armo-seg button").on("click", (e) => {
			if (this.readonly) return;
			this.p.pricing_mode = e.currentTarget.dataset.mode;
			this.sync_pricing_mode();
			this.touch();
		});
		this.bind_drop();
		this.sync_pricing_mode();
		const src = this.settings.material_rate_source;
		$w.find(".armo-rate-src-note").text(__("Rates: {0}{1}. Edit the material rate directly (permission required, audited). ↺ restores the automatic rate.", [
			__(src || "—"), this.settings.fallback_rate_source ? " → " + __(this.settings.fallback_rate_source) : ""]));
	}

	set_collapsed(key, collapsed) {
		const $s = this.$w.find(`[data-sec="${key}"]`);
		collapsed ? this.collapsed.add(key) : this.collapsed.delete(key);
		$s.toggleClass("is-collapsed", collapsed);
		$s.find(".armo-esec__head").attr("aria-expanded", collapsed ? "false" : "true");
	}

	observe_sections() {
		if (!window.IntersectionObserver || !this.$w) return;
		const nav = this.$w.find(".armo-editor__nav a");
		this.observer = new IntersectionObserver((entries) => {
			entries.forEach((en) => {
				if (en.isIntersecting) {
					nav.removeClass("is-active");
					nav.filter(`[data-goto="${en.target.dataset.sec}"]`).addClass("is-active");
				}
			});
		}, { rootMargin: "-20% 0px -65% 0px" });
		this.$w.find("[data-sec]").each((_, el) => this.observer.observe(el));
	}

	make_fields() {
		const p = this.p;
		const s = this.settings;
		const defs = {
			item_group: { fieldtype: "Link", options: "Item Group", label: __("Item Group"), reqd: 1,
				get_query: () => ({ query: "armoplast.estimation.api.item_group_query" }) },
			product_family: { fieldtype: "Data", label: __("Product Family / Base Name") },
			description: { fieldtype: "Text Editor", label: __("Customer-visible Scope"), reqd: 1, max_height: "150px" },
			item_name_override: { fieldtype: "Data", label: __("Item Name Override"), read_only: !s.can_override_name,
				description: s.can_override_name ? __("Audited. Item Code stays system-controlled.") : __("Requires the name-override role") },
			length_mm: { fieldtype: "Float", label: __("Length (mm)") },
			width_mm: { fieldtype: "Float", label: __("Width (mm)") },
			height_mm: { fieldtype: "Float", label: __("Height (mm)") },
			material_spec: { fieldtype: "Data", label: __("Material") },
			finish: { fieldtype: "Data", label: __("Finish") },
			engraving: { fieldtype: "Data", label: __("Engraving / Printing") },
			color: { fieldtype: "Data", label: __("Color") },
			other_specs: { fieldtype: "Small Text", label: __("Other Specifications") },
			internal_notes: { fieldtype: "Small Text", label: __("Internal Manufacturing Instructions"), description: __("Not shown on the Quotation") },
			quote_qty: { fieldtype: "Float", label: __("Quotation Qty"), reqd: 1 },
			sales_uom: { fieldtype: "Link", options: "UOM", label: __("Selling UOM"), reqd: 1 },
			stock_uom: { fieldtype: "Link", options: "UOM", label: __("Stock UOM"), reqd: 1 },
			uom_conversion_factor: { fieldtype: "Float", label: __("Stock UOM per Selling UOM") },
			bom_qty: { fieldtype: "Float", label: __("BOM Output Qty"), description: __("Units produced per BOM batch") },
			target_margin: { fieldtype: "Percent", label: __("Target Margin %"), precision: 2 },
			markup: { fieldtype: "Percent", label: __("Markup %"), precision: 2 },
			selling_rate: { fieldtype: "Float", label: __("Selling Rate ({0} per selling UOM)", [this.page.doc.currency || ""]), precision: 2 },
			additional_cost: { fieldtype: "Float", label: __("Additional Cost ({0} per batch)", [this.page.doc.currency || ""]), precision: 2 },
			additional_cost_note: { fieldtype: "Data", label: __("Additional Cost Note") },
		};
		this.ctl = {};
		Object.entries(defs).forEach(([fieldname, df]) => {
			const $p = this.$w.find(`[data-f="${fieldname}"]`);
			if (!$p.length) return;
			const c = frappe.ui.form.make_control({
				parent: $p, render_input: true,
				df: Object.assign({ fieldname, change: () => {
					if (this._loading) return;
					const v = c.get_value();
					if ((p[fieldname] ?? "") === (v ?? "")) return;
					p[fieldname] = v;
					if (fieldname === "sales_uom" || fieldname === "stock_uom") this.toggle_cf();
					this.touch();
					this.refresh_identity();
				} }, df, this.readonly ? { read_only: 1 } : {}),
			});
			this.ctl[fieldname] = c;
		});
		this._loading = true;
		Object.entries(this.ctl).forEach(([k, c]) => c.set_value(p[k] ?? ""));
		setTimeout(() => (this._loading = false), 400);
		this.toggle_cf();
	}

	toggle_cf() {
		const same = !this.p.sales_uom || this.p.sales_uom === this.p.stock_uom;
		this.$w.find('[data-f="uom_conversion_factor"]').toggle(!same);
		if (same) this.p.uom_conversion_factor = 1;
	}

	sync_pricing_mode() {
		const mode = this.p.pricing_mode || "Target Margin";
		this.$w.find(".armo-seg button").each((_, b) => {
			const on = b.dataset.mode === mode;
			b.classList.toggle("is-active", on);
			b.setAttribute("aria-checked", on ? "true" : "false");
		});
		const map = { "Target Margin": "target_margin", Markup: "markup", "Selling Rate": "selling_rate" };
		Object.entries(map).forEach(([m, f]) => {
			const c = this.ctl[f];
			if (!c) return;
			const editable = m === mode && !this.readonly;
			c.df.read_only = editable ? 0 : 1;
			c.refresh();
			c.$wrapper.toggleClass("armo-derived", !editable);
		});
	}

	refresh_identity() {
		const code = this.p.item_code || this.code_preview;
		const kept = this.p.prev_item_code && code === this.p.prev_item_code;
		this.$w.find(".armo-id-code").html(this.p.item_code ? esc(code)
			: `${esc(code || "ARM-FG-…")} <span class="armo-chip armo-chip--muted">${kept ? __("kept from previous revision") : __("provisional")}</span>`);
		this.$w.find(".armo-id-name").text(this.p.item_name_override || this.p.proposed_item_name || "—");
	}

	// --------------------------------------------------------------- drawings
	render_files() {
		const $l = this.$w.find(".armo-drawings__list");
		if (!this.files.length) return $l.html(this.readonly ? `<span class="armo-muted">${__("No drawings")}</span>` : "");
		$l.html(this.files.map((f, i) => `<figure class="armo-file ${f.url === this.p.image ? "is-cover" : ""}">
			<button class="armo-file__view" data-i="${i}" aria-label="${__("View {0}", [f.name])}">${is_image(f.url) ? `<img src="${esc(f.url)}" alt="">` : `<span class="armo-file__ext">${esc((f.name.split(".").pop() || "FILE").toUpperCase())}</span>`}</button>
			<figcaption title="${esc(f.name)}">${esc(f.name)}</figcaption>
			${this.readonly ? "" : `<div class="armo-file__acts">${is_image(f.url) && f.url !== this.p.image ? `<button data-cover="${i}">${__("Set cover")}</button>` : f.url === this.p.image ? `<span>${__("Cover")}</span>` : ""}<button data-rm="${i}" aria-label="${__("Remove {0}", [f.name])}">✕</button></div>`}
		</figure>`).join(""));
		$l.find(".armo-file__view").on("click", (e) => {
			const f = this.files[+e.currentTarget.dataset.i];
			is_image(f.url) ? armo_lightbox(f.url, f.name) : window.open(f.url, "_blank");
		});
		$l.find("[data-cover]").on("click", (e) => {
			this.p.image = this.files[+e.currentTarget.dataset.cover].url;
			this.files_changed();
		});
		$l.find("[data-rm]").on("click", (e) => {
			const [f] = this.files.splice(+e.currentTarget.dataset.rm, 1);
			if (f.url === this.p.image) this.p.image = (this.files.find((x) => is_image(x.url)) || {}).url || null;
			this.files_changed();
		});
	}

	files_changed() {
		this.p.attachments = JSON.stringify(this.files);
		if (!this.p.image) this.p.image = (this.files.find((x) => is_image(x.url)) || {}).url || null;
		this.render_files();
		this.touch();
	}

	bind_drop() {
		const $drop = this.$w.find(".armo-drop");
		if (!$drop.length) return;
		const input = $drop.find("input")[0];
		$drop.on("keydown", (e) => (e.key === "Enter" || e.key === " ") && (e.preventDefault(), input.click()));
		$drop.on("dragover", (e) => {
			e.preventDefault();
			$drop.addClass("is-over");
		});
		$drop.on("dragleave drop", () => $drop.removeClass("is-over"));
		$drop.on("drop", (e) => {
			e.preventDefault();
			this.upload_files(e.originalEvent.dataTransfer.files);
		});
		$(input).on("change", () => {
			this.upload_files(input.files);
			input.value = "";
		});
	}

	async upload_files(list) {
		const files = Array.from(list || []);
		if (!files.length) return;
		const $drop = this.$w.find(".armo-drop").addClass("is-busy");
		for (const file of files) {
			try {
				const fd = new FormData();
				fd.append("file", file, file.name);
				fd.append("is_private", 1);
				fd.append("folder", "Home/Attachments");
				if (this.page.doc.name) {
					fd.append("doctype", "Armoplast Estimation");
					fd.append("docname", this.page.doc.name);
				}
				const r = await fetch("/api/method/upload_file", { method: "POST", body: fd, headers: { "X-Frappe-CSRF-Token": frappe.csrf_token, Accept: "application/json" } });
				const j = await r.json();
				if (!r.ok || !j.message) throw new Error((j && j._server_messages) || r.statusText);
				this.files.push({ url: j.message.file_url, name: j.message.file_name || file.name });
			} catch (e) {
				ArmoNotify.show(__("Could not upload {0}", [file.name]), "error");
			}
		}
		$drop.removeClass("is-busy");
		this.files_changed();
		ArmoNotify.show(__("{0} file(s) attached", [files.length]), "success");
	}

	// --------------------------------------------------------------- materials grid
	render_recent() {
		const $r = this.$w.find(".armo-recent");
		if (!$r.length) return;
		const recent = store.get("recent-materials", []).slice(0, 8);
		if (!recent.length) return $r.empty();
		$r.html(`<span class="armo-muted">${__("Recent")}:</span> ${recent.map((r) => `<button class="armo-pill" data-code="${esc(r.code)}" title="${esc(r.name || "")}">+ ${esc(r.code)}</button>`).join("")}`);
		$r.find(".armo-pill").on("click", (e) => {
			const m = { line_id: this.p.line_id, item_code: e.currentTarget.dataset.code, qty: 1, qty_basis: "Per Batch", waste_percent: 0 };
			this.materials.push(m);
			this.fetch_material(m, null);
		});
	}

	remember_material(code, name) {
		const recent = store.get("recent-materials", []).filter((r) => r.code !== code);
		recent.unshift({ code, name });
		store.set("recent-materials", recent.slice(0, 12));
	}

	can_edit_material_rate(m) {
		return !!(this.settings.can_override_rates && !this.readonly && !this.page.locked
			&& !this._closed && !this._saving && m.item_code && this.materials.includes(m));
	}

	material_rate_input_value(m) {
		// A missing automatic rate is shown as empty, while an invalid manual value stays visible for correction.
		return num(m.is_manual_rate) || num(m.rate) > 0 ? (m.rate ?? "") : "";
	}

	edit_material_rate(m, raw) {
		if (!this.can_edit_material_rate(m)) return false;
		const value = raw === "" || raw == null ? null : Number(raw);
		if (value !== null && !Number.isFinite(value)) return false;
		const current = this.material_rate_input_value(m);
		if (value === (current === "" ? null : Number(current))) return false;
		m.rate = value;
		m.is_manual_rate = 1;
		m.rate_source = "Manual";
		m.rate_as_of = null;
		this.touch();
		return true;
	}

	restore_material_rate(m) {
		if (!this.can_edit_material_rate(m) || !num(m.is_manual_rate)) return false;
		m.is_manual_rate = 0;
		m.rate = null;
		m.rate_source = null;
		m.rate_as_of = null;
		this.touch();
		return true;
	}

	refresh_material_rate_controls(tr, m) {
		const $row = $(tr);
		const manual = !!num(m.is_manual_rate);
		const missing = m.item_code && (!(num(m.rate) > 0) || (!manual && m.rate_source === "Missing"));
		const $input = $row.find('input[data-k="rate"]');
		// Do not overwrite an in-progress manual edit or re-render the input (which would steal focus).
		if (!manual && $input.length) {
			const value = String(this.material_rate_input_value(m));
			if (String($input.val() ?? "") !== value) $input.val(value);
		}
		$input.prop("disabled", !this.can_edit_material_rate(m));
		const b = RATE_BADGE(manual ? "Manual" : m.rate_source);
		$row.find('[data-o="badge"]').attr("class", `armo-badge ${b.cls ? `armo-badge--${b.cls}` : ""}`).attr("title", `${b.title}${m.rate_as_of ? " · " + __("as of {0}", [frappe.datetime.str_to_user(m.rate_as_of)]) : ""}`).text(m.item_code ? b.code : "");
		$row.find('[data-act="rate-auto"]').toggle(manual && this.can_edit_material_rate(m));
		$row.toggleClass("armo-row--error", !!missing);
		return missing;
	}

	material_uom_options(m) {
		const uoms = m._uoms && m._uoms.length ? m._uoms : [m.uom || m.stock_uom].filter(Boolean);
		return uoms.map((u) => `<option ${m.uom === u ? "selected" : ""}>${esc(u)}</option>`).join("");
	}

	mat_row_html(m, i) {
		const ro = this.readonly;
		const can_manual = this.settings.can_override_rates && !ro && !this.page.locked;
		const manual = !!num(m.is_manual_rate);
		const badge = RATE_BADGE(manual ? "Manual" : m.rate_source);
		return `<tr data-i="${i}">
			<td><div class="armo-cell-ctl" data-c="item_code"></div><div class="armo-muted armo-cell-sub" title="${esc(m.description || "")}">${esc(m.item_name || "")}</div></td>
			<td><input class="form-control input-xs armo-num" type="number" step="any" min="0" data-k="qty" value="${esc(m.qty ?? "")}" aria-label="${__("Qty")}" ${ro ? "disabled" : ""}></td>
			<td><select class="form-control input-xs" data-k="qty_basis" aria-label="${__("Basis")}" ${ro ? "disabled" : ""}>${["Per Batch", "Per Unit"].map((b) => `<option ${m.qty_basis === b ? "selected" : ""} value="${b}">${__(b)}</option>`).join("")}</select></td>
			<td><select class="form-control input-xs" data-k="uom" aria-label="${__("UOM")}" ${ro ? "disabled" : ""}>${this.material_uom_options(m)}</select></td>
			<td class="armo-num armo-ratecell">
				${can_manual || manual ? `<input class="form-control input-xs armo-num" type="number" step="any" min="0" data-k="rate" value="${esc(this.material_rate_input_value(m))}" placeholder="${__("Rate")}" aria-label="${__("Material rate")}" ${this.can_edit_material_rate(m) ? "" : "disabled"}>` : `<span class="armo-out" data-o="rate"></span>`}
				<span class="armo-badge ${badge.cls ? `armo-badge--${badge.cls}` : ""}" data-o="badge" title="${esc(badge.title)}${m.rate_as_of ? " · " + esc(__("as of {0}", [frappe.datetime.str_to_user(m.rate_as_of)])) : ""}">${esc(badge.code)}</span>
				${can_manual ? `<button type="button" class="armo-icon-btn armo-manual-btn" data-act="rate-auto" title="${__("Restore automatic rate")}" aria-label="${__("Restore automatic rate")}" ${manual && m.item_code ? "" : 'style="display:none"'}>↺</button>` : ""}
			</td>
			<td><input class="form-control input-xs armo-num armo-narrow" type="number" step="any" min="0" max="99" data-k="waste_percent" value="${esc(m.waste_percent ?? "")}" aria-label="${__("Waste %")}" ${ro || !this.settings.enable_wastage ? "disabled" : ""}></td>
			<td class="armo-num"><span class="armo-out" data-o="amount"></span></td>
			<td><input class="form-control input-xs" data-k="notes" value="${esc(m.notes || "")}" aria-label="${__("Notes")}" ${ro ? "disabled" : ""}></td>
			<td>${ro ? "" : `<button class="armo-icon-btn" data-act="rm" aria-label="${__("Remove material")}">✕</button>`}</td>
		</tr>`;
	}

	render_materials(focus_last) {
		this.floaters.mat = [];
		const $tb = this.$w.find(".armo-mat tbody");
		$tb.html(this.materials.length ? this.materials.map((m, i) => this.mat_row_html(m, i)).join("")
			: `<tr><td colspan="9" class="armo-muted">${__("No materials yet")}</td></tr>`);
		$tb.find("tr[data-i]").each((_, tr) => {
			const i = +tr.dataset.i;
			const m = this.materials[i];
			const c = frappe.ui.form.make_control({
				parent: $(tr).find('[data-c="item_code"]'), render_input: true,
				df: { fieldtype: "Link", options: "Item", fieldname: "item_code", placeholder: __("Search material"), read_only: this.readonly ? 1 : 0,
					get_query: () => ({ query: this.all_items ? "armoplast.estimation.insights.material_item_query_all" : "armoplast.estimation.insights.material_item_query" }),
					change: () => {
						const v = c.get_value();
						if (!v || v === m.item_code) return;
						m.item_code = v;
						// An override belongs to the selected material, not a different item.
						Object.assign(m, { is_manual_rate: 0, rate: null, rate_source: null, rate_as_of: null, uom: null, _uoms: [] });
						this.refresh_material_rate_controls(tr, m);
						this.touch();
						this.fetch_material(m, null);
					} },
			});
			c.set_value(m.item_code || "");
			armo_float_dropdown(c, this.floaters.mat);
			$(tr).on("change input", "[data-k]", (e) => {
				const k = e.currentTarget.dataset.k;
				let v = e.currentTarget.value;
				if (k === "rate") {
					if (this.edit_material_rate(m, v)) this.refresh_material_rate_controls(tr, m);
					return;
				}
				if (["qty", "waste_percent"].includes(k)) v = v === "" ? null : num(v);
				if (m[k] === v) return;
				m[k] = v;
				if (k === "uom" && e.type === "change") return this.fetch_material(m, v);
				this.touch();
			});
			$(tr).on("click", "[data-act]", (e) => {
				const act = e.currentTarget.dataset.act;
				if (act === "rm") this.remove_row("materials", i);
				if (act === "rate-auto" && this.restore_material_rate(m)) this.refresh_material_rate_controls(tr, m);
			});
			this.bind_grid_keys(tr, "materials", i);
		});
		this.refresh_outputs();
		if (focus_last) setTimeout(() => $tb.find("tr[data-i]:last input").first().trigger("focus"), 60);
	}

	bind_grid_keys(tr, table, i) {
		$(tr).on("keydown", "input, select", (e) => {
			if ((e.ctrlKey || e.metaKey) && (e.key === "Delete" || e.key === "Backspace") && !this.readonly) {
				e.preventDefault();
				return this.remove_row(table, i);
			}
			if (e.key !== "Enter" || this.readonly || $(e.target).closest(".awesomplete").length) return;
			const inputs = $(tr).find("input:not([type=checkbox]):not(:disabled), select:not(:disabled)");
			const last = inputs.last()[0] === e.target;
			const rows = this[table];
			if (last && i === rows.length - 1) {
				e.preventDefault();
				({ materials: () => this.add_material(), operations: () => this.add_operation(), services: () => this.add_service() })[table]();
			} else if (last) {
				e.preventDefault();
				$(tr).next("tr").find("input").first().trigger("focus");
			}
		});
	}

	remove_row(table, i) {
		const [row] = this[table].splice(i, 1);
		this.render_table(table);
		this.touch();
		ArmoNotify.show(__("Row removed"), "info", { label: __("Undo"), fn: () => {
			this[table].splice(i, 0, row);
			this.render_table(table);
			this.touch();
		} });
	}

	render_table(table) {
		({ materials: () => this.render_materials(), operations: () => this.render_operations(), services: () => this.render_services() })[table]();
	}

	add_material() {
		this.materials.push({ line_id: this.p.line_id, qty: 1, qty_basis: "Per Batch", waste_percent: 0 });
		this.render_materials(true);
	}

	fetch_material(m, uom) {
		const seq = (m._defaults_seq = (m._defaults_seq || 0) + 1);
		const item_code = m.item_code;
		armo_call("get_material_defaults", { item_code, company: this.page.doc.company, uom }).then((r) => {
			if (this._closed || !this.materials.includes(m) || seq !== m._defaults_seq || item_code !== m.item_code) return;
			Object.assign(m, { item_name: r.item_name, stock_uom: r.stock_uom, uom: r.uom, conversion_factor: r.conversion_factor, _uoms: r.uoms });
			if (!m.description || !uom) m.description = r.description;
			if (!m.is_manual_rate) Object.assign(m, { rate: r.rate, rate_source: r.rate_source, rate_as_of: r.rate_as_of, _stale: r.stale });
			if (r.uom_error) ArmoNotify.show(r.uom_error, "error");
			this.remember_material(m.item_code, r.item_name);
			this.render_recent();
			// A late price lookup should not rebuild the grid while a user is editing a rate.
			const $row = this.$w.find(`.armo-mat tbody tr[data-i="${this.materials.indexOf(m)}"]`);
			if ($row.length) {
				$row.find('[data-k="uom"]').html(this.material_uom_options(m));
				this.refresh_outputs();
			} else {
				this.render_materials();
			}
			this.touch();
		});
	}

	// --------------------------------------------------------------- source requirement (from sales)
	render_req_source() {
		const $b = this.$w && this.$w.find(".armo-req-src");
		if (!$b || !$b.length) return;
		const id = this.p.opportunity_requirement;
		const req = id && ((this.page.ctx && this.page.ctx.requirements) || []).find((r) => r.requirement_id === id);
		if (!id) return $b.html("");
		const changed = req && this.p.requirement_hash && req.hash !== this.p.requirement_hash;
		$b.html(`<div class="armo-alert ${changed ? "" : "armo-alert--info"}">
			${req ? __("From sales requirement: <b>{0}</b>", [esc(req.title)]) : __("The sales requirement for this line was removed from the Opportunity")}
			${req && req.sales_notes ? `<div class="armo-muted">${__("Sales notes")}: ${esc(req.sales_notes)}</div>` : ""}
			${changed ? ` — <b>${__("changed by sales since import")}</b> ${this.readonly ? "" : `<button class="btn btn-xs btn-default armo-req-resync">${__("Review & re-sync")}</button>`}` : ""}
		</div>`);
		$b.find(".armo-req-resync").on("click", () => this.resync_requirement());
	}

	resync_requirement() {
		frappe.xcall("armoplast.estimation.requirements.get_requirement_lines", { opportunity: this.page.doc.opportunity,
			requirement_ids: JSON.stringify([this.p.opportunity_requirement]) }).then((rows) => {
			if (!rows.length) return;
			const fresh = rows[0].line;
			const norm = (v) => (v == null ? "" : String(v));
			const diff = Object.keys(ARMO_REQ_FIELDS).filter((k) => norm(fresh[k]) !== norm(this.p[k]) && !(k === "description" && html2text(fresh[k]) === html2text(this.p[k])));
			const rowhtml = diff.map((k) => `<tr><td>${__(ARMO_REQ_FIELDS[k])}</td><td>${esc(k === "description" ? html2text(this.p[k]) : norm(this.p[k]) || "—")}</td><td>→</td><td><b>${esc(k === "description" ? html2text(fresh[k]) : norm(fresh[k]) || "—")}</b></td></tr>`).join("");
			const apply = () => {
				diff.forEach((k) => {
					this.p[k] = fresh[k];
					if (this.ctl[k]) this.ctl[k].set_value(fresh[k]);
				});
				if (diff.includes("attachments")) this.files = parse_json(fresh.attachments, []);
				this.p.requirement_hash = fresh.requirement_hash;
				const req = ((this.page.ctx && this.page.ctx.requirements) || []).find((r) => r.requirement_id === this.p.opportunity_requirement);
				if (req) req.hash = fresh.requirement_hash;
				this.render_files();
				this.render_req_source();
				this.touch();
				ArmoNotify.show(__("Line updated from the sales requirement"), "success");
			};
			if (!diff.length) return apply();
			frappe.confirm(`<p>${__("Apply these changes from the Opportunity?")}</p><table class="armo-table armo-table--compact"><tbody>${rowhtml}</tbody></table>`, apply);
		});
	}

	// --------------------------------------------------------------- external services grid
	svc_row_html(v, i) {
		const ro = this.readonly;
		const can_manual = this.settings.can_override_rates && !ro;
		const uoms = v._uoms && v._uoms.length ? v._uoms : [v.uom || v.stock_uom || "Nos"];
		const badge = RATE_BADGE(v.is_manual_rate ? "Manual" : v.rate_source);
		return `<tr data-i="${i}">
			<td><div class="armo-cell-ctl" data-c="item_code"></div><div class="armo-muted armo-cell-sub">${esc(v.item_name || "")}</div></td>
			<td><div class="armo-cell-ctl" data-c="supplier"></div></td>
			<td><input class="form-control input-xs armo-num" type="number" step="any" min="0" data-k="qty" value="${esc(v.qty ?? "")}" aria-label="${__("Qty")}" ${ro ? "disabled" : ""}></td>
			<td><select class="form-control input-xs" data-k="qty_basis" aria-label="${__("Basis")}" ${ro ? "disabled" : ""}>${["Per Batch", "Per Unit"].map((b) => `<option ${v.qty_basis === b ? "selected" : ""} value="${b}">${__(b)}</option>`).join("")}</select></td>
			<td><select class="form-control input-xs" data-k="uom" aria-label="${__("UOM")}" ${ro ? "disabled" : ""}>${uoms.map((u) => `<option ${v.uom === u ? "selected" : ""}>${esc(u)}</option>`).join("")}</select></td>
			<td class="armo-num armo-ratecell">
				${v.is_manual_rate ? `<input class="form-control input-xs armo-num" type="number" step="any" min="0" data-k="rate" value="${esc(v.rate ?? "")}" aria-label="${__("Supplier rate")}" ${can_manual ? "" : "disabled"}>` : `<span class="armo-out" data-o="rate"></span>`}
				<span class="armo-badge ${badge.cls ? `armo-badge--${badge.cls}` : ""}" data-o="badge" title="${esc(badge.title)}">${esc(badge.code)}</span>
				${can_manual ? `<button class="armo-icon-btn armo-manual-btn ${v.is_manual_rate ? "is-on" : ""}" data-act="manual" title="${v.is_manual_rate ? __("Back to automatic rate") : __("Enter the supplier's quoted rate")}" aria-label="${__("Toggle manual rate")}">✎</button>` : ""}
			</td>
			<td><input class="form-control input-xs armo-num armo-narrow" type="number" step="1" min="0" data-k="lead_time_days" value="${esc(v.lead_time_days ?? "")}" aria-label="${__("Lead time (days)")}" ${ro ? "disabled" : ""}></td>
			<td class="armo-num"><span class="armo-out" data-o="amount"></span></td>
			<td><input class="form-control input-xs" data-k="quote_ref" value="${esc(v.quote_ref || "")}" placeholder="${__("Quote ref / notes")}" aria-label="${__("Notes")}" ${ro ? "disabled" : ""}></td>
			<td>${ro ? "" : `<button class="armo-icon-btn" data-act="rm" aria-label="${__("Remove service")}">✕</button>`}</td>
		</tr>`;
	}

	render_services(focus_last) {
		this.floaters.svc = [];
		const $tb = this.$w.find(".armo-svc tbody");
		$tb.html(this.services.length ? this.services.map((v, i) => this.svc_row_html(v, i)).join("")
			: `<tr><td colspan="10" class="armo-muted">${__("No external services — add one if a supplier makes a part or does a process (e.g. handle, painting).")}</td></tr>`);
		$tb.find("tr[data-i]").each((_, tr) => {
			const i = +tr.dataset.i;
			const v = this.services[i];
			const mk = (key, options, get_query, onchange) => {
				const c = frappe.ui.form.make_control({
					parent: $(tr).find(`[data-c="${key}"]`), render_input: true,
					df: { fieldtype: "Link", options, fieldname: key, read_only: this.readonly ? 1 : 0, get_query, change: () => onchange(c.get_value()) },
				});
				c.set_value(v[key] || "");
				armo_float_dropdown(c, this.floaters.svc);
				return c;
			};
			mk("item_code", "Item", () => ({ filters: { is_stock_item: 0, is_purchase_item: 1, disabled: 0 } }), (val) => {
				if (!val || val === v.item_code) return;
				v.item_code = val;
				this.fetch_service(v, null);
			});
			mk("supplier", "Supplier", () => ({}), (val) => {
				if (val === v.supplier) return;
				v.supplier = val;
				if (v.item_code) this.fetch_service(v, v.uom);
				else this.touch();
			});
			$(tr).on("change input", "[data-k]", (e) => {
				const k = e.currentTarget.dataset.k;
				let val = e.currentTarget.value;
				if (["qty", "rate", "lead_time_days"].includes(k)) val = val === "" ? null : num(val);
				if (v[k] === val) return;
				v[k] = val;
				if (k === "uom" && e.type === "change") return this.fetch_service(v, val);
				this.touch();
			});
			$(tr).on("click", "[data-act]", (e) => {
				const act = e.currentTarget.dataset.act;
				if (act === "rm") this.remove_row("services", i);
				if (act === "manual") {
					v.is_manual_rate = v.is_manual_rate ? 0 : 1;
					if (!v.is_manual_rate) v.rate_source = null;
					this.render_services();
					this.touch();
				}
			});
			this.bind_grid_keys(tr, "services", i);
		});
		this.refresh_outputs();
		if (focus_last) setTimeout(() => $tb.find("tr[data-i]:last input").first().trigger("focus"), 60);
	}

	add_service() {
		this.services.push({ line_id: this.p.line_id, qty: 1, qty_basis: "Per Batch" });
		this.render_services(true);
	}

	fetch_service(v, uom) {
		armo_call("get_service_defaults", { item_code: v.item_code, company: this.page.doc.company, supplier: v.supplier, uom }).then((r) => {
			Object.assign(v, { item_name: r.item_name, stock_uom: r.stock_uom, uom: r.uom, conversion_factor: r.conversion_factor });
			if (!v.supplier && r.supplier) v.supplier = r.supplier;
			if (!v.description) v.description = r.description;
			if (!v.is_manual_rate) Object.assign(v, { rate: r.rate, rate_source: r.rate_source, rate_as_of: r.rate_as_of });
			if (r.is_stock_item) ArmoNotify.show(__("{0} is a stock item – use a non-stock service item", [v.item_code]), "error");
			if (r.uom_error) ArmoNotify.show(r.uom_error, "error");
			this.render_services();
			this.touch();
		});
	}

	new_service_item() {
		frappe.prompt([{ fieldname: "item_name", fieldtype: "Data", label: __("Service name"), reqd: 1, description: __("e.g. Powder coating, Metal handle fabrication") }],
			(vals) => armo_call("create_service_item", { item_name: vals.item_name }).then((code) => {
				this.services.push({ line_id: this.p.line_id, item_code: code, qty: 1, qty_basis: "Per Batch" });
				this.fetch_service(this.services[this.services.length - 1], null);
			}), __("New external service item"), __("Create"));
	}

	// --------------------------------------------------------------- operations grid
	render_operations() {
		this.floaters.ops = [];
		const ro = this.readonly;
		const can_manual = this.settings.can_override_rates && !ro;
		const $tb = this.$w.find(".armo-ops tbody");
		$tb.html(this.operations.length ? this.operations.map((op, i) => `<tr data-i="${i}" ${ro ? "" : 'draggable="true"'}>
			<td class="armo-seqcell">${ro ? "" : `<span class="armo-drag" aria-hidden="true" title="${__("Drag to reorder")}">⋮⋮</span>`}<b>${i + 1}</b></td>
			<td><div class="armo-cell-ctl" data-c="operation"></div></td>
			<td><div class="armo-cell-ctl" data-c="workstation"></div></td>
			<td><input class="form-control input-xs armo-num armo-narrow" type="number" step="any" min="0" data-k="time_value" value="${esc(op.time_value ?? "")}" aria-label="${__("Time")}" ${ro ? "disabled" : ""}></td>
			<td><select class="form-control input-xs" data-k="time_uom" aria-label="${__("Time unit")}" ${ro ? "disabled" : ""}>${["Minutes", "Hours"].map((u) => `<option value="${u}" ${op.time_uom === u ? "selected" : ""}>${__(u)}</option>`).join("")}</select></td>
			<td><select class="form-control input-xs" data-k="time_basis" aria-label="${__("Time basis")}" ${ro ? "disabled" : ""}>${["Per Batch", "Per Unit"].map((u) => `<option value="${u}" ${op.time_basis === u ? "selected" : ""}>${__(u)}</option>`).join("")}</select></td>
			<td class="armo-num armo-ratecell">${op.is_manual_rate ? `<input class="form-control input-xs armo-num" type="number" step="any" min="0" data-k="hour_rate" value="${esc(op.hour_rate ?? "")}" aria-label="${__("Manual hourly rate")}" ${can_manual ? "" : "disabled"}>` : `<span class="armo-out" data-o="hour_rate"></span>`}
				${can_manual ? `<button class="armo-icon-btn armo-manual-btn ${op.is_manual_rate ? "is-on" : ""}" data-act="manual" aria-label="${__("Toggle manual rate")}" title="${__("Manual hourly rate")}">✎</button>` : ""}</td>
			<td class="armo-num"><span class="armo-out" data-o="cost"></span><div class="armo-muted armo-out" data-o="mins"></div></td>
			<td><input class="form-control input-xs" data-k="notes" value="${esc(op.notes || "")}" aria-label="${__("Notes")}" ${ro ? "disabled" : ""}></td>
			<td>${ro ? "" : `<button class="armo-icon-btn" data-act="rm" aria-label="${__("Remove operation")}">✕</button>`}</td>
		</tr>`).join("") : `<tr><td colspan="10" class="armo-muted">${__("No operations yet")}</td></tr>`);
		$tb.find("tr[data-i]").each((_, tr) => {
			const i = +tr.dataset.i;
			const op = this.operations[i];
			const mk = (key, options, onchange) => {
				const c = frappe.ui.form.make_control({
					parent: $(tr).find(`[data-c="${key}"]`), render_input: true,
					df: { fieldtype: "Link", options, fieldname: key, read_only: ro ? 1 : 0, change: () => onchange(c.get_value()) },
				});
				c.set_value(op[key] || "");
				armo_float_dropdown(c, this.floaters.ops);
				return c;
			};
			mk("operation", "Operation", (v) => {
				if (!v || v === op.operation) return;
				op.operation = v;
				op.workstation = null;
				this.fetch_operation(op);
			});
			mk("workstation", "Workstation", (v) => {
				if ((v || null) === (op.workstation || null)) return;
				op.workstation = v;
				if (op.operation) this.fetch_operation(op);
			});
			$(tr).on("change input", "[data-k]", (e) => {
				const k = e.currentTarget.dataset.k;
				let v = e.currentTarget.value;
				if (["time_value", "hour_rate"].includes(k)) v = v === "" ? null : num(v);
				if (op[k] === v) return;
				op[k] = v;
				this.touch();
			});
			$(tr).on("click", "[data-act]", (e) => {
				const act = e.currentTarget.dataset.act;
				if (act === "rm") return this.remove_row("operations", i);
				if (act === "manual") {
					op.is_manual_rate = op.is_manual_rate ? 0 : 1;
					this.render_operations();
					this.touch();
				}
			});
			this.bind_grid_keys(tr, "operations", i);
			if (!ro) this.bind_op_drag(tr, i);
		});
		this.refresh_outputs();
	}

	bind_op_drag(tr, i) {
		$(tr).find(".armo-drag").on("mousedown touchstart", () => (this._op_drag_ok = true));
		tr.addEventListener("dragstart", (e) => {
			if (!this._op_drag_ok) return e.preventDefault();
			this._op_drag = i;
			e.dataTransfer.effectAllowed = "move";
			e.dataTransfer.setData("text/plain", String(i));
		});
		tr.addEventListener("dragend", () => (this._op_drag_ok = false));
		tr.addEventListener("dragover", (e) => this._op_drag != null && (e.preventDefault(), tr.classList.add("is-dropzone")));
		tr.addEventListener("dragleave", () => tr.classList.remove("is-dropzone"));
		tr.addEventListener("drop", (e) => {
			e.preventDefault();
			tr.classList.remove("is-dropzone");
			const from = this._op_drag;
			this._op_drag = null;
			if (from == null || from === i) return;
			const [moved] = this.operations.splice(from, 1);
			this.operations.splice(i, 0, moved);
			this.render_operations();
			this.touch();
		});
	}

	add_operation() {
		this.operations.push({ line_id: this.p.line_id, time_uom: "Minutes", time_basis: "Per Batch" });
		this.render_operations();
		setTimeout(() => this.$w.find(".armo-ops tbody tr[data-i]:last input").first().trigger("focus"), 60);
	}

	fetch_operation(op) {
		armo_call("get_operation_defaults", { operation: op.operation, workstation: op.workstation, company: this.page.doc.company }).then((r) => {
			if (this._closed || !this.operations.includes(op)) return; // a paste may have replaced this row
			op.workstation = r.workstation;
			if (!op.is_manual_rate) op.hour_rate = r.hour_rate;
			this.render_operations();
			this.touch();
		});
	}

	// --------------------------------------------------------------- live server calc
	recalc() {
		if (this._closed) return Promise.resolve();
		const page = this.page;
		const seq = (this._seq = (this._seq || 0) + 1);
		// only filled rows go to the server; results are mapped back onto the same row objects
		const sent_m = this.materials.filter((m) => m.item_code);
		const sent_o = this.operations.filter((o) => o.operation);
		const sent_s = this.services.filter((v) => v.item_code);
		const payload = {
			name: page.doc.name, opportunity: page.doc.opportunity,
			products: [Object.assign(this.product_payload(), { attachments: JSON.stringify(this.files) })], materials: sent_m, operations: sent_o, services: sent_s,
		};
		this.$w.find(".armo-editor__cost").addClass("is-loading");
		return armo_call("calculate_estimate", { payload: JSON.stringify(payload) }).then((doc) => {
			if (seq !== this._seq) return;
			const sp = doc.products[0];
			["proposed_item_name", "material_cost", "wastage_cost", "operation_cost", "service_cost", "overhead_cost", "batch_cost", "unit_cost",
				"unit_cost_sales_uom", "unit_gp", "gp_percent", "markup_percent_actual", "line_cost", "line_amount", "line_gp",
				"has_missing_cost", "line_status", "scope_fingerprint", "uom_conversion_factor", "image", "target_price"].forEach((k) => (this.p[k] = sp[k]));
			// inactive pricing inputs mirror the live result, so switching mode keeps the price stable
			const mirror = { selling_rate: sp.selling_rate, target_margin: sp.gp_percent, markup: sp.markup_percent_actual };
			const active = { "Target Margin": "target_margin", Markup: "markup", "Selling Rate": "selling_rate" }[this.p.pricing_mode];
			this._loading = true;
			Promise.all(Object.entries(mirror).filter(([k]) => k !== active).map(([k, v]) => {
				this.p[k] = v;
				return this.ctl[k].set_value(v);
			})).then(() => (this._loading = false));
			const sm = doc.materials.filter((r) => r.line_id === this.p.line_id);
			sm.forEach((r, i) => {
				const m = sent_m[i];
				if (!m) return;
				["item_name", "stock_uom", "conversion_factor", "batch_qty", "batch_qty_with_waste", "amount", "waste_amount", "rate_source", "rate_as_of"].forEach((k) => (m[k] = r[k]));
				if (!m.is_manual_rate) m.rate = r.rate;
				if (!m.uom) m.uom = r.uom;
			});
			(doc.services || []).filter((r) => r.line_id === this.p.line_id).forEach((r, i) => {
				const v = sent_s[i];
				if (!v) return;
				["item_name", "stock_uom", "conversion_factor", "batch_qty", "amount", "rate_source", "rate_as_of", "supplier"].forEach((k) => (v[k] = r[k]));
				if (!v.is_manual_rate) v.rate = r.rate;
				if (!v.uom) v.uom = r.uom;
			});
			const so = doc.operations.filter((r) => r.line_id === this.p.line_id);
			so.forEach((r, i) => {
				const op = sent_o[i];
				if (!op) return;
				["batch_minutes", "cost"].forEach((k) => (op[k] = r[k]));
				if (!op.is_manual_rate) op.hour_rate = r.hour_rate;
				if (!op.workstation && r.workstation) op.workstation = r.workstation;
			});
			this.messages = (doc.messages || {})[this.p.line_id] || [];
			if (!this.p.item_code) this.code_preview = (doc.item_code_preview || {})[this.p.line_id] || this.code_preview;
			this.refresh_outputs();
			this.load_hints();
		}).catch(() => {}).finally(() => {
			if (seq === this._seq && !this._closed) this.$w.find(".armo-editor__cost").removeClass("is-loading");
		});
	}

	load_hints() {
		const key = [this.p.scope_fingerprint, this.p.product_family, this.p.item_group].join("|");
		if (key === this._hint_key) return this.render_hints();
		this._hint_key = key;
		armo_call(ARMO_INS + "get_price_hints", {
			estimation: this.page.doc.name, party_name: this.page.doc.party_name, item_group: this.p.item_group,
			product_family: this.p.product_family, scope_fingerprint: this.p.scope_fingerprint,
		}).then((h) => {
			this.hints = h || [];
			this.render_hints();
		}).catch(() => {});
	}

	render_hints() {
		const $h = this.$w.find(".armo-hints");
		if (!$h.length) return;
		if (!(this.hints || []).length) return $h.empty();
		$h.html(`<h6>${__("Price history")}</h6>${this.hints.map((h) => `<div class="armo-hint">
			<span class="armo-badge">${h.kind === "same_scope" ? __("Same scope") : __("This customer")}</span>
			<b>${armo_money(h.rate, h.currency)}</b> ${h.kind === "customer" && h.title ? `<span>${esc(h.title)}</span> ` : ""}<span class="armo-muted">${esc(h.date)} · ${esc(h.customer || "")} · <a href="/app/smart-estimation/${encodeURIComponent(h.estimation)}" target="_blank" rel="noopener">${esc(h.estimation)}</a>${h.gp_percent ? ` · ${pct(h.gp_percent)}` : ""}</span></div>`).join("")}`);
	}

	product_payload() {
		const out = {};
		ARMO_PRODUCT_FIELDS.forEach((k) => (out[k] = this.p[k]));
		["item_code", "bom_no", "prev_item_code", "prev_bom_no", "prev_fingerprint"].forEach((k) => (out[k] = this.p[k]));
		return out;
	}

	section_states() {
		const p = this.p;
		const missing = this.materials.some((m) => m.item_code && (!(num(m.rate) > 0) || (!num(m.is_manual_rate) && m.rate_source === "Missing")));
		const basic = !!(p.item_group && html2text(p.description).trim() && num(p.quote_qty) > 0);
		const missing_svc = this.services.some((v) => v.item_code && (v.rate_source === "Missing" || (!v.is_manual_rate && !(v.rate > 0)) || !v.supplier));
		const mats = (this.materials.some((m) => m.item_code) || this.services.some((v) => v.item_code)) && !missing && !missing_svc;
		const ops_need = !!this.settings.require_operations;
		const ops = this.operations.some((o) => o.operation) ? this.operations.filter((o) => o.operation).every((o) => o.hour_rate > 0) : !ops_need;
		const price = num(p.selling_rate) > 0 && !this.messages.some((m) => m.level === "error" && ["selling_rate", "target_margin", "markup"].includes(m.field));
		const svc = this.services.some((v) => v.item_code) ? !missing_svc : false;
		return { basic, materials: mats, operations: ops, services: svc, pricing: price, _optional_svc: !this.services.some((v) => v.item_code), _optional_ops: !ops_need && !this.operations.some((o) => o.operation) };
	}

	refresh_outputs() {
		if (!this.$w) return;
		const cur = this.page.doc.currency;
		const money = (v) => armo_money(v, cur);
		this.$w.find(".armo-mat tbody tr[data-i]").each((_, tr) => {
			const m = this.materials[+tr.dataset.i];
			if (!m) return;
			const missing = this.refresh_material_rate_controls(tr, m);
			$(tr).find('[data-o="rate"]').html(m.item_code ? (missing ? `<span class="armo-chip armo-chip--error">! ${__("Missing")}</span>` : money(m.rate)) : "—");
			$(tr).find('[data-o="amount"]').html(`${money(m.amount)}${m.waste_amount ? `<div class="armo-muted">+${money(m.waste_amount)} ${__("waste")}</div>` : ""}`);
			$(tr).find(".armo-cell-sub").text(m.item_name || "").attr("title", m.description || "");
		});
		this.$w.find(".armo-svc tbody tr[data-i]").each((_, tr) => {
			const v = this.services[+tr.dataset.i];
			if (!v) return;
			const missing = v.item_code && (v.rate_source === "Missing" || (!v.is_manual_rate && !(v.rate > 0)));
			$(tr).find('[data-o="rate"]').html(v.item_code ? (missing ? `<span class="armo-chip armo-chip--error">! ${__("No quote")}</span>` : money(v.rate)) : "—");
			const b = RATE_BADGE(v.is_manual_rate ? "Manual" : v.rate_source);
			$(tr).find('[data-o="badge"]').attr("class", `armo-badge ${b.cls ? `armo-badge--${b.cls}` : ""}`).attr("title", `${b.title}${v.rate_as_of ? " · " + __("as of {0}", [frappe.datetime.str_to_user(v.rate_as_of)]) : ""}`).text(v.item_code ? b.code : "");
			$(tr).find('[data-o="amount"]').html(money(v.amount));
			$(tr).find(".armo-cell-sub").text(v.item_name || "");
			$(tr).toggleClass("armo-row--error", !!(missing || (v.item_code && !v.supplier)));
		});
		this.$w.find(".armo-ops tbody tr[data-i]").each((_, tr) => {
			const op = this.operations[+tr.dataset.i];
			if (!op) return;
			$(tr).find('[data-o="hour_rate"]').html(op.operation ? (op.hour_rate > 0 ? `${money(op.hour_rate)}<span class="armo-muted">/h</span>` : `<span class="armo-chip armo-chip--error">! ${__("No rate")}</span>`) : "—");
			$(tr).find('[data-o="cost"]').html(money(op.cost));
			$(tr).find('[data-o="mins"]').text(op.batch_minutes ? __("{0} min / batch", [op.batch_minutes]) : "");
		});
		this.refresh_identity();
		// section completion
		const st = this.section_states();
		Object.entries(st).forEach(([k, ok]) => {
			if (k.startsWith("_")) return;
			const label = (k === "operations" && st._optional_ops) || (k === "services" && st._optional_svc) ? __("optional") : ok ? "✓" : "";
			this.$w.find(`[data-state="${k}"]`).text(label).toggleClass("is-done", !!ok);
			this.$w.find(`[data-navstate="${k}"]`).text(ok ? "✓ " : "").toggleClass("is-done", !!ok);
		});
		const nmat = this.materials.filter((m) => m.item_code).length;
		const nop = this.operations.filter((o) => o.operation).length;
		this.$w.find('[data-sec="materials"] .armo-esec__title').text(`${__("Raw materials")}${nmat ? ` (${nmat})` : ""}`);
		const nsvc = this.services.filter((v) => v.item_code).length;
		this.$w.find('[data-sec="services"] .armo-esec__title').text(`${__("External services (suppliers)")}${nsvc ? ` (${nsvc})` : ""}`);
		this.$w.find('[data-sec="operations"] .armo-esec__title').text(`${__("Operations")}${nop ? ` (${nop})` : ""}`);
		const p = this.p;
		const s = this.settings;
		const msgs = this.messages || [];
		const share = (v) => (num(p.batch_cost) > 0 ? pct((num(v) / num(p.batch_cost)) * 100) : "");
		this.$w.find(".armo-editor__cost").html(`
			<div class="armo-cost__head">${status_chip(p.line_status || "Incomplete")}<span class="armo-muted">${__("Estimate")}</span></div>
			<dl class="armo-cost">
				<div><dt>${__("Raw materials")} <span class="armo-share">${share(p.material_cost)}</span></dt><dd>${money(p.material_cost)}</dd></div>
				${s.enable_wastage ? `<div><dt>${__("Wastage allowance")} <span class="armo-share">${share(p.wastage_cost)}</span></dt><dd>${money(p.wastage_cost)}</dd></div>` : ""}
				<div><dt>${__("Operations")} <span class="armo-share">${share(p.operation_cost)}</span></dt><dd>${money(p.operation_cost)}</dd></div>
				${num(p.service_cost) ? `<div><dt>${__("External services")} <span class="armo-share">${share(p.service_cost)}</span></dt><dd>${money(p.service_cost)}</dd></div>` : ""}
				${p.additional_cost ? `<div><dt>${__("Additional")} <span class="armo-share">${share(p.additional_cost)}</span></dt><dd>${money(p.additional_cost)}</dd></div>` : ""}
				${s.enable_overhead ? `<div><dt>${__("Overhead {0} of base", [pct(s.overhead_percent)])} <span class="armo-share">${share(p.overhead_cost)}</span></dt><dd>${money(p.overhead_cost)}</dd></div>` : ""}
				<div class="armo-cost__total"><dt>${__("Batch cost")} <span class="armo-muted">(${esc(p.bom_qty || 1)} ${esc(p.stock_uom || "")})</span></dt><dd>${money(p.batch_cost)}</dd></div>
				<div><dt>${__("Unit cost / {0}", [esc(p.stock_uom || "")])}</dt><dd>${money(p.unit_cost)}</dd></div>
				${p.sales_uom && p.sales_uom !== p.stock_uom ? `<div><dt>${__("Unit cost / {0}", [esc(p.sales_uom)])}</dt><dd>${money(p.unit_cost_sales_uom)}</dd></div>` : ""}
				<div class="armo-cost__sep"></div>
				<div class="armo-cost__rate"><dt>${__("Selling rate / {0}", [esc(p.sales_uom || "")])}</dt><dd>${money(p.selling_rate)}</dd></div>
				<div><dt>${__("Est. GP / unit")}</dt><dd>${money(p.unit_gp)}</dd></div>
				<div><dt>${__("Est. margin")}</dt><dd>${pct(p.gp_percent)}</dd></div>
				<div><dt>${__("Markup")}</dt><dd>${pct(p.markup_percent_actual)}</dd></div>
				<div class="armo-cost__sep"></div>
				<div><dt>${__("Quote qty")}</dt><dd>${esc(p.quote_qty || 0)} ${esc(p.sales_uom || "")}</dd></div>
				<div class="armo-cost__total"><dt>${__("Line amount")}</dt><dd>${money(p.line_amount)}</dd></div>
				<div><dt>${__("Est. line cost")}</dt><dd>${money(p.line_cost)}</dd></div>
				<div><dt>${__("Est. line GP")}</dt><dd>${money(p.line_gp)}</dd></div>
			</dl>
			${num(p.target_price) > 0 && num(p.unit_cost_sales_uom) > 0 ? `<div class="armo-cost__target ${num(p.unit_cost_sales_uom) > num(p.target_price) ? "armo-down" : ""}">${__("Customer target {0} → est. margin at target {1}", [money(p.target_price), pct(((num(p.target_price) - num(p.unit_cost_sales_uom)) / num(p.target_price)) * 100)])}</div>` : ""}
			${num(p.target_price) > 0 && !(num(p.unit_cost_sales_uom) > 0) ? `<div class="armo-cost__target armo-muted">${__("Customer target {0} / unit", [money(p.target_price)])}</div>` : ""}
			<div class="armo-cost__mode">${__("Pricing mode")}: <b>${esc(__(p.pricing_mode || ""))}</b></div>
			${msgs.length ? `<ul class="armo-cost__msgs">${msgs.map((m) => `<li class="armo-msg armo-msg--${m.level}">${m.level === "error" ? "!" : "⚠"} ${esc(m.message)}</li>`).join("")}</ul>` : ""}
			<div class="armo-hints"></div>
			<p class="armo-muted armo-cost__note">${__("Estimated, not final production cost.")}</p>`);
		this.render_hints();
	}

	// --------------------------------------------------------------- save
	save(add_next) {
		if (this.readonly || this.page.locked || this._closed || this._saving) return;
		this._saving = true;
		const p = this.p;
		Object.entries(this.ctl).forEach(([k, c]) => {
			if (c.get_value() !== undefined) p[k] = c.get_value();
		});
		p.attachments = JSON.stringify(this.files);
		const materials = this.materials.filter((m) => m.item_code).map((m) => Object.assign({}, m, { line_id: p.line_id }));
		const operations = this.operations.filter((o) => o.operation).map((o) => Object.assign({}, o, { line_id: p.line_id }));
		const services = this.services.filter((v) => v.item_code).map((v) => Object.assign({}, v, { line_id: p.line_id }));
		this.page.commit_product(this.idx, p, materials, operations, services).then(() => {
			const status = (this.page.doc.products.find((x) => x.line_id === p.line_id) || {}).line_status;
			ArmoNotify.show(__("Product saved to the estimation ({0}). Nothing is created in ERPNext until Generate.", [__(status || "")]), status === "Ready" ? "success" : "warn");
		});
		this.close(true);
		if (add_next) setTimeout(() => this.page.open_editor(), 350);
	}
}
