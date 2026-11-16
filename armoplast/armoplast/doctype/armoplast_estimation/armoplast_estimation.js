frappe.ui.form.on("Armoplast Estimation", {
	refresh(frm) {
		if (frm.is_new()) {
			// estimations are authored in the Smart Estimation screen
			frappe.set_route("smart-estimation");
			return;
		}
		frm.add_custom_button(__("Open in Smart Estimation"), () => {
			frappe.set_route("smart-estimation", frm.doc.name);
		}).addClass("btn-primary");
		frm.disable_form();
		frm.set_intro(__("Estimated costs are planning estimates, not realised manufacturing cost. Edit products in Smart Estimation."), "blue");
	},
});
