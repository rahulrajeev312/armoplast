// Opportunity: Product Requirements (sales describe each custom product; the estimator builds it in Smart Estimation)
const ARMO_REQ_SALES_FIELDS = ["title", "item_group", "qty", "uom", "required_by", "target_price", "description", "length_mm", "width_mm",
	"height_mm", "material_spec", "finish", "engraving", "color", "other_specs", "sales_notes", "image", "attachment"];

frappe.ui.form.on("Opportunity", {
	setup(frm) {
		frm.set_query("item_group", "armo_requirements", () => armo_req_group_query(frm));
	},
	refresh(frm) {
		armo_req_inject_style();
		// the cards below replace the raw grid; the table still holds the data
		frm.set_df_property("armo_requirements", "hidden", 1);
		armo_req_render(frm);
		if (frm.doc.docstatus === 0 && frm.perm[0] && frm.perm[0].write) {
			frm.add_custom_button(__("Add Product Requirement"), () => armo_req_dialog(frm), null).addClass("btn-primary-light armo-req-topbtn");
		}
		frappe.xcall("armoplast.estimation.requirements.requirement_form_info", { opportunity: frm.is_new() ? null : frm.doc.name }).then((info) => {
			frm.__armo = info || {};
			armo_req_summary(frm);
			if (frm.is_new() || !frappe.model.can_read("Armoplast Estimation")) return;
			const open = frm.__armo.open_estimation;
			const generated = frm.__armo.generated_estimation;
			const target = open || generated;
			const label = open ? __("Open Smart Estimation") : generated ? __("Open / Revise Smart Estimation") : __("Smart Estimation");
			frm.add_custom_button(label, () => {
				if (target) return frappe.set_route("smart-estimation", target);
				frappe.route_options = { opportunity: frm.doc.name };
				frappe.set_route("smart-estimation");
			}, __("Create"));
		});
	},
	armo_requirements_remove(frm) {
		armo_req_render(frm);
	},
});

function armo_req_group_query(frm) {
	const groups = (frm.__armo || {}).item_groups || [];
	return groups.length ? { filters: { name: ["in", groups] } } : { filters: { is_group: 0 } };
}

// ---------------------------------------------------------------- dialog (add / edit)
function armo_req_dialog(frm, row) {
	const editing = !!row;
	const quoted = editing && row.estimation_status === "Quoted";
	const groups = (frm.__armo || {}).item_groups || [];
	const d = new frappe.ui.Dialog({
		title: editing ? __("Edit Product Requirement") : __("Add Product Requirement"),
		size: "extra-large",
		fields: [
			{ fieldtype: "HTML", fieldname: "quoted_note", hidden: quoted ? 0 : 1,
				options: `<div class="armo-req-note">${__("Already quoted — your changes will be flagged to the estimator for re-pricing.")}</div>` },
			{ fieldtype: "Section Break", label: __("What does the customer need?") },
			{ fieldtype: "Data", fieldname: "title", label: __("Product / requirement"), reqd: 1,
				description: __("Short name, e.g. “Wooden gift box with metal handle”") },
			{ fieldtype: "Link", fieldname: "item_group", label: __("Item Group"), options: "Item Group",
				get_query: () => armo_req_group_query(frm), default: groups.length === 1 ? groups[0] : undefined },
			{ fieldtype: "Column Break" },
			{ fieldtype: "Float", fieldname: "qty", label: __("Quantity"), reqd: 1, default: 1 },
			{ fieldtype: "Link", fieldname: "uom", label: __("UOM"), options: "UOM", default: "Nos" },
			{ fieldtype: "Column Break" },
			{ fieldtype: "Date", fieldname: "required_by", label: __("Required by") },
			{ fieldtype: "Currency", fieldname: "target_price", label: __("Customer target price / unit"),
				description: __("Optional — the customer's budget, shown to the estimator as a hint") },
			{ fieldtype: "Section Break", label: __("Scope / description") },
			{ fieldtype: "Text Editor", fieldname: "description", label: __("Describe the product as the customer asked for it") },
			{ fieldtype: "Section Break", label: __("Size & specification"), collapsible: 0 },
			{ fieldtype: "Float", fieldname: "length_mm", label: __("Length (mm)") },
			{ fieldtype: "Float", fieldname: "width_mm", label: __("Width (mm)") },
			{ fieldtype: "Float", fieldname: "height_mm", label: __("Height (mm)") },
			{ fieldtype: "Column Break" },
			{ fieldtype: "Data", fieldname: "material_spec", label: __("Material") },
			{ fieldtype: "Data", fieldname: "finish", label: __("Finish") },
			{ fieldtype: "Data", fieldname: "engraving", label: __("Engraving / branding") },
			{ fieldtype: "Column Break" },
			{ fieldtype: "Data", fieldname: "color", label: __("Color") },
			{ fieldtype: "Small Text", fieldname: "other_specs", label: __("Other specs") },
			{ fieldtype: "Section Break", label: __("Drawings & notes") },
			{ fieldtype: "Attach Image", fieldname: "image", label: __("Drawing / photo") },
			{ fieldtype: "Attach", fieldname: "attachment", label: __("Additional file (PDF, sketch…)") },
			{ fieldtype: "Column Break" },
			{ fieldtype: "Small Text", fieldname: "sales_notes", label: __("Notes for the estimator") },
		],
		primary_action_label: editing ? __("Save") : __("Add"),
		primary_action: (values) => armo_req_commit(frm, d, values, row, false),
		secondary_action_label: editing ? null : __("Add & New"),
		secondary_action: editing ? null : () => {
			const values = d.get_values();
			if (values) armo_req_commit(frm, d, values, row, true);
		},
	});
	if (editing) d.set_values(Object.fromEntries(ARMO_REQ_SALES_FIELDS.map((f) => [f, row[f]])));
	d.show();
	setTimeout(() => d.fields_dict.title.$input && d.fields_dict.title.$input.trigger("focus"), 300);
}

