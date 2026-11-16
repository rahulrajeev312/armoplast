frappe.listview_settings["Armoplast Estimation"] = {
	add_fields: ["status", "issues_count", "revision", "quotation"],
	get_indicator(doc) {
		if (doc.status === "Generated") return [__("Generated"), "green", "status,=,Generated"];
		if (doc.status === "Revised") return [__("Revised"), "gray", "status,=,Revised"];
		if (doc.status === "Ready") return [__("Ready"), "blue", "status,=,Ready"];
		if (doc.issues_count) return [__("Needs Attention ({0})", [doc.issues_count]), "red", "issues_count,>,0"];
		return [__("Draft"), "orange", "status,=,Draft"];
	},
	onload(listview) {
		listview.page.add_inner_button(__("Smart Estimation"), () => frappe.set_route("smart-estimation"));
		listview.page.add_inner_button(__("Needs Attention"), () => listview.filter_area.add([[ "Armoplast Estimation", "issues_count", ">", 0 ]]), __("Filter"));
		listview.page.add_inner_button(__("Mine"), () => listview.filter_area.add([[ "Armoplast Estimation", "owner", "=", frappe.session.user ]]), __("Filter"));
	},
	formatters: {
		gp_percent(value) {
			return value == null ? "" : `${flt(value, 1)}%`;
		},
	},
};
