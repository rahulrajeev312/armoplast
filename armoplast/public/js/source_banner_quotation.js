// "Created from Armoplast estimation" banner with a link back (and to the latest revision)
frappe.ui.form.on("Quotation", {
	refresh(frm) {
		if (frm.is_new() || !frm.doc.armo_source_estimation) return;
		frappe.xcall("armoplast.estimation.dashboards.get_source_info", { doctype: frm.doctype, name: frm.doc.name }).then((r) => {
			if (!r) return;
			const link = (n) => `<a href="/app/smart-estimation/${encodeURIComponent(n)}">${frappe.utils.escape_html(n)}</a>`;
			let html = __("Created from Smart Estimation {0} (Rev {1}) for {2}", [link(r.name), r.revision, frappe.utils.escape_html(r.customer_name || "")]);
			if (r.latest) html += " · " + __("Latest revision: {0}", [link(r.latest)]);
			if (frm.doc.docstatus === 1) html += " · " + __("Use New Revision in Smart Estimation instead of cancelling directly.");
			frm.dashboard.set_headline_alert(html, r.latest ? "orange" : "blue");
		});
		frm.add_custom_button(__("Smart Estimation"), () => frappe.set_route("smart-estimation", frm.doc.armo_source_estimation), __("View"));
	},
});
