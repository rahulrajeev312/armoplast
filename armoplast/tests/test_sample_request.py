"""Tests for Armoplast Sample Request, Salesperson Plan, Stock Costing, Invoicing & SO Margin Guard.

	bench --site <test-site> run-tests --module armoplast.tests.test_sample_request
"""

import json

import frappe
from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
from erpnext.selling.doctype.quotation.quotation import make_sales_order
from frappe.utils import add_days, add_to_date, flt, get_time, getdate, now_datetime, nowdate, today

from armoplast.armoplast.report.salesperson_sample_accountability import (
	salesperson_sample_accountability as ssa_report,
)
from armoplast.manufacturing import schedule
from armoplast.samples import billing, plan, production, source
from armoplast.tests.test_estimation import ArmoplastTestBase


class TestArmoplastSampleRequest(ArmoplastTestBase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls._ensure_sample_masters()

	@classmethod
	def _ensure_sample_masters(cls):
		if not frappe.db.exists("Sales Person", "Demo Sales Rep"):
			parent_sp = frappe.db.get_value("Sales Person", {"is_group": 1}, "name") or "Sales Team"
			frappe.get_doc(
				{
					"doctype": "Sales Person",
					"sales_person_name": "Demo Sales Rep",
					"parent_sales_person": parent_sp,
					"is_group": 0,
					"enabled": 1,
				}
			).insert(ignore_permissions=True)
		cls.sales_person = "Demo Sales Rep"

		if not frappe.db.exists("Item Group", "Samples"):
			parent_ig = frappe.db.get_value("Item Group", {"is_group": 1}, "name") or "All Item Groups"
			frappe.get_doc(
				{
					"doctype": "Item Group",
					"item_group_name": "Samples",
					"parent_item_group": parent_ig,
					"is_group": 1,
				}
			).insert(ignore_permissions=True)

		if not frappe.db.exists("Item", "Sample"):
			frappe.get_doc(
				{
					"doctype": "Item",
					"item_code": "Sample",
					"item_name": "Sample",
					"item_group": "Samples",
					"stock_uom": "Nos",
					"is_stock_item": 0,
					"is_sales_item": 1,
					"is_purchase_item": 0,
				}
			).insert(ignore_permissions=True)

	def setUp(self):
		super().setUp()
		self.set_settings(
			default_sample_service_item="Sample",
			default_paid_sample_rate=0,
			enable_salesperson_sample_plan=0,
			enable_sample_margin_guard=0,
			default_min_net_margin_after_sample=15,
			enforce_so_margin_coverage=0,
		)
		self.stores = source.default_stores_warehouse(self.company)
		self.customer = frappe.db.get_value("Opportunity", self.opp_customer, "party_name")

	def _stock_rm(self, item_code="DEMO-RM-MDF18", qty=10, rate=120):
		dt = add_to_date(now_datetime(), minutes=-5)
		se = frappe.new_doc("Stock Entry")
		se.stock_entry_type = "Material Receipt"
		se.company = self.company
		se.posting_date = getdate(dt)
		se.posting_time = get_time(dt)
		se.set_posting_time = 1
		se.append("items", {"item_code": item_code, "t_warehouse": self.stores, "qty": qty, "basic_rate": rate})
		se.insert(ignore_permissions=True)
		se.submit()

	def _ensure_sales_user(self, email="sample_sales@example.com", with_approval=False):
		if not frappe.db.exists("User", email):
			u = frappe.get_doc(
				{
					"doctype": "User",
					"email": email,
					"first_name": "Sample",
					"last_name": "Sales",
					"send_welcome_email": 0,
				}
			)
			u.append("roles", {"role": "Sales User"})
			u.append("roles", {"role": "Stock User"})
			if with_approval:
				u.append("roles", {"role": "Sample Item Request Approval"})
			u.insert(ignore_permissions=True)
		return email

	def test_01_create_from_opportunity_quotation_sales_order_no_junk_items(self):
		opp = frappe.get_doc("Opportunity", self.opp_customer)
		if frappe.db.has_column("Opportunity", "sales_person"):
			opp.db_set("sales_person", self.sales_person, update_modified=False)

		item_count_before = frappe.db.count("Item")
		sr = source.create_sample_request(
			"Opportunity",
			self.opp_customer,
			sample_type="Free",
			sales_person=self.sales_person,
			items=json.dumps([{"sample_title": "Mini Box 10x10cm", "sample_spec": "Walnut swatch", "qty": 1, "uom": "Nos"}]),
			submit=1,
		)
		self.assertEqual(sr["source_doctype"], "Opportunity")
		self.assertEqual(sr["sales_person"], self.sales_person)
		self.assertEqual(sr["docstatus"], 1)
		self.assertEqual(frappe.db.count("Item"), item_count_before)

		est = self.save(self.walnut_payload(quote_qty=10))
		gen = self.generate(est["name"])
		q = frappe.get_doc("Quotation", gen["quotation"])
		if frappe.db.has_column("Quotation", "sales_person"):
			q.db_set("sales_person", self.sales_person, update_modified=False)

		item_count_after_gen = frappe.db.count("Item")
		# Creating without required_by when Quotation has no delivery_date must enforce MandatoryError
		self.assertRaises(
			frappe.MandatoryError,
			source.create_sample_request,
			"Quotation",
			q.name,
			sample_type="Paid - Deductible",
			sales_person=self.sales_person,
			items=json.dumps([{"sample_title": "Deductible Quote Swatch", "qty": 1, "uom": "Nos", "quoted_sample_price": 150}]),
			submit=1,
		)
		sr_q = source.create_sample_request(
			"Quotation",
			q.name,
			sample_type="Paid - Deductible",
			sales_person=self.sales_person,
			required_by=add_days(today(), 3),
			items=json.dumps([{"sample_title": "Deductible Quote Swatch", "qty": 1, "uom": "Nos", "quoted_sample_price": 150}]),
			submit=1,
		)
		self.assertEqual(sr_q["quotation"], q.name)
		self.assertEqual(sr_q["is_deductible"], 1)
		self.assertEqual(frappe.db.count("Item"), item_count_after_gen)

		q.reload()
		q.submit()
		so = make_sales_order(q.name)
		so.delivery_date = add_days(today(), 7)
		so.insert(ignore_permissions=True)
		sr_so = source.create_sample_request("Sales Order", so.name, sample_type="Free", sales_person=self.sales_person, submit=1)
		self.assertEqual(sr_so["sales_order"], so.name)

	def test_02_salesperson_plan_quota_and_approval(self):
		p = frappe.get_doc(
			{
				"doctype": "Armoplast Salesperson Sample Plan",
				"enabled": 1,
				"sales_person": self.sales_person,
				"company": self.company,
				"period_type": "Monthly",
				"from_date": add_days(today(), -5),
				"to_date": add_days(today(), 25),
				"max_free_samples": 1,
				"free_sample_budget": 150,
				"max_cost_per_free_sample": 150,
				"min_net_margin_percent": 15,
				"require_approval_over_budget": 1,
			}
		).insert(ignore_permissions=True)
		self.assertTrue(p.name)

		# When disabled in settings (default), quota does not block sales users
		sales_user = self._ensure_sales_user("sample_rep@example.com", with_approval=False)
		frappe.set_user(sales_user)
		sr_free = source.create_sample_request(
			"Opportunity",
			self.opp_customer,
			sample_type="Free",
			sales_person=self.sales_person,
			items=json.dumps([{"sample_title": "Unrestricted Free Sample", "qty": 1, "uom": "Nos", "estimated_cost": 500}]),
			submit=1,
		)
		self.assertEqual(sr_free["docstatus"], 1)
		self.assertEqual(sr_free["over_plan_quota"], 0)

		# When enabled in settings, quotas are enforced
		frappe.set_user("Administrator")
		self.set_settings(enable_salesperson_sample_plan=1)

		# 1st Free sample within quota submits cleanly (note sr_free was 500, so cancel it first for clean quota test)
		frappe.get_doc("Armoplast Sample Request", sr_free["name"]).cancel()
		sr1 = source.create_sample_request(
			"Opportunity",
			self.opp_customer,
			sample_type="Free",
			sales_person=self.sales_person,
			items=json.dumps([{"sample_title": "Sample 1", "qty": 1, "uom": "Nos", "estimated_cost": 100}]),
			submit=1,
		)
		self.assertEqual(sr1["docstatus"], 1)

		# 2nd Free sample exceeds max_free_samples=1 -> non-approver blocked
		frappe.set_user(sales_user)
		sr2 = source.create_sample_request(
			"Opportunity",
			self.opp_customer,
			sample_type="Free",
			sales_person=self.sales_person,
			items=json.dumps([{"sample_title": "Sample 2", "qty": 1, "uom": "Nos", "estimated_cost": 80}]),
			submit=0,
		)
		self.assertEqual(sr2["over_plan_quota"], 1)
		doc2 = frappe.get_doc("Armoplast Sample Request", sr2["name"])
		self.assertRaises(frappe.ValidationError, doc2.submit)

		# Approver approves and submits
		frappe.set_user("Administrator")
		approved = plan.approve_sample_request(sr2["name"], override_reason="Strategic customer", submit=1)
		self.assertEqual(approved["docstatus"], 1)
		self.assertEqual(approved["approval_status"], "Approved")

	def test_03_production_screen_material_issue_purchase_mr_and_cost_sync(self):
		self._stock_rm("DEMO-RM-MDF18", qty=10, rate=120)
		sr = source.create_sample_request(
			"Opportunity",
			self.opp_customer,
			sample_type="Free",
			sales_person=self.sales_person,
			items=json.dumps([{"sample_title": "Swatch Board", "qty": 1, "uom": "Nos"}]),
			submit=1,
		)

		sched = schedule.get_production_schedule(date_filter="all", status="open", item_type="samples", search=sr["name"])
		self.assertTrue(any(x["name"] == sr["name"] for x in sched["sample_requests"]))

		mr = production.create_sample_purchase_mr(
			sr["name"],
			items=json.dumps([{"item_code": "DEMO-RM-WALNUT", "qty": 2, "warehouse": self.stores}]),
			schedule_date=add_days(today(), 2),
			submit=1,
		)
		self.assertEqual(mr["docstatus"], 1)

		out = production.complete_sample_production(
			sr["name"],
			payload=json.dumps(
				{
					"inhouse_hours": 2,
					"inhouse_rate": 35,
					"outsource_hours": 3,
					"outsource_rate": 10,
					"materials": [{"item_code": "DEMO-RM-MDF18", "qty": 1, "source_warehouse": self.stores}],
				}
			),
			issue_materials=1,
		)
		self.assertTrue(out["stock_entry"])
		sr_doc = frappe.get_doc("Armoplast Sample Request", sr["name"])
		self.assertEqual(sr_doc.production_status, "Ready")
		self.assertEqual(flt(sr_doc.materials[0].issued_qty), 1.0)
		self.assertEqual(flt(sr_doc.actual_material_cost), 120.0)
		self.assertEqual(flt(sr_doc.inhouse_cost), 70.0)
		self.assertEqual(flt(sr_doc.outsource_cost), 30.0)
		self.assertEqual(flt(sr_doc.actual_labour_cost), 100.0)
		self.assertEqual(flt(sr_doc.actual_total_cost), 220.0)

		# Re-submitting production when Ready must be blocked (no duplicate Material Issue SEs)
		self.assertRaises(frappe.ValidationError, production.complete_sample_production, sr["name"], None, 1)

		# Reopening and increasing qty from 1 -> 3 must issue only the delta (2.0), not re-issue the full 3.0
		production.reopen_sample_production(sr["name"])
		out2 = production.complete_sample_production(
			sr["name"],
			payload=json.dumps(
				{
					"inhouse_hours": 2,
					"inhouse_rate": 35,
					"outsource_hours": 3,
					"outsource_rate": 10,
					"materials": [{"item_code": "DEMO-RM-MDF18", "qty": 3, "source_warehouse": self.stores}],
				}
			),
			issue_materials=1,
		)
		se2 = frappe.get_doc("Stock Entry", out2["stock_entry"])
		self.assertEqual(flt(se2.items[0].qty), 2.0)
		sr_doc.reload()
		self.assertEqual(flt(sr_doc.materials[0].issued_qty), 3.0)
		self.assertEqual(flt(sr_doc.actual_material_cost), 360.0)

	def test_04_paid_separate_invoice_and_payment_sync(self):
		self._stock_rm("DEMO-RM-MDF18", qty=5, rate=100)
		# Paid with 0 charge and 0 setting default must be blocked
		self.assertRaises(
			frappe.ValidationError,
			source.create_sample_request,
			"Opportunity",
			self.opp_customer,
			sample_type="Paid",
			sales_person=self.sales_person,
			items=json.dumps([{"sample_title": "Zero Price Prototype", "qty": 1, "uom": "Nos", "quoted_sample_price": 0}]),
			submit=1,
		)

		# Configure default paid sample sales amount in Settings -> auto-populates 250
		self.set_settings(default_paid_sample_rate=250)
		sr_def = source.create_sample_request(
			"Opportunity",
			self.opp_customer,
			sample_type="Paid",
			sales_person=self.sales_person,
			items=json.dumps([{"sample_title": "Default Priced Prototype", "qty": 1, "uom": "Nos", "quoted_sample_price": 0}]),
			submit=1,
		)
		self.assertEqual(flt(sr_def["customer_charge_amount"]), 250.0)
		self.assertEqual(sr_def["is_deductible"], 0)

		# Explicit charge overrides setting default
		sr = source.create_sample_request(
			"Opportunity",
			self.opp_customer,
			sample_type="Paid",
			sales_person=self.sales_person,
			items=json.dumps([{"sample_title": "Paid Prototype", "qty": 1, "uom": "Nos", "quoted_sample_price": 500}]),
			submit=1,
		)
		self.assertEqual(flt(sr["customer_charge_amount"]), 500.0)
		self.assertEqual(sr["billing_status"], "To Invoice")

		# Complete production AND create/submit Sales Invoice in one call from the Production page
		comp = production.complete_sample_production(
			sr["name"],
			payload=json.dumps({"materials": [{"item_code": "DEMO-RM-MDF18", "qty": 1, "source_warehouse": self.stores}]}),
			issue_materials=1,
			create_invoice=1,
			submit_invoice=1,
		)
		self.assertTrue(comp["stock_entry"])
		self.assertTrue(comp["sales_invoice"])
		self.assertRaises(frappe.ValidationError, billing.create_sample_sales_invoice, sr["name"], 1)

		sr_doc = frappe.get_doc("Armoplast Sample Request", sr["name"])
		self.assertEqual(sr_doc.production_status, "Ready")
		self.assertEqual(sr_doc.billing_status, "Invoiced")
		self.assertGreater(flt(sr_doc.invoiced_amount), 0)

		pe = get_payment_entry("Sales Invoice", comp["sales_invoice"])
		pe.insert(ignore_permissions=True)
		pe.submit()

		sr_doc.reload()
		self.assertEqual(sr_doc.billing_status, "Paid")
		self.assertEqual(flt(sr_doc.paid_amount), flt(sr_doc.invoiced_amount))

	def test_05_paid_deductible_invoice_credit_note_and_reconciliation(self):
		from erpnext.selling.doctype.sales_order.sales_order import make_sales_invoice

		est = self.save(self.walnut_payload(quote_qty=10, target_margin=35))
		gen = self.generate(est["name"])
		q = frappe.get_doc("Quotation", gen["quotation"])
		if frappe.db.has_column("Quotation", "sales_person"):
			q.db_set("sales_person", self.sales_person, update_modified=False)
		q.submit()

		so = make_sales_order(q.name)
		so.delivery_date = add_days(today(), 5)
		so.insert(ignore_permissions=True)
		so.submit()

		# 1. Create Paid - Deductible sample (requires >0 sales amount; no Margin Guard blocking)
		sr_ded = source.create_sample_request(
			"Opportunity",
			self.opp_customer,
			sample_type="Paid - Deductible",
			sales_person=self.sales_person,
			items=json.dumps([{"sample_title": "Deductible Sample", "qty": 1, "uom": "Nos", "quoted_sample_price": 250}]),
			submit=1,
		)
		self.assertEqual(sr_ded["is_deductible"], 1)

		# 2. Sample Sales Invoice & Payment Entry (customer pays sample upfront)
		si_ded = billing.create_sample_sales_invoice(sr_ded["name"], submit=1)
		pe_ded = get_payment_entry("Sales Invoice", si_ded["name"])
		pe_ded.insert(ignore_permissions=True)
		pe_ded.submit()
		sr_doc = frappe.get_doc("Armoplast Sample Request", sr_ded["name"])
		self.assertEqual(sr_doc.billing_status, "Paid")
		self.assertEqual(flt(sr_doc.paid_amount), flt(si_ded["grand_total"]))

		# 3. Create & submit Final Sales Invoice -> automatically issues & reconciles Credit Note
		final_si = make_sales_invoice(so.name)
		final_si.posting_date = nowdate()
		final_si.insert(ignore_permissions=True)
		grand_total_before = flt(final_si.grand_total)
		final_si.submit()

		cn_name = frappe.db.get_value(
			"Sales Invoice",
			{"armo_sample_request": sr_ded["name"], "is_return": 1, "docstatus": 1},
			"name",
		)
		self.assertTrue(cn_name)
		cn_doc = frappe.get_doc("Sales Invoice", cn_name)
		self.assertEqual(cn_doc.is_return, 1)
		self.assertEqual(cn_doc.return_against, si_ded["name"])
		self.assertEqual(cn_doc.update_outstanding_for_self, 1)

		final_si.reload()
		self.assertAlmostEqual(flt(final_si.outstanding_amount), grand_total_before - abs(flt(cn_doc.grand_total)), places=2)

		summary = billing.get_order_sample_summary("Sales Invoice", final_si.name)
		self.assertFalse(any(s["name"] == sr_ded["name"] for s in summary["deductible_samples"]))

		sr_doc.reload()
		self.assertEqual(sr_doc.billing_status, "Credited")
		self.assertEqual(flt(sr_doc.credited_amount), flt(sr_doc.invoiced_amount))

		# Duplicate Credit Note must be blocked
		self.assertRaises(frappe.ValidationError, billing.create_sample_credit_note, sr_ded["name"], final_si.name, None, 1)

		# Accountability report check
		cols, data, _, _ = ssa_report.execute({"company": self.company, "from_date": nowdate(), "to_date": nowdate()})
		col_names = [c["fieldname"] for c in cols]
		self.assertIn("deductible_billed", col_names)
		self.assertIn("credited", col_names)
		self.assertTrue(any(r["sales_person"] == self.sales_person and flt(r["credited"]) > 0 for r in data))
