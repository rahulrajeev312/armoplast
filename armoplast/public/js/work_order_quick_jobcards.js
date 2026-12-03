// Quick Time Entry: fill & submit every Job Card of a Work Order from per-workstation totals
frappe.provide("armoplast");

// this file is loaded for both Work Order and Job Card: register the form handlers once
if (!armoplast.__qte_loaded) {
armoplast.__qte_loaded = true;

frappe.ui.form.on("Work Order", {
	refresh(frm) {
		if (frm.doc.docstatus !== 1 || ["Stopped", "Closed", "Cancelled"].includes(frm.doc.status) || !frm.doc.operations?.length) return;
		if (!frappe.model.can_write("Job Card")) return;
		frappe.db.count("Job Card", { filters: { work_order: frm.doc.name, docstatus: 0 } }).then((n) => {
			if (!n) return;
			frm.add_custom_button(__("Quick Time Entry ({0})", [n]), () => armoplast.quick_time_entry(frm.doc.name, () => frm.reload_doc()), __("Job Cards"));
			frm.page.set_inner_btn_group_as_primary(__("Job Cards"));
		});
	},
});

frappe.ui.form.on("Job Card", {
	refresh(frm) {
		if (frm.doc.docstatus !== 0 || frm.is_new() || !frm.doc.work_order) return;
		frm.add_custom_button(__("Quick Time Entry (all cards)"), () => armoplast.quick_time_entry(frm.doc.work_order, () => frm.reload_doc()));
	},
});
}

armoplast.quick_time_entry = function (work_order, on_done) {
	frappe.xcall("armoplast.manufacturing.quick_job_cards.get_quick_entry", { work_order }).then((data) => {
		if (!data.cards.length) return frappe.msgprint(__("All job cards of {0} are already submitted.", [work_order]));
		new ArmoQuickTimeEntry(data, on_done).show();
	});
};

class ArmoQuickTimeEntry {
	constructor(data, on_done) {
		this.data = data;
		this.on_done = on_done;
		this.unit = (localStorage.getItem("armo-qte-unit") || "h");
		// state per workstation
		this.rows = data.workstations.map((w) => ({
			workstation: w.workstation, cards: w.cards, planned: w.planned_minutes, hour_rate: w.hour_rate,
			minutes: Math.round(w.planned_minutes) || 0, employees: [], qty: null, skip: false, overrides: {},
		}));
		armo_qte_style();
	}

	show() {
		const wo = this.data.work_order;
		this.d = new frappe.ui.Dialog({
			title: __("Quick Time Entry — {0}", [wo.name]),
			size: "extra-large",
			fields: [
				{ fieldtype: "HTML", fieldname: "intro" },
				{ fieldtype: "Datetime", fieldname: "finished_at", label: __("Work finished at"), default: frappe.datetime.now_datetime(), reqd: 1,
					description: __("Time logs are laid out back-to-back ending at this time") },
				{ fieldtype: "Column Break" },
				{ fieldtype: "Select", fieldname: "unit", label: __("Enter time in"), options: [{ value: "h", label: __("Hours") }, { value: "m", label: __("Minutes") }], default: this.unit,
					change: () => { this.unit = this.d.get_value("unit"); localStorage.setItem("armo-qte-unit", this.unit); this.render(); } },
				{ fieldtype: "Column Break" },
				{ fieldtype: "Check", fieldname: "submit", label: __("Submit job cards"), default: this.data.can_submit ? 1 : 0, read_only: this.data.can_submit ? 0 : 1,
					description: __("Unticked: time is saved, cards stay draft") },
				{ fieldtype: "Section Break" },
				{ fieldtype: "HTML", fieldname: "grid" },
			],
			primary_action_label: __("Apply"),
			primary_action: () => this.apply(),
		});
		this.d.fields_dict.intro.$wrapper.html(`<div class="armo-qte-intro">
			<b>${frappe.utils.escape_html(wo.production_item)}</b> ${frappe.utils.escape_html(wo.item_name || "")} · ${__("Qty")} ${wo.qty}
			· ${__("{0} open job cards on {1} workstation(s)", [this.data.cards.length, this.rows.length])}
			<div class="text-muted small">${__("Enter how long each workstation worked on this order. The time is split across its job cards by planned time; open “split” to adjust a card.")}</div></div>`);
		this.d.show();
		this.render();
	}

