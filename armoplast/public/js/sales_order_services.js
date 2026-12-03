// "Supplier POs" button: draft Purchase Orders for the external services of an Armoplast estimate
frappe.ui.form.on("Sales Order", {
	refresh(frm) {
		if (frm.is_new() || frm.doc.docstatus === 2 || !frm.doc.armo_source_estimation) return;
		frappe.xcall("armoplast.estimation.purchasing.pending_supplier_po_count", { sales_order: frm.doc.name }).then((n) => {
			if (!n) return;
			frm.add_custom_button(__("Supplier POs ({0})", [n]), () => {
				frappe.confirm(__("Create draft Purchase Orders for {0} external service line(s)?", [n]), () => {
					frappe.xcall("armoplast.estimation.purchasing.create_supplier_pos", { sales_order: frm.doc.name }).then((names) => {
						frappe.show_alert({ message: __("Created: {0}", [(names || []).join(", ")]), indicator: "green" });
						frm.reload_doc();
					});
				});
			}, __("Create"));
		});
	},
});
