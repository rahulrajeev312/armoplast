frappe.ui.form.on("Opportunity", {
	refresh(frm) {
		if (frm.is_new() || !frappe.model.can_read("Armoplast Estimation")) return;
		frm.add_custom_button(__("Smart Estimation"), () => {
			frappe.route_options = { opportunity: frm.doc.name };
			frappe.set_route("smart-estimation");
		}, __("Create"));
	},
});