	fmt(min) {
		return this.unit === "h" ? +(min / 60).toFixed(2) : +(+min).toFixed(1);
	}
	parse(v) {
		const n = parseFloat(v);
		if (isNaN(n) || n < 0) return 0;
		return this.unit === "h" ? n * 60 : n;
	}
	allocate(row) {
		const planned = Object.fromEntries(row.cards.map((c) => [c.name, c.planned_minutes || 0]));
		const fixed = Object.entries(row.overrides).filter(([k, v]) => k in planned && v !== null && v !== "");
		const fsum = fixed.reduce((s, [, v]) => s + +v, 0);
		const free = row.cards.filter((c) => !(c.name in row.overrides) || row.overrides[c.name] === null || row.overrides[c.name] === "");
		const rem = Math.max(row.minutes - fsum, 0);
		const wsum = free.reduce((s, c) => s + (planned[c.name] || 0), 0);
		const out = Object.fromEntries(fixed.map(([k, v]) => [k, +v]));
		free.forEach((c) => (out[c.name] = Math.round(rem * (wsum > 0 ? planned[c.name] / wsum : 1 / free.length) * 10) / 10));
		if (free.length) {
			const last = free[free.length - 1].name;
			out[last] = Math.round((out[last] + rem - free.reduce((s, c) => s + out[c.name], 0)) * 10) / 10;
		}
		return out;
	}

