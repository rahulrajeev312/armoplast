// Sample Request creation, Credit Note trigger & summary banner on Opportunity, Quotation, Sales Order, and Final Sales Invoice
frappe.provide("armoplast.samples");

["Opportunity", "Quotation", "Sales Order", "Sales Invoice"].forEach((dt) => {
	frappe.ui.form.on(dt, {
		refresh(frm) {
			if (frm.is_new() || frm.doc.docstatus === 2) return;
			if (dt !== "Sales Invoice" && frappe.model.can_create("Armoplast Sample Request")) {
				frm.add_custom_button(
					__("Sample Request"),
					() => armoplast.samples.open_create_dialog(frm),
					__("Create")
				);
			}
			if (frappe.model.can_read("Armoplast Sample Request")) {
				armoplast.samples.render_order_summary(frm);
			}
		},
	});
});

armoplast.samples.open_create_dialog = function (frm) {
	frappe.xcall("armoplast.samples.source.get_source_context", {
		source_doctype: frm.doctype,
		source_name: frm.doc.name,
	}).then((ctx) => {
		const rows = (ctx.selectable_rows || []).map((r) => ({
			...r,
			__checked: 1,
			quoted_sample_price: flt(r.quoted_sample_price || 0),
			estimated_cost: flt(r.estimated_cost || 0),
		}));

		const defaultPaidRate = flt(ctx.default_paid_sample_rate || 0);
		const d = new frappe.ui.Dialog({
			title: __("Create Sample Request — {0}", [frm.doc.name]),
			size: "extra-large",
			fields: [
				{
					fieldtype: "Select",
					fieldname: "sample_type",
					label: __("Sample Billing Type"),
					options: "Free\nPaid\nPaid - Deductible",
					default: "Free",
					reqd: 1,
					onchange() {
						const t = d.get_value("sample_type");
						const gridData = (d.fields_dict.items && d.fields_dict.items.df.data) || [];
						if (["Paid", "Paid - Deductible"].includes(t) && defaultPaidRate > 0) {
							gridData.forEach((r) => {
								if (flt(r.quoted_sample_price) <= 0) {
									r.quoted_sample_price = defaultPaidRate;
								}
							});
							d.fields_dict.items.grid.refresh();
						}
					},
				},
				{
					fieldtype: "Select",
					fieldname: "purpose",
					label: __("Purpose"),
					options: "New Enquiry / Pre-Sales\nCounter Sample / Revision\nPre-Production Approval",
					default: "New Enquiry / Pre-Sales",
				},
				{ fieldtype: "Column Break" },
				{
					fieldtype: "Link",
					fieldname: "sales_person",
					label: __("Sales Person"),
					options: "Sales Person",
					default: ctx.sales_person || "",
					reqd: 1,
					get_query: () => ({ filters: { enabled: 1, is_group: 0 } }),
				},
				{
					fieldtype: "Date",
					fieldname: "required_by",
					label: __("Required By"),
					default: ctx.required_by || "",
					reqd: 1,
				},
				{
					fieldtype: "Check",
					fieldname: "submit_now",
					label: __("Submit immediately"),
					default: frappe.model.can_submit("Armoplast Sample Request") ? 1 : 0,
					hidden: frappe.model.can_submit("Armoplast Sample Request") ? 0 : 1,
				},
				{ fieldtype: "Section Break", label: __("Sample Items (edit size/spec if sample differs from final order)") },
				{
					fieldtype: "Table",
					fieldname: "items",
					cannot_add_rows: false,
					data: rows.length
						? rows
						: [
								{
									__checked: 1,
									sample_title: `Sample for ${ctx.customer_name || frm.doc.name}`,
									sample_spec: "",
									qty: 1,
									uom: "Nos",
									quoted_sample_price: 0,
									estimated_cost: 0,
								},
						  ],
					get_data: () => d.fields_dict.items.df.data,
					fields: [
						{ fieldtype: "Data", fieldname: "sample_title", label: __("Sample Item / Description"), in_list_view: 1, reqd: 1, columns: 3 },
						{ fieldtype: "Data", fieldname: "sample_spec", label: __("Sample Size / Spec"), in_list_view: 1, columns: 3 },
						{ fieldtype: "Float", fieldname: "qty", label: __("Qty"), in_list_view: 1, default: 1, columns: 1 },
						{ fieldtype: "Link", fieldname: "uom", label: __("UOM"), options: "UOM", in_list_view: 1, default: "Nos", columns: 1 },
						{ fieldtype: "Currency", fieldname: "quoted_sample_price", label: __("Charge"), in_list_view: 1, columns: 1 },
						{ fieldtype: "Currency", fieldname: "estimated_cost", label: __("Est. Cost"), in_list_view: 1, columns: 1 },
						{ fieldtype: "Data", fieldname: "reference_item_code", hidden: 1 },
						{ fieldtype: "Data", fieldname: "reference_item_name", hidden: 1 },
						{ fieldtype: "Data", fieldname: "source_row_id", hidden: 1 },
						{ fieldtype: "Currency", fieldname: "target_selling_price", hidden: 1 },
						{ fieldtype: "Data", fieldname: "image", hidden: 1 },
					],
				},
				{ fieldtype: "Small Text", fieldname: "notes", label: __("Instructions for Production") },
			],
			primary_action_label: __("Create Sample Request"),
			primary_action(vals) {
				const grid = d.fields_dict.items.grid;
				let selected = grid.get_selected_children();
				if (!selected.length) {
					selected = d.fields_dict.items.df.data || [];
				}
				if (!selected.length) {
					frappe.throw(__("Add at least one sample item."));
				}
				if (["Paid", "Paid - Deductible"].includes(vals.sample_type)) {
					const totalCharge = selected.reduce(
						(acc, r) => acc + flt(r.qty || 1) * flt(r.quoted_sample_price),
						0
					);
					if (totalCharge <= 0) {
						frappe.throw(
							__(
								"Please enter a positive Sales Amount (Charge) for '{0}' sample items (or configure a default in Armoplast Estimation Settings).",
								[vals.sample_type]
							)
						);
					}
				}
				frappe.call({
					method: "armoplast.samples.source.create_sample_request",
					type: "POST",
					args: {
						source_doctype: frm.doctype,
						source_name: frm.doc.name,
						sample_type: vals.sample_type,
						purpose: vals.purpose,
						sales_person: vals.sales_person,
						required_by: vals.required_by || "",
						is_deductible: vals.sample_type === "Paid - Deductible" ? 1 : 0,
						items: JSON.stringify(selected),
						notes: vals.notes || "",
						submit: vals.submit_now ? 1 : 0,
					},
					freeze: true,
					callback(r) {
						d.hide();
						const doc = r.message;
						if (doc && doc.name) {
							frappe.show_alert({
								message: __("Sample Request {0} created", [doc.name]),
								indicator: "green",
							});
							frappe.set_route("Form", "Armoplast Sample Request", doc.name);
						}
					},
				});
			},
		});
		d.show();
	});
};

