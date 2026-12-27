// Enhance Sales Order -> Create -> Work Order dialog with Planned Start/End & Expected Delivery dates.
frappe.provide("armoplast");

frappe.ui.form.on("Sales Order", {
	setup(frm) {
		if (!armoplast.__so_wo_patched && erpnext?.selling?.SalesOrderController) {
			armoplast.__so_wo_patched = true;
			const proto = erpnext.selling.SalesOrderController.prototype;
			proto.make_work_order = function () {
				armoplast.open_so_work_order_dialog(this.frm);
			};
		}
	},
});

armoplast.open_so_work_order_dialog = function (frm) {
	frappe.call({
		method: "erpnext.selling.doctype.sales_order.sales_order.get_work_order_items",
		args: { sales_order: frm.doc.name },
		freeze: true,
		callback(r) {
			const rows = r.message || [];
			if (!rows.length) {
				frappe.msgprint({
					title: __("Work Order not created"),
					message: __("No Items with Bill of Materials to Manufacture"),
					indicator: "orange",
				});
				return;
			}
			const can_submit = frappe.model.can_submit("Work Order");
			const d = new frappe.ui.Dialog({
				title: __("Create & Schedule Work Orders"),
				size: "extra-large",
				fields: [
					{
						fieldtype: "Datetime",
						fieldname: "planned_start_date",
						label: __("Planned Start Date"),
						default: frappe.datetime.now_datetime(),
						reqd: 1,
					},
					{ fieldtype: "Column Break" },
					{
						fieldtype: "Datetime",
						fieldname: "planned_end_date",
						label: __("Planned End Date"),
					},
					{ fieldtype: "Column Break" },
					{
						fieldtype: "Date",
						fieldname: "expected_delivery_date",
						label: __("Expected Delivery Date"),
						default: frm.doc.delivery_date || "",
						description: frm.doc.delivery_date
							? __("SO Delivery: {0}", [frappe.datetime.str_to_user(frm.doc.delivery_date)])
							: "",
					},
					{ fieldtype: "Section Break" },
					{
						fieldtype: "Link",
						fieldname: "source_warehouse",
						options: "Warehouse",
						label: __("Stores Warehouse"),
						get_query: () => ({
							filters: { company: frm.doc.company, is_group: 0, disabled: 0 },
						}),
					},
					{ fieldtype: "Column Break" },
					{
						fieldtype: "Link",
						fieldname: "wip_warehouse",
						options: "Warehouse",
						label: __("WIP Warehouse"),
						depends_on: "eval:!doc.skip_transfer",
						get_query: () => ({
							filters: { company: frm.doc.company, is_group: 0, disabled: 0 },
						}),
					},
					{ fieldtype: "Column Break" },
					{
						fieldtype: "Check",
						fieldname: "skip_transfer",
						label: __("Direct Manufacture (Stores → Finished Goods, no WIP)"),
						default: 1,
					},
					{ fieldtype: "Column Break" },
					{
						fieldtype: "Check",
						fieldname: "submit_work_order",
						label: __("Submit Work Orders immediately"),
						default: can_submit ? 1 : 0,
						read_only: can_submit ? 0 : 1,
					},
					{ fieldtype: "Section Break" },
					{
						label: __("Items to Manufacture"),
						fieldtype: "Table",
						fieldname: "items",
						description: __("Select items and adjust BOM, Qty, or per-item dates if needed."),
						data: rows.map((row) => ({
							...row,
							__checked: 1,
							planned_start_date: row.planned_start_date || "",
							planned_end_date: row.planned_end_date || "",
							expected_delivery_date: row.expected_delivery_date || frm.doc.delivery_date || "",
						})),
						get_data: () => d.fields_dict.items.df.data,
						fields: [
							{
								fieldtype: "Read Only",
								fieldname: "item_code",
								label: __("Item Code"),
								in_list_view: 1,
								columns: 2,
							},
							{
								fieldtype: "Link",
								fieldname: "bom",
								options: "BOM",
								reqd: 1,
								label: __("BOM"),
								in_list_view: 1,
								columns: 2,
								get_query: (doc) => ({ filters: { item: doc.item_code } }),
							},
							{
								fieldtype: "Float",
								fieldname: "pending_qty",
								reqd: 1,
								label: __("Qty"),
								in_list_view: 1,
								columns: 1,
							},
							{
								fieldtype: "Datetime",
								fieldname: "planned_start_date",
								label: __("Planned Start"),
								in_list_view: 1,
								columns: 2,
							},
							{
								fieldtype: "Datetime",
								fieldname: "planned_end_date",
								label: __("Planned End"),
								in_list_view: 1,
								columns: 2,
							},
							{
								fieldtype: "Date",
								fieldname: "expected_delivery_date",
								label: __("Expected Delivery"),
								in_list_view: 1,
								columns: 1,
							},
							{
								fieldtype: "Data",
								fieldname: "sales_order_item",
								hidden: 1,
							},
						],
					},
				],
				primary_action_label: __("Create Work Orders"),
				primary_action() {
					const vals = d.get_values() || {};
					const selected = d.fields_dict.items.grid.get_selected_children();
					if (!selected.length) {
						frappe.throw(__("Please select at least one item to continue."));
					}
					frappe.call({
						method: "erpnext.selling.doctype.sales_order.sales_order.make_work_orders",
						args: {
							items: { items: selected },
							company: frm.doc.company,
							sales_order: frm.doc.name,
							project: frm.doc.project,
							planned_start_date: vals.planned_start_date,
							planned_end_date: vals.planned_end_date,
							expected_delivery_date: vals.expected_delivery_date,
							skip_transfer: vals.skip_transfer ? 1 : 0,
							source_warehouse: vals.source_warehouse,
							wip_warehouse: vals.wip_warehouse,
							submit_work_order: vals.submit_work_order ? 1 : 0,
						},
						freeze: true,
						callback(res) {
							d.hide();
							const created = res.message || [];
							if (created.length) {
								const links = created
									.map(
										(n) =>
											`<a href="/app/work-order/${encodeURIComponent(n)}">${frappe.utils.escape_html(n)}</a>`
									)
									.join(", ");
								frappe.show_alert({
									message: __("Created {0}", [created.join(", ")]),
									indicator: "green",
								});
								const info = new frappe.ui.Dialog({
									title: __("Work Orders Created"),
									fields: [
										{
											fieldtype: "HTML",
											fieldname: "summary",
											options: `<div style="padding:4px 0;font-size:13px;">${__("Created")}: <b>${links}</b></div>`,
										},
									],
									primary_action_label: __("Open Production Schedule"),
									primary_action() {
										info.hide();
										frappe.set_route("armoplast-production");
									},
								});
								info.show();
							}
						},
					});
				},
			});

			// Default Stores and WIP warehouse lookups so operators do not pick them manually.
			frappe.db
				.get_value(
					"Warehouse",
					{ company: frm.doc.company, warehouse_name: "Stores", is_group: 0, disabled: 0 },
					"name"
				)
				.then((w) => {
					if (w.message?.name) d.set_value("source_warehouse", w.message.name);
				});
			frappe.db
				.get_value(
					"Warehouse",
					{ company: frm.doc.company, warehouse_name: "Work In Progress", is_group: 0, disabled: 0 },
					"name"
				)
				.then((w) => {
					if (w.message?.name) d.set_value("wip_warehouse", w.message.name);
				});

			d.show();
		},
	});
};