	render() {
		const esc = frappe.utils.escape_html;
		const u = this.unit === "h" ? __("h") : __("min");
		const $g = this.d.fields_dict.grid.$wrapper;
		$g.html(`<div class="armo-qte">${this.rows.map((r, i) => {
			const alloc = this.allocate(r);
			return `<div class="armo-qte-ws ${r.skip ? "is-skip" : ""}" data-i="${i}">
				<div class="armo-qte-ws__head">
					<label class="armo-qte-ws__name"><input type="checkbox" data-k="use" ${r.skip ? "" : "checked"}> <b>${esc(r.workstation || __("No workstation"))}</b></label>
					<div class="armo-qte-ops">${r.cards.map((c) => `<span class="armo-qte-op" title="${esc(c.name)}">${esc(c.operation)}${c.planned_minutes ? ` · ${this.fmt(c.planned_minutes)} ${u}` : ""}${c.has_time ? ` · <i>${__("has time")}</i>` : ""}${c.needs_transfer ? ` · <i class="text-danger">${__("needs material transfer")}</i>` : ""}</span>`).join("")}</div>
				</div>
				<div class="armo-qte-ws__body">
					<div class="armo-qte-f"><label>${__("Total time")} (${u})</label>
						<input type="number" step="any" min="0" class="form-control armo-qte-time" data-k="minutes" value="${this.fmt(r.minutes)}" ${r.skip ? "disabled" : ""}>
						<div class="text-muted small">${__("planned {0} {1}", [this.fmt(r.planned), u])}</div></div>
					<div class="armo-qte-f armo-qte-f--emp"><label>${__("Employees")} <span class="text-muted">(${__("optional")})</span></label><div class="armo-qte-emp"></div></div>
					<div class="armo-qte-f"><label>${__("Completed qty")}</label>
						<input type="number" step="any" min="0" class="form-control" data-k="qty" placeholder="${esc(String(Math.max(...r.cards.map((c) => c.remaining_qty))))}" value="${r.qty ?? ""}" ${r.skip ? "disabled" : ""}>
						<div class="text-muted small">${__("blank = remaining")}</div></div>
				</div>
				<details class="armo-qte-split" ${r._open ? "open" : ""}><summary>${__("Split across {0} job card(s)", [r.cards.length])}</summary>
					<table class="table table-sm"><thead><tr><th>${__("Job Card")}</th><th>${__("Operation")}</th><th class="text-right">${__("Planned")}</th><th class="text-right">${__("Allocated")} (${u})</th></tr></thead><tbody>
					${r.cards.map((c) => `<tr><td><a href="/app/job-card/${encodeURIComponent(c.name)}" target="_blank">${esc(c.name)}</a></td><td>${esc(c.operation)}</td>
						<td class="text-right">${this.fmt(c.planned_minutes || 0)}</td>
						<td class="text-right"><input type="number" step="any" min="0" class="form-control input-xs armo-qte-ovr" data-card="${esc(c.name)}" value="${this.fmt(alloc[c.name] || 0)}" ${r.skip ? "disabled" : ""} ${c.name in r.overrides ? 'data-fixed="1"' : ""}></td></tr>`).join("")}
					</tbody></table>
					${Object.keys(r.overrides).length ? `<button class="btn btn-xs btn-link armo-qte-reset">${__("Reset to automatic split")}</button>` : ""}
				</details>
			</div>`;
		}).join("")}</div>
		<div class="armo-qte-total"></div>`);
		this.update_total();

		$g.find(".armo-qte-ws").each((_, el) => {
			const i = +el.dataset.i;
			const r = this.rows[i];
			const $el = $(el);
			// employee multi-select (standard control, so search/permissions behave as everywhere else)
			const ctl = frappe.ui.form.make_control({
				parent: $el.find(".armo-qte-emp"), render_input: true,
				df: { fieldtype: "MultiSelectList", fieldname: "employees", placeholder: __("Pick employees"), read_only: r.skip ? 1 : 0,
					get_data: (txt) => frappe.db.get_link_options("Employee", txt, { status: "Active" }),
					change: () => { r.employees = ctl.get_value() || []; } },
			});
			ctl.set_value(r.employees);
			$el.find('[data-k="use"]').on("change", (e) => { r.skip = !e.target.checked; this.render(); });
			$el.find('[data-k="minutes"]').on("input", (e) => {
				r.minutes = this.parse(e.target.value);
				const alloc = this.allocate(r);
				$el.find(".armo-qte-ovr").each((_, inp) => { if (!inp.dataset.fixed) inp.value = this.fmt(alloc[inp.dataset.card] || 0); });
				this.update_total();
			});
			$el.find('[data-k="qty"]').on("input", (e) => { r.qty = e.target.value === "" ? null : +e.target.value; });
			$el.find(".armo-qte-split").on("toggle", (e) => (r._open = e.target.open));
			$el.find(".armo-qte-ovr").on("change", (e) => {
				r.overrides[e.target.dataset.card] = this.parse(e.target.value);
				// keep the workstation total = sum of cards when every card is fixed
				if (r.cards.every((c) => c.name in r.overrides)) r.minutes = Object.values(r.overrides).reduce((s, v) => s + v, 0);
				r._open = true;
				this.render();
			});
			$el.find(".armo-qte-reset").on("click", () => { r.overrides = {}; this.render(); });
		});
		setTimeout(() => $g.find(".armo-qte-time:not(:disabled)").first().trigger("focus").trigger("select"), 150);
	}

	update_total() {
		const active = this.rows.filter((r) => !r.skip);
		const minutes = active.reduce((s, r) => s + r.minutes, 0);
		const cost = active.reduce((s, r) => s + (r.minutes / 60) * (r.hour_rate || 0), 0);
		const cards = active.reduce((s, r) => s + r.cards.length, 0);
		this.d.fields_dict.grid.$wrapper.find(".armo-qte-total").html(
			`${__("Total")}: <b>${this.fmt(minutes)} ${this.unit === "h" ? __("h") : __("min")}</b> · ${__("{0} job card(s)", [cards])}`
			+ (cost ? ` · ${__("est. workstation cost")} <b>${format_currency(cost)}</b>` : ""));
	}

	apply() {
		const active = this.rows.filter((r) => !r.skip);
		if (!active.length) return frappe.msgprint(__("Tick at least one workstation"));
		const empty = active.filter((r) => !(r.minutes > 0) && !r.cards.every((c) => c.has_time));
		if (empty.length) return frappe.msgprint(__("Enter the total time for: {0}", [empty.map((r) => r.workstation).join(", ")]));
		const payload = {
			finished_at: this.d.get_value("finished_at"),
			submit: this.d.get_value("submit") ? 1 : 0,
			workstations: this.rows.map((r) => ({ workstation: r.workstation, total_minutes: r.minutes, employees: r.employees,
				completed_qty: r.qty, overrides: r.overrides, skip: r.skip ? 1 : 0 })),
		};
		this.d.get_primary_btn().prop("disabled", true);
		frappe.xcall("armoplast.manufacturing.quick_job_cards.apply_quick_entry", { work_order: this.data.work_order.name, payload: JSON.stringify(payload) }, "POST",
			{ freeze: true, freeze_message: __("Filling job cards…") })
			.then((res) => this.show_result(res))
			.finally(() => this.d.get_primary_btn().prop("disabled", false));
	}