armoplast.samples.render_order_summary = function (frm) {
	frappe.xcall("armoplast.samples.billing.get_order_sample_summary", {
		doctype: frm.doctype,
		docname: frm.doc.name,
	}).then((res) => {
		if (!res) return;
		const samples = res.samples || [];
		const deductibles = res.deductible_samples || [];
		const esc = frappe.utils.escape_html;

		frm.$wrapper.find(".armo-sample-banner").remove();
		if (!samples.length && !deductibles.length) return;

		const rowsHtml = samples
			.map((s) => {
				const cost = flt(s.actual_total_cost) || flt(s.estimated_total_cost);
				return `<span style="display:inline-flex;align-items:center;gap:6px;margin:2px 8px 2px 0;padding:2px 8px;border:1px solid var(--border-color);border-radius:6px;font-size:12px;">
					<a href="/app/armoplast-sample-request/${encodeURIComponent(s.name)}"><b>${esc(s.name)}</b></a>
					<span class="text-muted">${esc(s.sample_type)}</span>
					<span>· ${esc(s.production_status || "")}</span>
					<span>· ${esc(s.billing_status || "")}</span>
					${cost > 0 ? `<span>· ${format_currency(cost)}</span>` : ""}
				</span>`;
			})
			.join("");

		let deductHtml = "";
		if (
			frm.doctype === "Sales Invoice" &&
			frm.doc.docstatus === 1 &&
			!cint(frm.doc.is_return) &&
			flt(frm.doc.outstanding_amount) > 0.01 &&
			deductibles.length &&
			frappe.model.can_create("Sales Invoice")
		) {
			deductHtml = `<div style="margin-top:8px;display:flex;flex-wrap:wrap;gap:6px;">${deductibles
				.map(
					(s) =>
						`<button type="button" class="btn btn-xs btn-primary armo-apply-sample-credit" data-sample="${esc(
							s.name
						)}">${__("Create & Apply Credit Note ({0}: {1})", [
							s.name,
							format_currency(flt(s.paid_amount) || flt(s.invoiced_amount)),
						])}</button>`
				)
				.join("")}</div>`;
		} else if (deductibles.length) {
			deductHtml = `<div class="text-muted" style="margin-top:6px;font-size:12px;">${__(
				"Paid - Deductible sample credit ready ({0}). Submitting this Final Sales Invoice will automatically create & apply its Credit Note.",
				[deductibles.map((s) => `${s.name}: ${format_currency(flt(s.paid_amount) || flt(s.invoiced_amount))}`).join(", ")]
			)}</div>`;
		}

		const $banner = $(`
			<div class="armo-sample-banner" style="padding:10px 14px;margin:8px 0;border:1px solid var(--border-color);border-radius:8px;background:var(--subtle-fg);">
				<div style="font-weight:600;font-size:12px;margin-bottom:4px;">${__("Linked Sample Requests ({0})", [samples.length])}</div>
				<div>${rowsHtml}</div>
				${deductHtml}
			</div>
		`);
		$banner.find(".armo-apply-sample-credit").on("click", (e) => {
			const sr = $(e.currentTarget).data("sample");
			frappe.confirm(
				__(
					"Create and submit a Credit Note against the sample invoice for {0}, and apply it to reduce {1}?",
					[sr, frm.doc.name]
				),
				() => {
					frappe.call({
						method: "armoplast.samples.billing.create_sample_credit_note",
						type: "POST",
						args: {
							sample_request: sr,
							target_sales_invoice: frm.doc.name,
							submit: 1,
						},
						freeze: true,
						freeze_message: __("Creating & Applying Credit Note..."),
						callback(r) {
							const out = r.message || {};
							frappe.show_alert({
								message: __("Credit Note {0} created and applied", [out.name || ""]),
								indicator: "green",
							});
							frm.reload_doc();
						},
					});
				}
			);
		});
		const $tabs = frm.$wrapper.find(".form-tabs-list").first();
		if ($tabs.length) {
			$banner.insertBefore($tabs);
		} else {
			frm.$wrapper.find(".form-layout").first().prepend($banner);
		}
	});
};
