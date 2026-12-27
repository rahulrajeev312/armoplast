frappe.provide("armoplast");

(function () {
	const escapeHtml = (value) => frappe.utils.escape_html(cstr(value || ""));

	function fmtQty(value) {
		return flt(value, 3);
	}

	armoplast.open_quick_manufacture = function (work_order, on_done) {
		if (!work_order) {
			frappe.msgprint(__("Please select a Work Order."));
			return;
		}

		frappe.call({
			method: "armoplast.manufacturing.quick_manufacture.get_manufacture_entry",
			args: { work_order },
			freeze: true,
			freeze_message: __("Loading Work Order details..."),
			callback(r) {
				if (!r.message) return;
				renderManufactureDialog(r.message, on_done);
			},
		});
	};

	function renderManufactureDialog(data, on_done) {
		const wo = data.work_order || {};
		const initialWorkstations = (data.workstations || []).map((ws) => ({
			...ws,
			per_unit_minutes:
				flt(wo.remaining_qty || wo.qty) > 0
					? flt(ws.planned_minutes / flt(wo.remaining_qty || wo.qty), 2)
					: flt(ws.planned_minutes, 2),
			entered_minutes: flt(ws.planned_minutes, 2),
			skip: 0,
		}));
		const materials = (data.materials || []).map((m) => ({
			...m,
			qty: flt(m.qty, 3),
			base_qty: flt(m.qty, 6),
			edited: false,
		}));
		const baseProducedQty = flt(wo.remaining_qty || wo.qty || 1, 3);
		let lastTimeMode = "Total Batch Time (mins)";
		let selectedEmployees = [];
		let addControls = {};

		const dlg = new frappe.ui.Dialog({
			title: __("Complete Production — {0}", [wo.name]),
			size: "large",
			fields: [
				{
					fieldtype: "HTML",
					fieldname: "wo_summary",
				},
				{
					fieldtype: "Section Break",
				},
				{
					fieldtype: "Float",
					fieldname: "produced_qty",
					label: __("Qty to Manufacture ({0})", [wo.stock_uom || "Nos"]),
					default: baseProducedQty,
					reqd: 1,
					onchange() {
						const newQty = flt(dlg.get_value("produced_qty"));
						if (newQty > 0 && baseProducedQty > 0) {
							const ratio = newQty / baseProducedQty;
							materials.forEach((row) => {
								if (!row.edited && !row.is_extra) {
									row.qty = flt(row.base_qty * ratio, 3);
								}
							});
							renderMaterialsTable();
						}
						renderWorkstationsTable();
					},
				},
				{
					fieldtype: "Column Break",
				},
				{
					fieldtype: "Link",
					fieldname: "fg_warehouse",
					label: __("Finished Goods Warehouse"),
					options: "Warehouse",
					default: wo.fg_warehouse,
					reqd: 1,
					get_query() {
						return { filters: { company: wo.company, is_group: 0 } };
					},
				},
				{
					fieldtype: "Column Break",
				},
				{
					fieldtype: "Datetime",
					fieldname: "finished_at",
					label: __("Completion Date & Time"),
					default: frappe.datetime.now_datetime(),
					reqd: 1,
				},
				{
					fieldtype: "Section Break",
					label: __("Workflow & Time Entry"),
				},
				{
					fieldtype: "Check",
					fieldname: "skip_transfer",
					label: __("Direct Manufacture (Stores → Finished Goods, skip WIP)"),
					default: cint(wo.skip_transfer),
					description: __(
						"Uncheck only if this order must pass through Work In Progress warehouse first."
					),
				},
				{
					fieldtype: "Column Break",
				},
				{
					fieldtype: "Select",
					fieldname: "time_entry_mode",
					label: __("Time Input Mode"),
					options: ["Total Batch Time (mins)", "Per Unit Time (mins × Qty)"],
					default: "Total Batch Time (mins)",
					onchange() {
						const mode = dlg.get_value("time_entry_mode");
						if (!mode || mode === lastTimeMode) return;
						lastTimeMode = mode;
						const isPerUnit = mode === "Per Unit Time (mins × Qty)";
						const pQty = Math.max(flt(dlg.get_value("produced_qty")) || 1, 0.0001);
						initialWorkstations.forEach((ws) => {
							ws.entered_minutes = isPerUnit
								? flt(ws.entered_minutes / pQty, 2)
								: flt(ws.entered_minutes * pQty, 2);
						});
						renderWorkstationsTable();
					},
				},
				{
					fieldtype: "Column Break",
				},
				{
					fieldtype: "HTML",
					fieldname: "operators_box",
				},
				{
					fieldtype: "Section Break",
					label: __("Operations / Job Cards ({0} Open)", [cint(data.open_cards_count)]),
				},
				{
					fieldtype: "HTML",
					fieldname: "workstations_html",
				},
				{
					fieldtype: "Section Break",
					label: __("Raw Materials Consumed (Adjust for Over / Under Use or Add Extra)"),
				},
				{
					fieldtype: "HTML",
					fieldname: "materials_html",
				},
			],
			primary_action_label: __("Submit & Complete Production"),
			primary_action(values) {
				const producedQty = flt(values.produced_qty);
				if (producedQty <= 0) {
					frappe.msgprint(__("Produced Qty must be greater than zero."));
					return;
				}
				const isPerUnit =
					values.time_entry_mode === "Per Unit Time (mins × Qty)";
				const wsPayload = initialWorkstations.map((ws) => {
					const entered = Math.max(flt(ws.entered_minutes), 0);
					const totalMins = isPerUnit ? flt(entered * producedQty, 2) : flt(entered, 2);
					return {
						workstation: ws.workstation,
						total_minutes: totalMins,
						employees: selectedEmployees,
						skip: cint(ws.skip),
					};
				});
				const matPayload = materials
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

				frappe.call({
					method: "armoplast.manufacturing.quick_manufacture.complete_manufacturing",
					type: "POST",
					args: {
						work_order: wo.name,
						payload: JSON.stringify({
							produced_qty: producedQty,
							finished_at: values.finished_at,
							fg_warehouse: values.fg_warehouse,
							skip_transfer: cint(values.skip_transfer),
							workstations: wsPayload,
							materials: matPayload,
						}),
					},
					freeze: true,
					freeze_message: __("Submitting Job Cards & Manufacture Entry..."),
					callback(res) {
						if (!res.message) return;
						const out = res.message;
						dlg.hide();
						const links = [
							`<b>${__("Work Order")}:</b> <a href="/app/work-order/${encodeURIComponent(
								out.work_order
							)}">${escapeHtml(out.work_order)}</a> (${escapeHtml(
								out.work_order_status
							)})`,
							`<b>${__("Manufacture Stock Entry")}:</b> <a href="/app/stock-entry/${encodeURIComponent(
								out.stock_entry
							)}">${escapeHtml(out.stock_entry)}</a>`,
						];
						if (out.transfer_entry) {
							links.push(
								`<b>${__("WIP Transfer")}:</b> <a href="/app/stock-entry/${encodeURIComponent(
									out.transfer_entry
								)}">${escapeHtml(out.transfer_entry)}</a>`
							);
						}
						if (out.job_cards_submitted) {
							links.push(
								`<b>${__("Job Cards Submitted")}:</b> ${cint(
									out.job_cards_submitted
								)}`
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
						if (typeof on_done === "function") {
							on_done(out);
						}
					},
				});
			},
		});

		function renderSummary() {
			const pct =
				flt(wo.qty) > 0 ? Math.min(100, Math.round((flt(wo.produced_qty) / flt(wo.qty)) * 100)) : 0;
			const statusBadge =
				wo.docstatus === 0
					? `<span class="indicator-pill gray">${__("Draft (Will Auto-Submit)")}</span>`
					: `<span class="indicator-pill blue">${escapeHtml(wo.status || "Submitted")}</span>`;
			dlg.fields_dict.wo_summary.$wrapper.html(`
				<div class="ap-qm-banner" style="display:flex;flex-wrap:wrap;gap:12px;align-items:center;justify-content:space-between;padding:10px 12px;border:1px solid var(--border-color);border-radius:var(--border-radius-md);background:var(--subtle-fg);margin-bottom:8px;">
					<div>
						<div style="font-weight:600;font-size:14px;">
							${escapeHtml(wo.item_name || wo.production_item)}
							<span class="text-muted" style="font-weight:400;">(${escapeHtml(wo.production_item)})</span>
						</div>
						<div class="text-muted" style="font-size:12px;margin-top:2px;">
							${wo.sales_order ? `${__("SO")}: <b>${escapeHtml(wo.sales_order)}</b> · ` : ""}
							${wo.bom_no ? `${__("BOM")}: <b>${escapeHtml(wo.bom_no)}</b> · ` : ""}
							${__("Ordered")}: <b>${fmtQty(wo.qty)}</b> · ${__("Produced")}: <b>${fmtQty(
				wo.produced_qty
			)}</b> (${pct}%)
						</div>
					</div>
					<div>${statusBadge}</div>
				</div>
			`);
		}

		function renderOperatorsBox() {
			const $box = dlg.fields_dict.operators_box.$wrapper;
			$box.html(`
				<div class="frappe-control">
					<label class="control-label" style="font-size:12px;color:var(--text-muted);">${__(
						"Operators (Optional)"
					)}</label>
					<div class="ap-op-picker"></div>
					<div class="ap-op-chips" style="display:flex;flex-wrap:wrap;gap:4px;margin-top:6px;"></div>
				</div>
			`);
			const picker = frappe.ui.form.make_control({
				df: {
					fieldtype: "Link",
					options: "Employee",
					fieldname: "add_employee",
					placeholder: __("Leave blank or add employee..."),
					onchange() {
						const emp = picker.get_value();
						if (emp && !selectedEmployees.includes(emp)) {
							selectedEmployees.push(emp);
							picker.set_value("");
							renderChips();
						}
					},
				},
				parent: $box.find(".ap-op-picker"),
				render_input: true,
			});
			picker.refresh();

			function renderChips() {
				const $chips = $box.find(".ap-op-chips");
				if (!selectedEmployees.length) {
					$chips.html(
						`<span class="text-muted" style="font-size:11px;">${__(
							"No operator required — submits cleanly as total operation time."
						)}</span>`
					);
					return;
				}
				$chips.html(
					selectedEmployees
						.map(
							(emp) => `
						<span class="badge badge-light" style="display:inline-flex;align-items:center;gap:4px;padding:3px 7px;border:1px solid var(--border-color);">
							${escapeHtml(emp)}
							<a href="#" class="ap-rm-emp text-muted" data-emp="${escapeHtml(emp)}">×</a>
						</span>`
						)
						.join("")
				);
				$chips.find(".ap-rm-emp").on("click", function (e) {
					e.preventDefault();
					const emp = $(this).data("emp");
					selectedEmployees = selectedEmployees.filter((x) => x !== emp);
					renderChips();
				});
			}
			renderChips();
		}

		function renderWorkstationsTable() {
			const $wrap = dlg.fields_dict.workstations_html.$wrapper;
			if (!initialWorkstations.length) {
				$wrap.html(
					`<div class="text-muted" style="font-size:12px;padding:6px 0;">${__(
						"No open Job Cards on this Work Order — Stock Entry will complete production directly."
					)}</div>`
				);
				return;
			}
			const isPerUnit =
				dlg.get_value("time_entry_mode") === "Per Unit Time (mins × Qty)";
			const producedQty = Math.max(flt(dlg.get_value("produced_qty")) || 0, 0);

			const rowsHtml = initialWorkstations
				.map((ws, idx) => {
					const entered = Math.max(flt(ws.entered_minutes), 0);
					const total = isPerUnit ? flt(entered * producedQty, 2) : flt(entered, 2);
					const cardLabel = (ws.cards || [])
						.map((c) => {
							if (typeof c === "string") return c;
							if (!c) return "";
							return c.operation ? `${c.name} (${c.operation})` : c.name || "";
						})
						.filter(Boolean)
						.join(", ");
					return `
					<tr data-idx="${idx}">
						<td>
							<div style="font-weight:500;">${escapeHtml(ws.workstation)}</div>
							<div class="text-muted" style="font-size:11px;">${escapeHtml(cardLabel)}</div>
						</td>
						<td class="text-right text-muted">${flt(ws.planned_minutes, 1)} min</td>
						<td style="width:140px;">
							<input type="number" step="0.5" min="0" class="form-control input-xs text-right ap-ws-mins"
								data-idx="${idx}" value="${entered}" ${ws.skip ? "disabled" : ""}>
						</td>
						<td class="text-right">
							<span class="ap-ws-total badge badge-light" style="font-size:12px;">
								${ws.skip ? __("Skipped") : `${total} min`}
							</span>
						</td>
						<td class="text-center" style="width:65px;">
							<input type="checkbox" class="ap-ws-skip" data-idx="${idx}" ${
						ws.skip ? "checked" : ""
					}>
						</td>
					</tr>`;
				})
				.join("");

			$wrap.html(`
				<div class="table-responsive">
					<table class="table table-bordered table-condensed" style="margin-bottom:4px;font-size:12px;">
						<thead>
							<tr>
								<th>${__("Workstation / Job Card")}</th>
								<th class="text-right">${__("Planned")}</th>
								<th class="text-right">${
									isPerUnit ? __("Per Unit (min)") : __("Total Time (min)")
								}</th>
								<th class="text-right">${__("Booked Total")}</th>
								<th class="text-center">${__("Skip")}</th>
							</tr>
						</thead>
						<tbody>${rowsHtml}</tbody>
					</table>
				</div>
			`);

			$wrap.find(".ap-ws-mins").on("input", function () {
				const idx = cint($(this).data("idx"));
				const val = Math.max(flt($(this).val()), 0);
				initialWorkstations[idx].entered_minutes = val;
				const total = isPerUnit ? flt(val * producedQty, 2) : flt(val, 2);
				$wrap
					.find(`tr[data-idx="${idx}"] .ap-ws-total`)
					.text(initialWorkstations[idx].skip ? __("Skipped") : `${total} min`);
			});

			$wrap.find(".ap-ws-skip").on("change", function () {
				const idx = cint($(this).data("idx"));
				initialWorkstations[idx].skip = $(this).is(":checked") ? 1 : 0;
				renderWorkstationsTable();
			});
		}

		function renderMaterialsTable() {
			const $wrap = dlg.fields_dict.materials_html.$wrapper;
			const rowsHtml = materials
				.map((m, idx) => {
					const avail = flt(m.available_qty, 3);
					const used = flt(m.qty, 3);
					const isShort = used > avail && avail >= 0;
					let varianceBadge = "";
					if (m.is_extra) {
						varianceBadge = `<span class="indicator-pill purple" style="margin-left:4px;">${__(
							"Extra"
						)}</span>`;
					} else if (used > flt(m.required_qty) - flt(m.consumed_qty) + 0.0001) {
						varianceBadge = `<span class="indicator-pill orange" style="margin-left:4px;">${__(
							"Over BOM"
						)}</span>`;
					} else if (used < flt(m.base_qty) - 0.0001) {
						varianceBadge = `<span class="indicator-pill green" style="margin-left:4px;">${__(
							"Under BOM"
						)}</span>`;
					}
					return `
					<tr data-idx="${idx}">
						<td>
							<div style="font-weight:500;">${escapeHtml(m.item_name || m.item_code)}${varianceBadge}</div>
							<div class="text-muted" style="font-size:11px;">${escapeHtml(m.item_code)} · ${escapeHtml(
						m.stock_uom || ""
					)}</div>
						</td>
						<td style="min-width:160px;">
							<input type="text" class="form-control input-xs ap-mat-wh" data-idx="${idx}"
								value="${escapeHtml(m.source_warehouse || wo.source_warehouse || "")}"
								placeholder="${__("Source Warehouse")}">
						</td>
						<td class="text-right text-muted">${m.is_extra ? "—" : fmtQty(m.required_qty)}</td>
						<td class="text-right ${isShort ? "text-danger" : "text-muted"}">
							${fmtQty(avail)}
						</td>
						<td style="width:120px;">
							<input type="number" step="any" min="0" class="form-control input-xs text-right ap-mat-qty"
								data-idx="${idx}" value="${used}">
						</td>
						<td class="text-center" style="width:42px;">
							<button type="button" class="btn btn-xs btn-default ap-mat-rm" data-idx="${idx}" title="${__(
						"Remove"
					)}">×</button>
						</td>
					</tr>`;
				})
				.join("");

			$wrap.html(`
				<div class="table-responsive">
					<table class="table table-bordered table-condensed" style="margin-bottom:8px;font-size:12px;">
						<thead>
							<tr>
								<th>${__("Raw Material")}</th>
								<th>${__("Source Warehouse")}</th>
								<th class="text-right">${__("Planned")}</th>
								<th class="text-right">${__("In Stock")}</th>
								<th class="text-right">${__("Actual Used")}</th>
								<th></th>
							</tr>
						</thead>
						<tbody>${
							rowsHtml ||
							`<tr><td colspan="6" class="text-center text-muted">${__(
								"No raw materials listed. Add below."
							)}</td></tr>`
						}</tbody>
					</table>
				</div>
				<div class="ap-add-material-row" style="display:flex;flex-wrap:wrap;gap:8px;align-items:flex-end;padding:8px;border:1px dashed var(--border-color);border-radius:var(--border-radius-md);background:var(--subtle-fg);">
					<div style="flex:2;min-width:190px;" class="ap-add-item"></div>
					<div style="flex:1.5;min-width:160px;" class="ap-add-wh"></div>
					<div style="width:95px;" class="ap-add-qty"></div>
					<div style="padding-bottom:6px;">
						<button type="button" class="btn btn-xs btn-secondary ap-add-mat-btn">+ ${__(
							"Add Material"
						)}</button>
					</div>
				</div>
			`);

			$wrap.find(".ap-mat-qty").on("change", function () {
				const idx = cint($(this).data("idx"));
				materials[idx].qty = Math.max(flt($(this).val()), 0);
				materials[idx].edited = true;
			});

			$wrap.find(".ap-mat-wh").on("change", function () {
				const idx = cint($(this).data("idx"));
				materials[idx].source_warehouse = $(this).val().trim();
			});

			$wrap.find(".ap-mat-rm").on("click", function () {
				const idx = cint($(this).data("idx"));
				materials.splice(idx, 1);
				renderMaterialsTable();
			});

			addControls.item = frappe.ui.form.make_control({
				df: {
					fieldtype: "Link",
					options: "Item",
					fieldname: "extra_item",
					label: __("Extra Item"),
					get_query: () => ({ filters: { is_stock_item: 1, disabled: 0 } }),
				},
				parent: $wrap.find(".ap-add-item"),
				render_input: true,
			});
			addControls.wh = frappe.ui.form.make_control({
				df: {
					fieldtype: "Link",
					options: "Warehouse",
					fieldname: "extra_wh",
					label: __("Warehouse"),
					default: wo.source_warehouse,
					get_query: () => ({ filters: { company: wo.company, is_group: 0 } }),
				},
				parent: $wrap.find(".ap-add-wh"),
				render_input: true,
			});
			addControls.qty = frappe.ui.form.make_control({
				df: {
					fieldtype: "Float",
					fieldname: "extra_qty",
					label: __("Qty"),
					default: 1,
				},
				parent: $wrap.find(".ap-add-qty"),
				render_input: true,
			});
			addControls.item.refresh();
			addControls.wh.refresh();
			addControls.qty.refresh();

			$wrap.find(".ap-add-mat-btn").on("click", function () {
				const item_code = addControls.item.get_value();
				const qty = flt(addControls.qty.get_value());
				const source_warehouse =
					addControls.wh.get_value() || wo.source_warehouse || "";
				if (!item_code) {
					frappe.msgprint(__("Select an Item to add."));
					return;
				}
				if (qty <= 0) {
					frappe.msgprint(__("Quantity must be greater than zero."));
					return;
				}
				frappe.db
					.get_value("Item", item_code, ["item_name", "stock_uom"])
					.then((res) => {
						const info = res.message || {};
						materials.push({
							item_code,
							item_name: info.item_name || item_code,
							stock_uom: info.stock_uom || "Nos",
							required_qty: 0,
							available_qty: 0,
							qty,
							base_qty: qty,
							source_warehouse,
							is_extra: true,
							edited: true,
						});
						renderMaterialsTable();
					});
			});
		}

		dlg.show();
		renderSummary();
		renderOperatorsBox();
		renderWorkstationsTable();
		renderMaterialsTable();
	};
})();

frappe.ui.form.on("Work Order", {
	refresh(frm) {
		if (frm.is_new()) return;
		const closedStatuses = ["Completed", "Stopped", "Closed", "Cancelled"];
		if (frm.doc.docstatus === 2) return;
		const label = closedStatuses.includes(frm.doc.status)
			? __("Production Details")
			: __("Open Production Workspace");
		frm.add_custom_button(label, () => {
			window.open(`/app/armoplast-production/${encodeURIComponent(frm.doc.name)}`, "_blank");
		})
			.addClass(closedStatuses.includes(frm.doc.status) ? "btn-default" : "btn-primary")
			.removeClass(closedStatuses.includes(frm.doc.status) ? "" : "btn-default");
	},
});