	show_result(res) {
		const esc = frappe.utils.escape_html;
		const pill = { Submitted: "green", Saved: "blue", Failed: "red" };
		this.d.hide();
		const r = new frappe.ui.Dialog({
			title: res.failed ? __("Job cards — some need attention") : __("Job cards updated"),
			size: "large",
			fields: [{ fieldtype: "HTML", fieldname: "out" }],
			primary_action_label: __("Done"),
			primary_action: () => r.hide(),
		});
		r.fields_dict.out.$wrapper.html(`
			<p>${__("{0} submitted · {1} saved · {2} failed · {3} min logged", [res.submitted, res.saved, res.failed, Math.round(res.total_minutes)])}</p>
			<table class="table table-sm"><thead><tr><th>${__("Job Card")}</th><th>${__("Operation")}</th><th class="text-right">${__("Min")}</th><th>${__("Result")}</th></tr></thead><tbody>
			${res.results.map((x) => `<tr><td><a href="/app/job-card/${encodeURIComponent(x.job_card)}" target="_blank">${esc(x.job_card)}</a></td><td>${esc(x.operation)}<div class="text-muted small">${esc(x.workstation || "")}</div></td>
				<td class="text-right">${Math.round(x.minutes * 10) / 10}</td>
				<td><span class="indicator-pill ${pill[x.status] || "gray"}">${__(x.status)}</span>${x.message ? `<div class="small text-muted">${esc(x.message)}</div>` : ""}</td></tr>`).join("")}
			</tbody></table>`);
		r.onhide = () => this.on_done && this.on_done();
		r.show();
	}
}

function armo_qte_style() {
	if (document.getElementById("armo-qte-style")) return;
	$("<style id='armo-qte-style'>").text(`
	.armo-qte-intro { margin-bottom: 4px; }
	.armo-qte { display: grid; gap: 12px; }
	.armo-qte-ws { border: 1px solid var(--border-color); border-radius: var(--border-radius-md, 8px); padding: 12px 14px; background: var(--card-bg, var(--fg-color)); }
	.armo-qte-ws.is-skip { opacity: .55; }
	.armo-qte-ws__head { display: flex; flex-wrap: wrap; gap: 8px 14px; align-items: center; margin-bottom: 10px; }
	.armo-qte-ws__name { margin: 0; display: flex; gap: 6px; align-items: center; font-size: var(--text-base, 14px); }
	.armo-qte-ops { display: flex; flex-wrap: wrap; gap: 4px; }
	.armo-qte-op { font-size: 11px; padding: 2px 8px; border-radius: 10px; background: var(--control-bg, var(--gray-100)); }
	.armo-qte-ws__body { display: grid; grid-template-columns: 160px 1fr 150px; gap: 12px; align-items: start; }
	.armo-qte-f label { font-size: 12px; color: var(--text-muted); margin-bottom: 4px; display: block; }
	.armo-qte-time { font-size: 18px; font-weight: 600; height: 40px; }
	.armo-qte-f--emp .frappe-control { margin-bottom: 0; }
	.armo-qte-split { margin-top: 8px; font-size: 12px; }
	.armo-qte-split summary { cursor: pointer; color: var(--text-muted); }
	.armo-qte-split table { margin: 6px 0 0; }
	.armo-qte-split input { max-width: 110px; margin-left: auto; text-align: right; }
	.armo-qte-total { margin-top: 12px; padding: 10px 14px; border-radius: 8px; background: var(--control-bg, var(--gray-100)); font-size: 13px; }
	@media (max-width: 720px) { .armo-qte-ws__body { grid-template-columns: 1fr; } }`).appendTo("head");
}