function armo_req_commit(frm, d, values, row, again) {
	const target = row || frm.add_child("armo_requirements");
	ARMO_REQ_SALES_FIELDS.forEach((f) => {
		if (f in values || row) target[f] = values[f] === undefined ? null : values[f];
	});
	frm.refresh_field("armo_requirements");
	frm.dirty();
	armo_req_render(frm);
	const done = () => {
		frappe.show_alert({ message: row ? __("Requirement updated") : __("Requirement “{0}” added", [values.title]), indicator: "green" });
		if (again) {
			d.clear();
			const groups = (frm.__armo || {}).item_groups || [];
			d.set_values({ qty: 1, uom: values.uom || "Nos", item_group: values.item_group || (groups.length === 1 ? groups[0] : null),
				required_by: values.required_by });
			setTimeout(() => d.fields_dict.title.$input.trigger("focus"), 100);
		} else {
			d.hide();
		}
	};
	// saved Opportunities are saved straight away, so nothing is lost; a new one saves with the form
	if (frm.is_new()) return done();
	frm.save().then(done);
}

// ---------------------------------------------------------------- cards
function armo_req_render(frm) {
	const field = frm.fields_dict.armo_req_help;
	if (!field) return;
	if (!field.__armo_hooked) {
		// Frappe re-draws an HTML field from its static options on every form refresh; draw the cards instead
		field.__armo_hooked = true;
		field.refresh_input = () => armo_req_render(field.frm || frm);
	}
	const rows = frm.doc.armo_requirements || [];
	const can_edit = frm.doc.docstatus === 0 && frm.perm[0] && frm.perm[0].write;
	const esc = frappe.utils.escape_html;
	const currency = window.erpnext && erpnext.get_currency ? erpnext.get_currency(frm.doc.company) : null;
	const money = (v) => (v ? format_currency(v, currency) : "");
	const status = (r) => {
		const s = r.estimation_status || "Pending";
		const cls = { Pending: "gray", "In Estimation": "orange", Quoted: "green" }[s] || "gray";
		return `<span class="indicator-pill ${cls}">${__(s)}</span>`;
	};
	const specs = (r) => [
		r.length_mm || r.width_mm || r.height_mm ? `${r.length_mm || "–"} × ${r.width_mm || "–"} × ${r.height_mm || "–"} mm` : "",
		r.material_spec, r.finish, r.engraving, r.color,
	].filter(Boolean).map((t) => `<span class="armo-req-tag">${esc(String(t))}</span>`).join("");
	const thumb = (r) => r.image
		? `<img src="${esc(r.image)}" alt="">`
		: `<span>${esc((r.title || "?").trim().charAt(0).toUpperCase())}</span>`;
	const cards = rows.map((r) => `
		<div class="armo-req-card" data-name="${esc(r.name)}">
			<div class="armo-req-thumb">${thumb(r)}</div>
			<div class="armo-req-body">
				<div class="armo-req-top">
					<b class="armo-req-title">${esc(r.title || __("Untitled"))}</b>
					${status(r)}
				</div>
				<div class="armo-req-meta">
					<b>${esc(String(r.qty || 0))} ${esc(r.uom || "")}</b>
					${r.item_group ? ` · ${esc(r.item_group)}` : ""}
					${r.required_by ? ` · ${__("by {0}", [frappe.datetime.str_to_user(r.required_by)])}` : ""}
					${r.target_price ? ` · ${__("target {0}", [money(r.target_price)])}` : ""}
				</div>
				${specs(r) ? `<div class="armo-req-tags">${specs(r)}</div>` : ""}
				${r.description ? `<div class="armo-req-desc">${esc(frappe.utils.html2text(r.description)).slice(0, 220)}</div>` : ""}
				${r.estimation_status === "Quoted" ? `<div class="armo-req-quoted">${__("Quoted")}${r.armo_quoted_rate ? ` ${money(r.armo_quoted_rate)} / ${esc(r.uom || "")}` : ""}${r.armo_item_code ? ` · <a href="/app/item/${encodeURIComponent(r.armo_item_code)}">${esc(r.armo_item_code)}</a>` : ""}</div>` : ""}
				${r.armo_estimation ? `<div class="armo-req-est"><a href="/app/smart-estimation/${encodeURIComponent(r.armo_estimation)}">${esc(r.armo_estimation)}</a></div>` : ""}
			</div>
			${can_edit ? `<div class="armo-req-actions">
				<button class="btn btn-xs btn-default" data-act="edit">${__("Edit")}</button>
				<button class="btn btn-xs btn-default" data-act="copy" title="${__("Duplicate")}">${__("Copy")}</button>
				${r.estimation_status === "Quoted" ? "" : `<button class="btn btn-xs btn-default" data-act="del" title="${__("Remove")}">✕</button>`}
			</div>` : ""}
		</div>`).join("");
	field.$wrapper.html(`
		<div class="armo-req-wrap">
			<div class="armo-req-head">
				<div>
					<div class="armo-req-h">${__("Product requirements")} ${rows.length ? `<span class="text-muted">(${rows.length})</span>` : ""}</div>
					<div class="text-muted small">${__("Describe each custom product the customer needs. No Item code needed — the estimator creates the Item, BOM and Quotation in Smart Estimation.")}</div>
				</div>
				${can_edit ? `<button class="btn btn-primary btn-sm armo-req-add">+ ${__("Add Product Requirement")}</button>` : ""}
			</div>
			${rows.length ? `<div class="armo-req-list">${cards}</div>` : `
				<div class="armo-req-empty">
					<div class="armo-req-empty__icon">▢</div>
					<div><b>${__("No product requirements yet")}</b></div>
					<div class="text-muted small">${__("Add what the customer wants — size, material, finish, drawing — and the estimator will price it.")}</div>
					${can_edit ? `<button class="btn btn-primary btn-sm armo-req-add">+ ${__("Add the first product")}</button>` : ""}
				</div>`}
		</div>`);
	field.$wrapper.find(".armo-req-add").on("click", () => armo_req_dialog(frm));
	field.$wrapper.find(".armo-req-card").on("click", "[data-act]", (e) => {
		const name = $(e.currentTarget).closest(".armo-req-card").data("name");
		const row = (frm.doc.armo_requirements || []).find((r) => r.name === name);
		if (!row) return;
		const act = e.currentTarget.dataset.act;
		if (act === "edit") return armo_req_dialog(frm, row);
		if (act === "copy") {
			const copy = frm.add_child("armo_requirements");
			ARMO_REQ_SALES_FIELDS.forEach((f) => (copy[f] = row[f]));
			copy.title = __("{0} (copy)", [row.title]);
			frm.refresh_field("armo_requirements");
			frm.dirty();
			armo_req_render(frm);
			return armo_req_dialog(frm, copy);
		}
		if (act === "del") {
			frappe.confirm(__("Remove requirement “{0}”?", [frappe.utils.escape_html(row.title || "")]), () => {
				frappe.model.clear_doc(row.doctype, row.name);
				frm.refresh_field("armo_requirements");
				frm.dirty();
				armo_req_render(frm);
				if (!frm.is_new()) frm.save();
			});
		}
	});
	field.$wrapper.find(".armo-req-card").on("dblclick", (e) => {
		if (!can_edit || $(e.target).closest("button,a").length) return;
		const row = (frm.doc.armo_requirements || []).find((r) => r.name === $(e.currentTarget).data("name"));
		row && armo_req_dialog(frm, row);
	});
}

