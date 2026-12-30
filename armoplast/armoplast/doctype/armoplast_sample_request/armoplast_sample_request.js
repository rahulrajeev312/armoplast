frappe.ui.form.on("Armoplast Sample Request", {
	refresh(frm) {
		frappe.xcall("armoplast.samples.plan.get_sample_settings").then((s) => {
			frm._sample_settings = s || {};
			const showPlan = Boolean(s && s.enable_salesperson_sample_plan) || Boolean(frm.doc.over_plan_quota);
			frm.toggle_display("sec_plan", showPlan);
		});

		if (frm.is_new()) return;

		if (frm.doc.over_plan_quota && frm.doc.approval_status !== "Approved") {
			frm.dashboard.set_headline_alert(
				__("Exceeds Salesperson Sample Plan quota — Manager Approval required before submission."),
				"orange"
			);
		} else if (frm.doc.billing_status === "Margin Shortfall") {
			frm.dashboard.set_headline_alert(
				__("Linked Quotation/Sales Order margin does not cover this sample's cost."),
				"red"
			);
		}

		const canApprove =
			frappe.user_roles.includes("Sample Item Request Approval") ||
			frappe.user_roles.includes("Armoplast Estimation Manager") ||
			frappe.user_roles.includes("Sales Manager") ||
			frappe.user_roles.includes("System Manager");

		if (frm.doc.docstatus === 0 && canApprove && frm.doc.approval_status !== "Approved") {
			frm.add_custom_button(__("Approve Sample"), () => {
				frappe.prompt(
					[{ fieldtype: "Small Text", fieldname: "override_reason", label: __("Approval / Override Note") }],
					(vals) => {
						frappe.call({
							method: "armoplast.samples.plan.approve_sample_request",
							type: "POST",
							args: { name: frm.doc.name, override_reason: vals.override_reason || "" },
							freeze: true,
							callback() {
								frm.reload_doc();
							},
						});
					},
					__("Approve Sample Request")
				);
			}, __("Actions"));
		}

		if (frm.doc.docstatus === 1) {
			frm.add_custom_button(__("Open in Production Screen"), () => {
				frappe.set_route("armoplast-production", "sample", frm.doc.name);
			}).addClass("btn-primary-light");

			if (
				["Paid", "Paid - Deductible", "Paid - Separate Invoice"].includes(frm.doc.sample_type) &&
				["To Invoice", "Invoiced"].includes(frm.doc.billing_status) &&
				frappe.model.can_create("Sales Invoice")
			) {
				frm.add_custom_button(__("Sales Invoice"), () => {
					frappe.call({
						method: "armoplast.samples.billing.create_sample_sales_invoice",
						type: "POST",
						args: { sample_request: frm.doc.name, submit: 0 },
						freeze: true,
						callback(r) {
							if (r.message && r.message.name) {
								frappe.set_route("Form", "Sales Invoice", r.message.name);
							}
						},
					});
				}, __("Create"));
			}

			if (
				(frm.doc.sample_type === "Paid - Deductible" || cint(frm.doc.is_deductible)) &&
				flt(frm.doc.invoiced_amount) > 0 &&
				frm.doc.billing_status !== "Credited" &&
				frappe.model.can_create("Sales Invoice")
			) {
				frm.add_custom_button(__("Credit Note (Return)"), () => {
					frappe.call({
						method: "armoplast.samples.billing.create_sample_credit_note",
						type: "POST",
						args: { sample_request: frm.doc.name, submit: 0 },
						freeze: true,
						callback(r) {
							if (r.message && r.message.name) {
								frappe.set_route("Form", "Sales Invoice", r.message.name);
							}
						},
					});
				}, __("Create"));
			}

			if (["Approved / Queued", "In Production", "Ready"].includes(frm.doc.production_status)) {
				frm.add_custom_button(__("Mark Completed"), () => {
					frappe.prompt(
						[
							{
								fieldtype: "Date",
								fieldname: "dispatched_on",
								label: __("Completed On"),
								default: frappe.datetime.get_today(),
								reqd: 1,
							},
						],
						(vals) => {
							frappe.call({
								method: "armoplast.samples.production.mark_sample_dispatched",
								type: "POST",
								args: {
									sample_request: frm.doc.name,
									dispatched_on: vals.dispatched_on || frappe.datetime.get_today(),
								},
								freeze: true,
								callback() {
									frm.reload_doc();
								},
							});
						},
						__("Complete Sample")
					);
				}, __("Actions"));
			}

			if (frm.doc.production_status === "Completed" || frm.doc.production_status === "Dispatched") {
				frm.add_custom_button(__("Customer Approved"), () => {
					frm.set_value("production_status", "Customer Approved");
					frm.save("Update");
				}, __("Customer Feedback"));
				frm.add_custom_button(__("Customer Rejected"), () => {
					frm.set_value("production_status", "Customer Rejected");
					frm.save("Update");
				}, __("Customer Feedback"));
			}
		}
	},
	sample_type(frm) {
		if (!["Paid", "Paid - Deductible"].includes(frm.doc.sample_type)) return;
		const applyDefault = (s) => {
			const rate = flt(s && s.default_paid_sample_rate);
			if (rate <= 0) return;
			let dirty = false;
			(frm.doc.items || []).forEach((row) => {
				if (flt(row.quoted_sample_price) <= 0) {
					frappe.model.set_value(row.doctype, row.name, "quoted_sample_price", rate);
					dirty = true;
				}
			});
			if (dirty) frm.refresh_field("items");
		};
		if (frm._sample_settings) {
			applyDefault(frm._sample_settings);
		} else {
			frappe.xcall("armoplast.samples.plan.get_sample_settings").then((s) => {
				frm._sample_settings = s || {};
				applyDefault(frm._sample_settings);
			});
		}
	},
	inhouse_hours(frm) {
		frm.set_value("inhouse_cost", flt(frm.doc.inhouse_hours) * flt(frm.doc.inhouse_rate));
		frm.set_value("hours_spent", flt(frm.doc.inhouse_hours) + flt(frm.doc.outsource_hours));
	},
	outsource_hours(frm) {
		frm.set_value("outsource_cost", flt(frm.doc.outsource_hours) * flt(frm.doc.outsource_rate));
		frm.set_value("hours_spent", flt(frm.doc.inhouse_hours) + flt(frm.doc.outsource_hours));
	},
});
