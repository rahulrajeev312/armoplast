frappe.query_reports["Work Order Costing and Variance"] = {
	filters: [
		{
			fieldname: "view_mode",
			label: __("View Mode"),
			fieldtype: "Select",
			options: ["Item / Work Order Detail", "Sales Order Summary"],
			default: "Item / Work Order Detail",
			on_change(report) {
				syncSwitchButton(report);
				report.refresh();
			},
		},
		{
			fieldname: "company",
			label: __("Company"),
			fieldtype: "Link",
			options: "Company",
			default: frappe.defaults.get_user_default("Company"),
		},
		{
			fieldname: "from_date",
			label: __("From Date"),
			fieldtype: "Date",
			default: frappe.datetime.add_months(frappe.datetime.get_today(), -1),
		},
		{
			fieldname: "to_date",
			label: __("To Date"),
			fieldtype: "Date",
			default: frappe.datetime.get_today(),
		},
		{
			fieldname: "status",
			label: __("Status"),
			fieldtype: "Select",
			options: ["All", "Completed", "Open", "Not Started", "In Process", "Draft"],
			default: "All",
		},
		{
			fieldname: "customer",
			label: __("Customer"),
			fieldtype: "Link",
			options: "Customer",
		},
		{
			fieldname: "sales_order",
			label: __("Sales Order"),
			fieldtype: "Link",
			options: "Sales Order",
		},
		{
			fieldname: "work_order",
			label: __("Work Order"),
			fieldtype: "Link",
			options: "Work Order",
		},
		{
			fieldname: "production_item",
			label: __("Item"),
			fieldtype: "Link",
			options: "Item",
		},
	],
	onload(report) {
		syncSwitchButton(report);
	},
	after_datatable_render(datatable) {
		if (frappe.query_report) {
			syncSwitchButton(frappe.query_report);
		}
	},
	formatter(value, row, column, data, default_formatter) {
		value = default_formatter(value, row, column, data);
		if (!data) return value;

		if (["material_variance", "operating_variance", "total_cost_variance"].includes(column.fieldname)) {
			const v = flt(data[column.fieldname]);
			if (v > 0.005) {
				return `<span class="text-danger font-weight-bold">${value}</span>`;
			}
			if (v < -0.005) {
				return `<span class="text-success font-weight-bold">${value}</span>`;
			}
		}
		if (["actual_profit", "profit_variance", "gross_margin_pct"].includes(column.fieldname)) {
			const v = flt(data[column.fieldname]);
			if (data[column.fieldname] != null) {
				if (v > 0) return `<span class="text-success font-weight-bold">${value}</span>`;
				if (v < 0) return `<span class="text-danger font-weight-bold">${value}</span>`;
			}
		}
		return value;
	},
};

function syncSwitchButton(report) {
	if (!report || !report.page) return;
	const mode = report.get_filter_value("view_mode") || "Item / Work Order Detail";
	const nextMode =
		mode === "Sales Order Summary" ? "Item / Work Order Detail" : "Sales Order Summary";
	const btnLabel =
		mode === "Sales Order Summary"
			? __("Switch to Item / Work Order Detail")
			: __("Switch to Sales Order Summary");

	if (report.__switch_btn) {
		report.__switch_btn.remove();
	}
	report.__switch_btn = report.page.add_inner_button(btnLabel, () => {
		report.set_filter_value("view_mode", nextMode);
	});
}