// tab label + headline: how many requirements are pending / in estimation / quoted
function armo_req_summary(frm) {
	const rows = frm.doc.armo_requirements || [];
	const count = (s) => rows.filter((r) => (r.estimation_status || "Pending") === s).length;
	if (!rows.length || frm.is_new()) return;
	const parts = [[__("Pending"), count("Pending")], [__("In Estimation"), count("In Estimation")], [__("Quoted"), count("Quoted")]]
		.filter(([, n]) => n).map(([l, n]) => `${n} ${l}`);
	frm.dashboard.add_comment(__("Product requirements: {0}", [parts.join(" · ")]), count("Pending") ? "yellow" : "blue", true);
}

function armo_req_inject_style() {
	if (document.getElementById("armo-req-style")) return;
	const css = `
	.armo-req-wrap { padding: 4px 0 8px; }
	.armo-req-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 16px; margin-bottom: 14px; flex-wrap: wrap; }
	.armo-req-h { font-size: var(--text-lg, 16px); font-weight: 600; color: var(--heading-color, var(--text-color)); }
	.armo-req-list { display: grid; grid-template-columns: repeat(auto-fill, minmax(340px, 1fr)); gap: 12px; }
	.armo-req-card { display: flex; gap: 12px; padding: 12px; border: 1px solid var(--border-color); border-radius: var(--border-radius-md, 8px);
		background: var(--card-bg, var(--fg-color)); transition: box-shadow .15s, border-color .15s; position: relative; }
	.armo-req-card:hover { border-color: var(--gray-400, #aaa); box-shadow: var(--shadow-sm); }
	.armo-req-thumb { flex: 0 0 56px; height: 56px; border-radius: 6px; background: var(--control-bg, var(--gray-100)); display: flex;
		align-items: center; justify-content: center; overflow: hidden; font-weight: 600; font-size: 20px; color: var(--text-muted); }
	.armo-req-thumb img { width: 100%; height: 100%; object-fit: cover; }
	.armo-req-body { flex: 1; min-width: 0; }
	.armo-req-top { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
	.armo-req-title { font-size: var(--text-base, 14px); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
	.armo-req-meta { font-size: 12px; color: var(--text-muted); margin-top: 2px; }
	.armo-req-tags { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 6px; }
	.armo-req-tag { font-size: 11px; padding: 1px 7px; border-radius: 10px; background: var(--control-bg, var(--gray-100)); color: var(--text-color); }
	.armo-req-desc { font-size: 12px; color: var(--text-muted); margin-top: 6px; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
	.armo-req-quoted, .armo-req-est { font-size: 12px; margin-top: 4px; }
	.armo-req-quoted { color: var(--green-600, #2a7); font-weight: 500; }
	.armo-req-actions { position: absolute; right: 10px; bottom: 10px; display: flex; gap: 4px; opacity: 0; transition: opacity .15s; }
	.armo-req-card:hover .armo-req-actions, .armo-req-card:focus-within .armo-req-actions { opacity: 1; }
	@media (hover: none) { .armo-req-actions { position: static; opacity: 1; margin-top: 8px; } .armo-req-card { flex-wrap: wrap; } }
	.armo-req-empty { text-align: center; padding: 32px 16px; border: 1px dashed var(--border-color); border-radius: var(--border-radius-md, 8px); display: grid; gap: 6px; justify-items: center; }
	.armo-req-empty__icon { font-size: 28px; color: var(--text-muted); }
	.armo-req-note { padding: 8px 12px; border-radius: 6px; background: var(--bg-orange, #fff4e5); color: var(--text-on-orange, #7a4b00); font-size: 12px; margin-bottom: 8px; }
	@media (max-width: 640px) { .armo-req-list { grid-template-columns: 1fr; } }`;
	$("<style id='armo-req-style'>").text(css).appendTo("head");
}
