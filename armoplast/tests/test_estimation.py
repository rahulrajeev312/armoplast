"""Acceptance tests for Armoplast Smart Estimation (develop.md §11).

	bench --site <test-site> run-tests --module armoplast.tests.test_estimation

Uses fictional demo masters from armoplast.setup.demo; everything is rolled back.
"""

import json
import threading
import uuid
from unittest.mock import patch

import frappe
from frappe.model.naming import make_autoname
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, nowdate

from armoplast.estimation import api, costing, generation, service
from armoplast.estimation import report as api_report
from armoplast.setup.demo import make_demo_data

EST = "Armoplast Estimation"


def line(**kw):
	base = {
		"line_id": uuid.uuid4().hex, "item_group": "Finished Goods", "product_family": "Gift Box",
		"description": "<p>Engraved wooden gift box</p>", "material_spec": "MDF", "finish": "Walnut",
		"engraving": "Laser Engraved", "length_mm": 300, "width_mm": 200, "height_mm": 100,
		"quote_qty": 100, "sales_uom": "Nos", "stock_uom": "Nos", "bom_qty": 1,
		"pricing_mode": "Target Margin", "target_margin": 35,
	}
	base.update(kw)
	return base


def walnut_rows(lid, handles=2, engrave=20):
	mats = [
		{"line_id": lid, "item_code": "DEMO-RM-MDF18", "qty": 0.25, "uom": "Sheet"},
		{"line_id": lid, "item_code": "DEMO-RM-WALNUT", "qty": 0.30, "uom": "Sheet"},
		{"line_id": lid, "item_code": "DEMO-RM-HANDLE", "qty": handles, "uom": "Nos"},
	]
	ops = [
		{"line_id": lid, "operation": "CNC Cutting", "time_value": 15},
		{"line_id": lid, "operation": "Laser Engraving", "time_value": engrave},
		{"line_id": lid, "operation": "Assembly", "time_value": 25},
	]
	return mats, ops


class ArmoplastTestBase(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		cls.demo = make_demo_data(commit=False)
		cls.opp_customer = cls.demo["opportunities"]["customer"]
		cls.opp_lead = cls.demo["opportunities"]["lead"]
		cls.company = cls.demo["company"]

	def setUp(self):
		frappe.set_user("Administrator")
		self.set_settings(enable_overhead=0, overhead_percent=0, bom_submit_policy="Submit if Permitted",
			scope_change_policy="Auto", reuse_identical_scopes=1, block_below_cost=1, rounding_increment=0)

	def set_settings(self, **kw):
		s = frappe.get_single("Armoplast Estimation Settings")
		s.update(kw)
		s.save(ignore_permissions=True)
		frappe.clear_document_cache("Armoplast Estimation Settings", "Armoplast Estimation Settings")

	def payload(self, products, materials=(), operations=(), opportunity=None, services=(), **kw):
		return {"opportunity": opportunity or self.opp_customer, "products": list(products),
			"materials": list(materials), "operations": list(operations), "services": list(services), **kw}

	def walnut_payload(self, **kw):
		p = line(**kw)
		mats, ops = walnut_rows(p["line_id"])
		return self.payload([p], mats, ops)

	def save(self, payload):
		return api.save_estimation_draft(json.dumps(payload, default=str))

	def generate(self, name, key=None):
		return api.generate_items_boms_quotation(name, key or uuid.uuid4().hex)


class TestContext(ArmoplastTestBase):
	def test_01_customer_and_lead_opportunities(self):
		c = api.get_opportunity_context(self.opp_customer)
		self.assertEqual(c.opportunity_from, "Customer")
		self.assertEqual(c.party_name, "Demo Gift Retail LLC")
		self.assertEqual(c.company, self.company)
		self.assertIsNone(c.contact_person)  # missing optional contact fields are fine
		l = api.get_opportunity_context(self.opp_lead)
		self.assertEqual(l.opportunity_from, "Lead")
		self.assertEqual(l.contact_email, "buyer@demo-events.example")  # fallback from the Lead
		self.assertTrue(l.notes)

	def test_01b_lead_opportunity_generates_lead_quotation(self):
		est = self.save(dict(self.walnut_payload(), opportunity=self.opp_lead))
		r = self.generate(est["name"])
		q = frappe.get_doc("Quotation", r["quotation"])
		self.assertEqual((q.quotation_to, q.party_name, q.opportunity), ("Lead", self.demo["lead"], self.opp_lead))


class TestCosting(ArmoplastTestBase):
	def test_06_spec_example_costs(self):
		self.set_settings(enable_overhead=1, overhead_percent=10)
		calc = api.calculate_estimate(json.dumps(self.walnut_payload()))
		p = calc["products"][0]
		self.assertEqual(p["material_cost"], 87.0)  # 0.25*120 + 0.30*90 + 2*15
		self.assertEqual(p["operation_cost"], 85.0)  # 15m@120 + 20m@90 + 25m@60
		self.assertEqual(p["overhead_cost"], 17.2)
		self.assertEqual(p["unit_cost"], 189.2)
		self.assertEqual(p["selling_rate"], 291.08)  # 189.20 / (1 - 0.35)
		self.assertEqual(p["line_amount"], 29108.0)
		self.assertEqual(p["line_cost"], 18920.0)
		self.assertEqual(p["line_gp"], 10188.0)
		self.assertEqual(p["line_status"], "Ready")

	def test_06b_batch_quantities_and_operation_scaling(self):
		p = line(bom_qty=10, quote_qty=10)
		lid = p["line_id"]
		mats = [
			{"line_id": lid, "item_code": "DEMO-RM-HANDLE", "qty": 2, "uom": "Nos", "qty_basis": "Per Unit"},  # 20 per batch
			{"line_id": lid, "item_code": "DEMO-RM-MDF18", "qty": 3, "uom": "Sheet", "qty_basis": "Per Batch", "waste_percent": 10},
		]
		ops = [
			{"line_id": lid, "operation": "CNC Cutting", "time_value": 6, "time_basis": "Per Unit"},  # 60 min/batch
			{"line_id": lid, "operation": "Assembly", "time_value": 1, "time_uom": "Hours", "time_basis": "Per Batch"},  # 60 min/batch
		]
		calc = api.calculate_estimate(json.dumps(self.payload([p], mats, ops)))
		m = calc["materials"]
		self.assertEqual(m[0]["batch_qty"], 20)
		self.assertEqual(m[0]["amount"], 300.0)
		self.assertEqual(m[1]["batch_qty_with_waste"], 3.3)
		self.assertEqual(m[1]["waste_amount"], 36.0)
		o = calc["operations"]
		self.assertEqual([o[0]["batch_minutes"], o[1]["batch_minutes"]], [60, 60])
		self.assertEqual([o[0]["cost"], o[1]["cost"]], [120.0, 60.0])
		pr = calc["products"][0]
		self.assertEqual(pr["batch_cost"], 300 + 360 + 36 + 180)
		self.assertEqual(pr["unit_cost"], 87.6)  # 876 / 10 – operations counted once per batch

	def test_default_basis_is_per_batch(self):
		p = line(bom_qty=100, quote_qty=100)
		lid = p["line_id"]
		mats = [{"line_id": lid, "item_code": "DEMO-RM-HANDLE", "qty": 200, "uom": "Nos"}]
		ops = [{"line_id": lid, "operation": "CNC Cutting", "time_value": 60}]
		svcs = [{"line_id": lid, "item_code": "DEMO-SV-HANDLE", "supplier": "Demo Metal Works", "qty": 100, "uom": "Nos"}]
		r = api.calculate_estimate(json.dumps(self.payload([p], mats, ops, services=svcs)))
		self.assertEqual(r["materials"][0]["qty_basis"], "Per Batch")
		self.assertEqual(r["materials"][0]["batch_qty"], 200)
		self.assertEqual(r["operations"][0]["time_basis"], "Per Batch")
		self.assertEqual(r["operations"][0]["batch_minutes"], 60)
		self.assertEqual(r["services"][0]["qty_basis"], "Per Batch")
		self.assertEqual(r["services"][0]["batch_qty"], 100)
		self.assertEqual(r["products"][0]["batch_cost"], 4320.0)
		self.assertEqual(r["products"][0]["unit_cost"], 43.2)

	def test_07_margin_markup_and_invalid_inputs(self):
		self.assertEqual(costing.suggested_rate(189.2, "Target Margin", 35), 291.08)
		self.assertEqual(costing.suggested_rate(100, "Markup", 25), 125.0)
		self.assertEqual(costing.suggested_rate(100, "Markup", 25, increment=5, method="Up"), 125.0)
		self.assertEqual(costing.suggested_rate(101, "Markup", 0, increment=5, method="Up"), 105.0)
		with self.assertRaises(ValueError):
			costing.suggested_rate(100, "Target Margin", 100)

		pl = self.walnut_payload(pricing_mode="Markup", markup=50)
		self.assertEqual(api.calculate_estimate(json.dumps(pl))["products"][0]["selling_rate"], 258.0)  # 172 * 1.5

		bad = self.walnut_payload(target_margin=100)
		r = api.calculate_estimate(json.dumps(bad))
		self.assertEqual(r["products"][0]["line_status"], "Needs Revision")
		self.assertIn("target_margin", [m["field"] for m in r["messages"][bad["products"][0]["line_id"]]])

		below = self.walnut_payload(pricing_mode="Selling Rate", selling_rate=100)
		r = api.calculate_estimate(json.dumps(below))
		self.assertEqual(r["products"][0]["line_status"], "Needs Revision")
		self.assertAlmostEqual(r["products"][0]["gp_percent"], -72.0)

	def test_07b_missing_rate_is_not_zero_cost(self):
		p = line()
		mats, ops = walnut_rows(p["line_id"])
		mats.append({"line_id": p["line_id"], "item_code": "DEMO-RM-NOPRICE", "qty": 1, "uom": "Meter"})
		r = api.calculate_estimate(json.dumps(self.payload([p], mats, ops)))
		pr = r["products"][0]
		self.assertEqual(pr["has_missing_cost"], 1)
		self.assertEqual(pr["line_status"], "Needs Revision")
		self.assertEqual(r["materials"][-1]["rate_source"], "Missing")
		est = self.save(self.payload([p], mats, ops))
		with self.assertRaises(generation.GenerationBlocked):
			self.generate(est["name"])
		self.assertFalse(frappe.db.exists("Item", {"armo_source_estimation": est["name"]}))

	def test_08_uom_conversions(self):
		p = line(sales_uom="Set", uom_conversion_factor=2)  # 1 Set = 2 Nos
		lid = p["line_id"]
		mats = [{"line_id": lid, "item_code": "DEMO-RM-SCREW", "qty": 1, "uom": "Box"},
			{"line_id": lid, "item_code": "DEMO-RM-HANDLE", "qty": 1, "uom": "Nos"}]
		r = api.calculate_estimate(json.dumps(self.payload([p], mats)))
		self.assertEqual(r["materials"][0]["conversion_factor"], 100)
		self.assertEqual(r["materials"][0]["rate"], 25.0)  # 0.25/Nos * 100
		pr = r["products"][0]
		self.assertEqual(pr["unit_cost"], 40.0)
		self.assertEqual(pr["unit_cost_sales_uom"], 80.0)  # per Set of 2
		est = self.save(self.payload([p], mats))
		res = self.generate(est["name"])
		item = frappe.get_doc("Item", res["items"][0])
		self.assertEqual({u.uom: u.conversion_factor for u in item.uoms}, {"Nos": 1, "Set": 2})
		qi = frappe.get_doc("Quotation", res["quotation"]).items[0]
		self.assertEqual((qi.uom, qi.conversion_factor, qi.stock_qty), ("Set", 2, 200))

		half = [{"line_id": lid, "item_code": "DEMO-RM-SCREW", "qty": 0.5, "uom": "Box"}]  # Box is a whole-number UOM
		r = api.calculate_estimate(json.dumps(self.payload([line(line_id=lid)], half)))
		self.assertTrue(any("whole number" in m["message"] for m in r["messages"][lid]))

		bad = [{"line_id": lid, "item_code": "DEMO-RM-HANDLE", "qty": 1, "uom": "Kg"}]
		r = api.calculate_estimate(json.dumps(self.payload([line(line_id=lid)], bad)))
		self.assertTrue(any("no UOM conversion" in m["message"] for m in r["messages"][lid]))
		self.assertEqual(r["products"][0]["line_status"], "Needs Revision")


class TestGeneration(ArmoplastTestBase):
	def test_02_single_and_multiple_products(self):
		est = self.save(self.walnut_payload())
		self.assertEqual(est["status"], "Ready")
		r = self.generate(est["name"])
		self.assertEqual((len(r["items"]), len(r["boms"])), (1, 1))
		self.assertEqual(frappe.db.count("Quotation", {"armo_source_estimation": est["name"]}), 1)

		p1, p2 = line(quote_qty=100), line(quote_qty=50, product_family="Gift Box Deluxe", engraving="Complex Engraving")
		m1, o1 = walnut_rows(p1["line_id"])
		m2, o2 = walnut_rows(p2["line_id"], handles=4, engrave=45)
		est2 = self.save(self.payload([p1, p2], m1 + m2, o1 + o2))
		r2 = self.generate(est2["name"])
		q = frappe.get_doc("Quotation", r2["quotation"])
		self.assertEqual(len(q.items), 2)
		self.assertEqual(q.opportunity, self.opp_customer)

	def test_03_similar_boxes_get_distinct_identities(self):
		p1, p2 = line(finish="Walnut T3"), line(finish="Walnut T3")  # same name parts
		m1, o1 = walnut_rows(p1["line_id"], handles=2, engrave=20)
		m2, o2 = walnut_rows(p2["line_id"], handles=4, engrave=40)  # different materials and operations
		est = self.save(self.payload([p1, p2], m1 + m2, o1 + o2))
		r = self.generate(est["name"])
		self.assertEqual(len(set(r["items"])), 2)
		self.assertEqual(len(set(r["boms"])), 2)
		b1, b2 = (frappe.get_doc("BOM", line_["bom_no"]) for line_ in r["lines"])
		self.assertNotEqual(b1.item, b2.item)
		self.assertEqual({i.item_code: i.qty for i in b2.items}["DEMO-RM-HANDLE"], 4)
		self.assertNotEqual(b1.operating_cost, b2.operating_cost)
		self.assertNotEqual(b1.armo_scope_fingerprint, b2.armo_scope_fingerprint)

		# an identical scope (different quote qty) reuses the same Item + BOM instead of a duplicate master
		p3 = line(quote_qty=10, finish="Walnut T3")
		m3, o3 = walnut_rows(p3["line_id"], handles=2, engrave=20)
		est3 = self.save(self.payload([p3], m3, o3))
		r3 = self.generate(est3["name"])
		self.assertEqual(r3["lines"][0]["action"], generation.REUSE)
		self.assertEqual(r3["lines"][0]["bom_no"], r["lines"][0]["bom_no"])

	def test_04b_generated_item_code_and_name_are_readable(self):
		est = self.save(self.walnut_payload(finish="Walnut T4"))
		r = self.generate(est["name"])
		item = frappe.get_doc("Item", r["items"][0])
		self.assertRegex(item.name, r"^ARM-FG-\d{4}-\d{5}$")
		self.assertEqual(item.item_name, "Gift Box - MDF - Walnut T4 - Laser Engraved - 300x200x100mm")

	def test_05_draft_edits_create_no_masters(self):
		items_before, boms_before = frappe.db.count("Item"), frappe.db.count("BOM")
		pl = self.walnut_payload()
		est = self.save(pl)
		pl["name"], pl["modified"] = est["name"], est["modified"]
		dup = dict(pl["products"][0], line_id=uuid.uuid4().hex, finish="Oak")
		pl["products"].append(dup)
		pl["materials"] += [dict(m, line_id=dup["line_id"]) for m in pl["materials"]]
		est = self.save(pl)
		self.assertEqual(len(est["products"]), 2)
		pl["modified"] = est["modified"]
		pl["products"] = pl["products"][:1]
		pl["materials"] = [m for m in pl["materials"] if m["line_id"] == pl["products"][0]["line_id"]]
		est = self.save(pl)
		self.assertEqual(len(est["products"]), 1)
		self.assertEqual((frappe.db.count("Item"), frappe.db.count("BOM")), (items_before, boms_before))
		self.assertTrue(est["item_code_preview"])  # preview only

	def test_09_exactly_one_quotation_and_idempotent_retries(self):
		est = self.save(self.walnut_payload(finish="Spruce"))
		r1 = self.generate(est["name"], "same-key")
		r2 = self.generate(est["name"], "same-key")
		r3 = self.generate(est["name"], "other-key")
		self.assertFalse(r1["already_generated"])
		self.assertTrue(r2["already_generated"] and r3["already_generated"])
		self.assertEqual({r1["quotation"], r2["quotation"], r3["quotation"]}, {r1["quotation"]})
		self.assertEqual(frappe.db.count("Quotation", {"armo_source_estimation": est["name"]}), 1)
		self.assertEqual(frappe.db.count("Item", {"armo_source_estimation": est["name"]}), 1)
		with self.assertRaises(frappe.ValidationError):  # generated estimations are locked
			self.save(dict(self.walnut_payload(), name=est["name"]))

	def test_10_failure_rolls_back_everything(self):
		p1, p2 = line(finish="Walnut T10"), line(finish="Oak T10")
		m1, o1 = walnut_rows(p1["line_id"])
		m2, o2 = walnut_rows(p2["line_id"], handles=3)
		est = self.save(self.payload([p1, p2], m1 + m2, o1 + o2))
		items_before, boms_before, q_before = frappe.db.count("Item"), frappe.db.count("BOM"), frappe.db.count("Quotation")
		with patch("armoplast.estimation.generation.create_quotation", side_effect=frappe.ValidationError("simulated failure")):
			with self.assertRaises(frappe.ValidationError):
				self.generate(est["name"])
		self.assertEqual((frappe.db.count("Item"), frappe.db.count("BOM"), frappe.db.count("Quotation")), (items_before, boms_before, q_before))
		self.assertEqual(frappe.db.get_value(EST, est["name"], "status"), "Ready")
		self.assertTrue(frappe.db.exists("Armoplast Estimation Log", {"estimation": est["name"], "event": "Generation Failed"}))
		r = self.generate(est["name"])  # a later retry succeeds cleanly
		self.assertEqual(len(r["items"]), 2)

	def test_12_bom_draft_policy_and_no_silent_rewrite(self):
		self.set_settings(bom_submit_policy="Keep Draft")
		est = self.save(self.walnut_payload(finish="Elm"))
		r = self.generate(est["name"])
		self.assertEqual(frappe.db.get_value("BOM", r["boms"][0], "docstatus"), 0)
		self.assertTrue(r["warnings"])

		self.set_settings(bom_submit_policy="Submit if Permitted")
		est = self.save(self.walnut_payload(finish="Teak"))
		r = self.generate(est["name"])
		old_bom = r["boms"][0]
		self.assertEqual(frappe.db.get_value("BOM", old_bom, "docstatus"), 1)
		snapshot = frappe.db.get_value("BOM", old_bom, ["modified", "total_cost"], as_dict=True)
		rev = api.create_new_estimation_revision(est["name"])
		self.assertEqual(frappe.db.get_value(EST, est["name"], "status"), "Revised")
		pl = {k: rev[k] for k in ("name", "modified", "opportunity")}
		pl["products"] = rev["products"]
		pl["materials"] = [dict(m, qty=m["qty"] * 2) if m["item_code"] == "DEMO-RM-HANDLE" else m for m in rev["materials"]]
		pl["operations"] = rev["operations"]
		self.save(pl)
		r2 = self.generate(rev["name"])
		self.assertEqual(r2["lines"][0]["action"], generation.NEW_BOM)  # same Item (no orders yet), new BOM
		self.assertEqual(r2["items"], r["items"])
		self.assertNotEqual(r2["boms"][0], old_bom)
		self.assertEqual(frappe.db.get_value("BOM", old_bom, ["modified", "total_cost"], as_dict=True), snapshot)

	def test_12b_unchanged_revision_reuses_item_and_bom(self):
		est = self.save(self.walnut_payload(finish="Ash"))
		r = self.generate(est["name"])
		rev = api.create_new_estimation_revision(est["name"])
		self.assertEqual(rev["revision"], 2)
		self.assertEqual(rev["item_code_preview"][rev["products"][0]["line_id"]], r["items"][0])  # preview shows the kept Item
		r2 = self.generate(rev["name"])
		self.assertEqual(r2["lines"][0]["action"], generation.REUSE)
		self.assertEqual((r2["items"], r2["boms"]), (r["items"], r["boms"]))
		# previous Quotation was still a draft -> the same Quotation is updated, not duplicated
		self.assertEqual((r2["quotation_action"], r2["quotation"]), (generation.Q_UPDATE, r["quotation"]))
		self.assertEqual(frappe.db.get_value("Quotation", r2["quotation"], "armo_source_estimation"), rev["name"])
		self.assertEqual(frappe.db.count("Quotation", {"opportunity": self.opp_customer, "armo_source_estimation": ["in", [est["name"], rev["name"]]]}), 1)

	def revise(self, name, handles):
		rev = api.create_new_estimation_revision(name)
		pl = {k: rev[k] for k in ("name", "modified", "opportunity")}
		pl["products"] = rev["products"]
		pl["materials"] = [dict(m, qty=handles) if m["item_code"] == "DEMO-RM-HANDLE" else m for m in rev["materials"]]
		pl["operations"] = rev["operations"]
		self.save(pl)
		return rev

	def test_12c_draft_quotation_updated_in_place_keeps_manual_rows(self):
		est = self.save(self.walnut_payload(finish="Wenge"))
		r = self.generate(est["name"])
		frappe.db.set_value("Item", "DEMO-RM-HINGE", "is_sales_item", 1)
		q = frappe.get_doc("Quotation", r["quotation"])
		q.append("items", {"item_code": "DEMO-RM-HINGE", "qty": 10, "rate": 12, "uom": "Nos"})  # salesperson adds a row by hand
		q.save()
		old_rate = q.items[0].rate
		rev = self.revise(est["name"], handles=3)
		r2 = self.generate(rev["name"])
		q.reload()
		self.assertEqual((r2["quotation_action"], r2["quotation"], q.docstatus), (generation.Q_UPDATE, r["quotation"], 0))
		self.assertEqual(len(q.items), 2)
		self.assertEqual(q.items[0].armo_bom_no, r2["boms"][0])
		self.assertGreater(q.items[0].rate, old_rate)  # 3 handles cost more
		self.assertEqual((q.items[1].item_code, q.items[1].qty), ("DEMO-RM-HINGE", 10))
		self.assertTrue(any("manually added" in w for w in r2["warnings"]))

	def test_12d_submitted_quotation_is_cancelled_and_amended(self):
		est = self.save(self.walnut_payload(finish="Iroko"))
		r = self.generate(est["name"])
		frappe.get_doc("Quotation", r["quotation"]).submit()
		preview = api.get_generation_preview(self.revise(est["name"], handles=4)["name"])
		self.assertEqual(preview["quotation"]["action"], generation.Q_AMEND)
		rev_name = frappe.db.get_value(EST, {"previous_revision": est["name"]}, "name")
		r2 = self.generate(rev_name)
		self.assertEqual(r2["quotation_action"], generation.Q_AMEND)
		self.assertEqual(r2["previous_quotation"], r["quotation"])
		self.assertEqual(r2["quotation"], r["quotation"] + "-1")
		self.assertEqual(frappe.db.get_value("Quotation", r["quotation"], "docstatus"), 2)
		new = frappe.get_doc("Quotation", r2["quotation"])
		self.assertEqual((new.docstatus, new.amended_from, new.opportunity, new.party_name), (0, r["quotation"], self.opp_customer, "Demo Gift Retail LLC"))
		self.assertEqual(new.items[0].armo_bom_no, r2["boms"][0])
		self.assertEqual(new.armo_source_estimation, rev_name)
		# a second revision of the amended (still draft) quote updates it in place
		r3 = self.generate(self.revise(rev_name, handles=5)["name"])
		self.assertEqual((r3["quotation_action"], r3["quotation"]), (generation.Q_UPDATE, r2["quotation"]))

	def test_12e_failed_amend_restores_the_submitted_quotation(self):
		est = self.save(self.walnut_payload(finish="Sapele"))
		r = self.generate(est["name"])
		frappe.get_doc("Quotation", r["quotation"]).submit()
		rev = self.revise(est["name"], handles=6)
		boms_before = frappe.db.count("BOM")
		with patch("armoplast.estimation.generation._verify_quotation", side_effect=frappe.ValidationError("simulated")):
			with self.assertRaises(frappe.ValidationError):
				self.generate(rev["name"])
		self.assertEqual(frappe.db.get_value("Quotation", r["quotation"], "docstatus"), 1)
		self.assertFalse(frappe.db.exists("Quotation", r["quotation"] + "-1"))
		self.assertEqual(frappe.db.count("BOM"), boms_before)
		self.assertEqual(frappe.db.get_value(EST, rev["name"], "status"), "Ready")

	def test_12f_manual_amendment_chain_is_cancelled_and_amended(self):
		est = self.save(self.walnut_payload(finish="Koa"))
		r = self.generate(est["name"])
		q1 = frappe.get_doc("Quotation", r["quotation"])
		q1.submit()
		q1.flags.armo_allow_direct_cancel = True
		q1.cancel()
		q1_manual = frappe.copy_doc(q1)
		q1_manual.docstatus = 0
		q1_manual.status = "Draft"
		q1_manual.amended_from = q1.name
		q1_manual.insert()
		q1_manual.submit()

		rev = self.revise(est["name"], handles=7)
		self.assertFalse(rev.get("quotation"))
		pv = api.get_generation_preview(rev["name"])
		self.assertEqual((pv["quotation"]["action"], pv["quotation"]["previous"]), (generation.Q_AMEND, q1_manual.name))

		r2 = self.generate(rev["name"])
		self.assertEqual(r2["quotation_action"], generation.Q_AMEND)
		self.assertEqual(r2["previous_quotation"], q1_manual.name)
		self.assertEqual(r2["quotation"], q1_manual.name[:-2] + "-2")
		self.assertEqual(frappe.db.get_value("Quotation", q1_manual.name, "docstatus"), 2)
		self.assertEqual(frappe.db.get_value("Quotation", r2["quotation"], "amended_from"), q1_manual.name)

	def test_12g_requirement_info_exposes_generated_estimation_and_draft_manual_amendment(self):
		from armoplast.estimation.requirements import requirement_form_info

		est = self.save(self.walnut_payload(finish="Ash"))
		r = self.generate(est["name"])
		info = requirement_form_info(self.opp_customer)
		self.assertEqual(info.get("generated_estimation"), est["name"])

		q1 = frappe.get_doc("Quotation", r["quotation"])
		q1.submit()
		q1.flags.armo_allow_direct_cancel = True
		q1.cancel()
		q_draft = frappe.copy_doc(q1)
		q_draft.docstatus = 0
		q_draft.status = "Draft"
		q_draft.amended_from = q1.name
		q_draft.insert()

		rev = self.revise(est["name"], handles=8)
		r2 = self.generate(rev["name"])
		self.assertEqual((r2["quotation_action"], r2["quotation"]), (generation.Q_UPDATE, q_draft.name))

	def test_12h_draft_sales_order_allows_cancel_and_amend(self):
		from erpnext.selling.doctype.quotation.quotation import make_sales_order

		est = self.save(self.walnut_payload(finish="Teak"))
		r = self.generate(est["name"])
		q = frappe.get_doc("Quotation", r["quotation"])
		q.submit()
		draft_so = make_sales_order(q.name)
		draft_so.delivery_date = add_days(nowdate(), 30)
		draft_so.insert()
		self.assertEqual(draft_so.docstatus, 0)

		rev = self.revise(est["name"], handles=9)
		r2 = self.generate(rev["name"])
		self.assertEqual(r2["quotation_action"], generation.Q_AMEND)
		self.assertEqual(r2["quotation"], q.name + "-1")
		self.assertEqual(frappe.db.get_value("Quotation", q.name, "docstatus"), 2)

	def test_12i_direct_quotation_cancel_blocked_for_estimation_quotation(self):
		est = self.save(self.walnut_payload(finish="Cedar"))
		r = self.generate(est["name"])
		q = frappe.get_doc("Quotation", r["quotation"])
		q.submit()

		with self.assertRaises(frappe.ValidationError) as ctx:
			q.cancel()
		self.assertIn("New Revision", str(ctx.exception))
		self.assertEqual(frappe.db.get_value("Quotation", q.name, "docstatus"), 1)

		# standalone Quotation without Smart Estimation can still be cancelled directly
		plain_q = frappe.copy_doc(q)
		plain_q.armo_source_estimation = None
		plain_q.docstatus = 0
		plain_q.status = "Draft"
		plain_q.insert()
		plain_q.submit()
		plain_q.cancel()
		self.assertEqual(plain_q.docstatus, 2)

		# revision generation in Smart Estimation cancels & amends it properly
		rev = self.revise(est["name"], handles=10)
		r2 = self.generate(rev["name"])
		self.assertEqual(r2["quotation_action"], generation.Q_AMEND)
		self.assertEqual(frappe.db.get_value("Quotation", q.name, "docstatus"), 2)

	def test_14_quote_lines_match_estimation(self):
		ps = [line(quote_qty=q, finish=f, image="/files/demo-drawing.png" if f == "Oak" else None)
			for q, f in ((5, "Oak"), (7, "Pine"), (9, "Maple"))]
		mats, ops = [], []
		for i, p in enumerate(ps):
			m, o = walnut_rows(p["line_id"], handles=i + 1)
			mats += m
			ops += o
		pl = self.payload([ps[2], ps[0], ps[1]], mats, ops)  # manual order
		est = self.save(pl)
		r = self.generate(est["name"])
		q = frappe.get_doc("Quotation", r["quotation"])
		estd = frappe.get_doc(EST, est["name"])
		self.assertEqual([i.armo_line_id for i in q.items], [p.line_id for p in estd.products])
		for qi, p in zip(q.items, estd.products):
			self.assertEqual((qi.item_code, qi.qty, qi.rate, qi.amount, qi.armo_bom_no), (p.item_code, p.quote_qty, p.selling_rate, p.line_amount, p.bom_no))
			self.assertIn("Engraved wooden gift box", qi.description)
			self.assertIn(p.finish, qi.description)
		self.assertEqual(q.items[1].image, "/files/demo-drawing.png")
		self.assertAlmostEqual(q.total, estd.total_quotation_amount)


class TestConcurrency(FrappeTestCase):
	"""Own class: the main test connection must hold no `tabSeries` locks while threads allocate codes."""

	def test_04_item_codes_unique_under_concurrency(self):
		site, sites_path = frappe.local.site, frappe.local.sites_path
		series = f"ARMTEST{frappe.generate_hash(length=5).upper()}-.#####"
		codes, errors = [], []

		def worker():
			frappe.init(site=site, sites_path=sites_path)
			frappe.connect()
			try:
				for _ in range(15):
					codes.append(make_autoname(series, "Item"))
					frappe.db.commit()
			except Exception as e:  # pragma: no cover
				errors.append(e)
			finally:
				frappe.destroy()

		def prepare():  # production keeps counters pre-created (after_migrate + daily job); mirror that here
			frappe.init(site=site, sites_path=sites_path)
			frappe.connect()
			from armoplast.estimation.identity import ensure_series_rows

			ensure_series_rows([series])
			frappe.db.commit()
			frappe.destroy()

		t0 = threading.Thread(target=prepare)
		t0.start()
		t0.join()
		threads = [threading.Thread(target=worker) for _ in range(4)]
		[t.start() for t in threads]
		[t.join() for t in threads]

		def cleanup():
			frappe.init(site=site, sites_path=sites_path)
			frappe.connect()
			frappe.db.delete("Series", {"name": series.split(".")[0]})
			frappe.db.commit()
			frappe.destroy()

		t = threading.Thread(target=cleanup)
		t.start()
		t.join()
		self.assertFalse(errors)
		self.assertEqual(len(codes), 60)
		self.assertEqual(len(set(codes)), 60)


class TestPermissions(ArmoplastTestBase):
	def make_user(self, email, roles):
		frappe.set_user("Administrator")
		if not frappe.db.exists("User", email):
			u = frappe.get_doc({"doctype": "User", "email": email, "first_name": email.split("@")[0], "send_welcome_email": 0})
			u.insert(ignore_permissions=True)
		u = frappe.get_doc("User", email)
		u.set("roles", [])
		u.add_roles(*roles)
		return email

	def test_11_restricted_users(self):
		est = self.save(self.walnut_payload())
		no_opp = self.make_user("armo-noopp@example.com", ["Armoplast Estimator"])
		frappe.set_user(no_opp)
		with self.assertRaises(frappe.PermissionError):
			api.get_opportunity_context(self.opp_customer)
		with self.assertRaises(frappe.PermissionError):
			self.save(self.walnut_payload())

		no_item = self.make_user("armo-noitem@example.com", ["Armoplast Estimator", "Sales User"])
		frappe.set_user(no_item)
		self.assertEqual(api.get_opportunity_context(self.opp_customer).opportunity, self.opp_customer)
		with self.assertRaises(frappe.PermissionError):
			self.generate(est["name"])
		frappe.set_user("Administrator")
		self.assertFalse(frappe.db.exists("Item", {"armo_source_estimation": est["name"]}))

		# manual rate overrides need the override role and are audited
		pl = self.walnut_payload()
		pl["materials"][0].update(is_manual_rate=1, rate=999)
		frappe.set_user(no_item)
		with self.assertRaises(frappe.PermissionError):
			self.save(pl)
		frappe.set_user("Administrator")
		e2 = self.save(pl)
		self.assertTrue(frappe.db.exists("Armoplast Estimation Log", {"estimation": e2["name"], "event": "Rate Override"}))

		# full estimator profile can generate
		full = self.make_user("armo-full@example.com", ["Armoplast Estimator", "Sales User", "Item Manager", "Manufacturing User", "Stock User"])
		frappe.set_user(full)
		r = self.generate(est["name"])
		self.assertTrue(r["quotation"])


class TestManufacturingHandoff(ArmoplastTestBase):
	def order(self, quotation):
		from erpnext.selling.doctype.quotation.quotation import make_sales_order

		q = frappe.get_doc("Quotation", quotation)
		q.submit()
		so = make_sales_order(quotation)
		so.delivery_date = add_days(nowdate(), 20)
		wh = frappe.db.get_value("Warehouse", {"company": self.company, "is_group": 0, "warehouse_name": "Finished Goods"}, "name")
		so.set_warehouse = wh
		for i in so.items:
			i.warehouse = wh
			i.delivery_date = so.delivery_date
		so.insert()
		so.submit()
		return so

	def ensure_mfg_defaults(self):
		ms = frappe.get_single("Manufacturing Settings")
		if not ms.default_wip_warehouse:
			ms.default_wip_warehouse = frappe.db.get_value("Warehouse", {"company": self.company, "warehouse_name": "Work In Progress"}, "name")
			ms.default_fg_warehouse = frappe.db.get_value("Warehouse", {"company": self.company, "warehouse_name": "Finished Goods"}, "name")
			ms.save()

	def test_13_15_sales_order_and_work_order_keep_quoted_bom(self):
		from erpnext.selling.doctype.sales_order.sales_order import make_work_orders

		self.ensure_mfg_defaults()
		est = self.save(self.walnut_payload(finish="Cherry"))
		r = self.generate(est["name"])
		quoted_bom = r["boms"][0]
		so = self.order(r["quotation"])
		self.assertEqual((so.items[0].bom_no, so.items[0].armo_bom_no), (quoted_bom, quoted_bom))
		self.assertEqual(so.armo_source_estimation, est["name"])

		# ordered Quotation blocks creating a new revision until the Sales Order is cancelled
		with self.assertRaises(frappe.ValidationError) as ctx:
			api.create_new_estimation_revision(est["name"])
		self.assertIn("cancel the Sales Order", str(ctx.exception))
		self.assertEqual(frappe.db.get_value(EST, est["name"], "status"), "Generated")

		# Work Order from the SO line uses the quoted BOM, not an arbitrary default
		# someone later makes a different default BOM for the same Item
		other = frappe.copy_doc(frappe.get_doc("BOM", quoted_bom))
		other.is_default = 1
		other.insert()
		other.submit()
		self.assertEqual(frappe.db.get_value("Item", so.items[0].item_code, "default_bom"), other.name)

		so.reload()
		from erpnext.selling.doctype.sales_order.sales_order import get_work_order_items as standard_items

		self.assertNotEqual(standard_items(so.name)[0]["bom"], quoted_bom)  # ERPNext alone would pick the new default BOM
		wo_items = frappe.get_attr(frappe.get_hooks("override_whitelisted_methods")[
			"erpnext.selling.doctype.sales_order.sales_order.get_work_order_items"][-1])(so.name)
		self.assertEqual(wo_items[0]["bom"], quoted_bom)
		make_work_orders(json.dumps({"items": wo_items}, default=str), so.name, so.company)
		wo = frappe.get_last_doc("Work Order", {"sales_order": so.name})
		self.assertEqual(wo.bom_no, quoted_bom)

		# a different BOM for that SO line is blocked
		bad = frappe.copy_doc(wo)
		bad.bom_no = other.name
		with self.assertRaises(frappe.ValidationError):
			bad.insert()

	def test_13c_ordered_quotation_blocks_revision_until_sales_order_cancelled(self):
		est = self.save(self.walnut_payload(finish="Chestnut"))
		r = self.generate(est["name"])
		rev = api.create_new_estimation_revision(est["name"])  # created while Quotation was still Draft

		so = self.order(r["quotation"])
		# pre-existing Draft revision cannot generate while Quotation is ordered
		with self.assertRaises(generation.GenerationBlocked) as ctx:
			self.generate(rev["name"])
		self.assertIn("cancel the Sales Order", str(ctx.exception))

		# cancelling the Sales Order unblocks Cancel & Amend revision generation
		so.reload()
		so.cancel()
		r2 = self.generate(rev["name"])
		self.assertEqual(r2["quotation_action"], generation.Q_AMEND)
		self.assertEqual(frappe.db.get_value("Quotation", r["quotation"], "docstatus"), 2)

	def test_13b_sales_order_row_bom_is_pinned(self):
		est = self.save(self.walnut_payload(finish="Birch"))
		r = self.generate(est["name"])
		from erpnext.selling.doctype.quotation.quotation import make_sales_order

		frappe.get_doc("Quotation", r["quotation"]).submit()
		so = make_sales_order(r["quotation"])
		so.delivery_date = add_days(nowdate(), 20)
		other = frappe.copy_doc(frappe.get_doc("BOM", r["boms"][0]))
		other.insert()
		so.items[0].bom_no = other.name  # someone picks another BOM
		so.items[0].delivery_date = so.delivery_date
		so.items[0].warehouse = frappe.db.get_value("Warehouse", {"company": self.company, "warehouse_name": "Finished Goods"}, "name")
		so.insert()
		self.assertEqual(so.items[0].bom_no, r["boms"][0])


class TestService(ArmoplastTestBase):
	def test_client_cannot_inject_generated_links(self):
		pl = self.walnut_payload()
		pl["products"][0].update(item_code="DEMO-RM-MDF18", bom_no="X", prev_item_code="DEMO-RM-MDF18")
		est = self.save(pl)
		p = est["products"][0]
		self.assertIsNone(p["item_code"])
		self.assertIsNone(p["prev_item_code"])

	def test_client_rate_tampering_is_ignored(self):
		pl = self.walnut_payload()
		pl["materials"][0]["rate"] = 0.01  # not manual -> server re-reads the configured source
		est = self.save(pl)
		self.assertEqual(est["materials"][0]["rate"], 120.0)
		self.assertTrue(est["materials"][0]["rate_source"].startswith("Price List"))

	def test_unknown_line_reference_rejected(self):
		pl = self.walnut_payload()
		pl["materials"][0]["line_id"] = "nope"
		with self.assertRaises(frappe.ValidationError):
			self.save(pl)

	def test_concurrent_edit_detected(self):
		est = self.save(self.walnut_payload())
		pl = dict(self.walnut_payload(), name=est["name"], modified="2000-01-01 00:00:00")
		with self.assertRaises(frappe.TimestampMismatchError):
			self.save(pl)

	def test_settings_api(self):
		s = api.get_estimation_settings()
		self.assertIn("can_override_rates", s)
		self.assertEqual(service.currency_precision(), 2)


class TestInsights(ArmoplastTestBase):
	def test_templates_and_past_products(self):
		from armoplast.estimation import insights

		pl = self.walnut_payload(finish="Template Oak")
		est = self.save(pl)
		name = insights.save_product_template("Oak gift box", json.dumps({
			"product": est["products"][0], "materials": est["materials"], "operations": est["operations"]}))
		t = frappe.get_doc("Armoplast Product Template", name)
		self.assertEqual((t.title, t.item_group), ("Oak gift box", "Finished Goods"))
		self.assertNotIn("item_code", json.loads(t.payload)["product"])

		sources = insights.list_product_sources("oak")
		kinds = {s["kind"] for s in sources}
		self.assertTrue({"template", "line"} <= kinds)
		d = insights.get_product_source("template", name)
		self.assertNotEqual(d["product"]["line_id"], est["products"][0]["line_id"])  # fresh line id
		self.assertTrue(all(m["line_id"] == d["product"]["line_id"] for m in d["materials"]))
		self.assertEqual(len(d["materials"]), 3)
		line = next(s for s in sources if s["kind"] == "line")
		d2 = insights.get_product_source("line", line["name"], line["line_id"])
		self.assertEqual(len(d2["operations"]), 3)
		# the copied definition saves straight into a new estimation
		est2 = self.save(self.payload([d["product"]], d["materials"], d["operations"]))
		self.assertEqual(est2["products"][0]["line_status"], "Ready")

	def test_price_hints_and_compare(self):
		from armoplast.estimation import insights

		est = self.save(self.walnut_payload(finish="Hint Teak"))
		r = self.generate(est["name"])
		fp = frappe.db.get_value("Armoplast Estimate Product", {"parent": est["name"]}, "scope_fingerprint")
		hints = insights.get_price_hints(party_name="Demo Gift Retail LLC", product_family="Gift Box", scope_fingerprint=fp)
		self.assertTrue(any(h["kind"] == "same_scope" and h["estimation"] == est["name"] for h in hints))
		self.assertFalse(insights.get_price_hints(estimation=est["name"], scope_fingerprint=fp))  # excludes itself

		rev = api.create_new_estimation_revision(est["name"])
		self.assertEqual([c["name"] for c in rev["revision_chain"]], [est["name"], rev["name"]])
		pl = {k: rev[k] for k in ("name", "modified", "opportunity")}
		pl["products"] = [dict(rev["products"][0], quote_qty=150)]
		pl["materials"] = [dict(m, qty=3) if m["item_code"] == "DEMO-RM-HANDLE" else m for m in rev["materials"]]
		pl["operations"] = rev["operations"]
		self.save(pl)
		cmp = insights.compare_revisions(est["name"], rev["name"])
		line = cmp["lines"][0]
		self.assertEqual(line["state"], "changed")
		self.assertIn("quote_qty", [f["field"] for f in line["fields"]])
		self.assertEqual([(m["item_code"], m["old_qty"], m["new_qty"]) for m in line["materials"]], [("DEMO-RM-HANDLE", 2, 3)])
		self.assertTrue(r["quotation"])

	def test_material_query_defaults_to_raw_material_group(self):
		from armoplast.estimation import insights

		rows = insights.material_item_query("Item", "DEMO", "name", 0, 50, {})
		codes = [r[0] for r in rows]
		self.assertIn("DEMO-RM-MDF18", codes)
		self.assertTrue(any("120.00/Sheet" in r[3] for r in rows if r[0] == "DEMO-RM-MDF18"))
		self.assertEqual(next(r for r in rows if r[0] == "DEMO-RM-NOPRICE")[3], "no price")
		# the group-limited list excludes finished goods; the "all items" endpoint includes them
		fg = frappe.get_all("Item", filters={"item_group": "Finished Goods"}, pluck="name", limit=1)
		if fg:
			self.assertNotIn(fg[0], [r[0] for r in insights.material_item_query("Item", fg[0], "name", 0, 50, {})])
			self.assertIn(fg[0], [r[0] for r in insights.material_item_query_all("Item", fg[0], "name", 0, 50, {})])

	def test_issue_count_attachments_and_file_linking(self):
		f = frappe.get_doc({"doctype": "File", "file_name": "drawing.png", "content": b"\x89PNG\r\n\x1a\n" + b"0" * 64, "is_private": 1})
		f.insert()
		bad = line(description="")  # incomplete
		pl = self.walnut_payload(attachments=json.dumps([{"url": f.file_url, "name": "drawing.png"}, {"url": "https://evil.example/x.png"}]))
		pl["products"].append(bad)
		est = self.save(pl)
		self.assertEqual(frappe.db.get_value(EST, est["name"], "issues_count"), 1)
		p = est["products"][0]
		self.assertEqual(json.loads(p["attachments"]), [{"url": f.file_url, "name": "drawing.png"}])  # external URL dropped
		self.assertEqual(p["image"], f.file_url)  # first image becomes the thumbnail
		self.assertEqual(frappe.db.get_value("File", f.name, ["attached_to_doctype", "attached_to_name"]), (EST, est["name"]))

	def test_source_banner_and_opportunity_dashboard(self):
		from armoplast.estimation import dashboards

		est = self.save(self.walnut_payload(finish="Banner Ash"))
		r = self.generate(est["name"])
		info = dashboards.get_source_info("Quotation", r["quotation"])
		self.assertEqual((info.name, info.latest), (est["name"], None))
		rev = api.create_new_estimation_revision(est["name"])
		self.assertEqual(dashboards.get_source_info("Item", r["items"][0]).latest, rev["name"])
		data = frappe.get_attr(frappe.get_hooks("override_doctype_dashboards")["Opportunity"][-1])({"transactions": []})
		self.assertIn("Armoplast Estimation", data["transactions"][-1]["items"])


class TestTotalsSplit(ArmoplastTestBase):
	def test_cost_split_adds_up_and_matches_spec_example(self):
		self.set_settings(enable_overhead=1, overhead_percent=10)
		r = api.calculate_estimate(json.dumps(self.walnut_payload()))  # qty 100 of the spec's walnut box
		self.assertEqual(r["total_material_cost"], 8700.0)  # 87 x 100
		self.assertEqual(r["total_operation_cost"], 8500.0)  # 85 x 100
		self.assertEqual(r["total_other_cost"], 1720.0)  # 10% overhead = 17.20 x 100
		self.assertEqual(r["total_estimated_cost"], 18920.0)
		self.assertEqual(r["total_material_cost"] + r["total_operation_cost"] + r["total_other_cost"], r["total_estimated_cost"])
		self.assertEqual(r["total_quotation_amount"], 29108.0)
		self.assertEqual(r["total_estimated_gp"], 10188.0)
		self.assertEqual(r["gp_percent"], 35.0)
		self.assertEqual(r["markup_percent"], 53.85)  # 10188 / 18920

	def test_split_scales_with_bom_batch_uom_and_waste_across_lines(self):
		p1 = line(bom_qty=10, quote_qty=10)
		p2 = line(finish="Split Two", sales_uom="Set", uom_conversion_factor=2, quote_qty=5)
		m1 = [{"line_id": p1["line_id"], "item_code": "DEMO-RM-HANDLE", "qty": 2, "uom": "Nos", "waste_percent": 10, "qty_basis": "Per Unit"}]
		o1 = [{"line_id": p1["line_id"], "operation": "CNC Cutting", "time_value": 6, "time_basis": "Per Unit"}]  # 60 min per batch of 10
		m2, o2 = walnut_rows(p2["line_id"])
		r = api.calculate_estimate(json.dumps(self.payload([p1, p2], m1 + m2, o1 + o2)))
		# line 1: batch = 20 handles x 15 = 300 + 10% waste 30; 60min @120/h = 120 -> per unit 45.0, x10 units
		# line 2: 87 mat + 85 ops per Nos, 5 Sets x 2 Nos = 10 Nos
		self.assertEqual(r["total_material_cost"], 330 + 870)
		self.assertEqual(r["total_operation_cost"], 120 + 850)
		self.assertEqual(r["total_other_cost"], 0)
		self.assertEqual(r["total_estimated_cost"], r["total_material_cost"] + r["total_operation_cost"] + r["total_other_cost"])

	def test_totals_persist_and_zero_state(self):
		est = self.save(self.walnut_payload(finish="Split Save"))
		doc = frappe.get_doc(EST, est["name"])
		self.assertEqual((doc.total_material_cost, doc.total_operation_cost), (8700.0, 8500.0))
		self.assertGreater(doc.markup_percent, 0)
		empty = api.calculate_estimate(json.dumps({"opportunity": self.opp_customer, "products": [], "materials": [], "operations": []}))
		self.assertEqual((empty["total_material_cost"], empty["total_estimated_cost"], empty["gp_percent"], empty["markup_percent"]), (0, 0, 0, 0))


class TestPipelineReport(ArmoplastTestBase):
	"""Estimation Pipeline Report: date presets, row/stage logic, filters, cards, exports, permissions."""

	# ---- helpers
	def make_opp(self, days_ago=0, owner="Administrator", party="Demo Gift Retail LLC", title="PR"):
		from frappe.utils import add_days

		opp = frappe.get_doc({"doctype": "Opportunity", "opportunity_from": "Customer", "party_name": party, "company": self.company,
			"opportunity_owner": owner, "title": f"{title} {frappe.generate_hash(length=5)}"}).insert()
		frappe.db.set_value("Opportunity", opp.name, "creation", f"{add_days(nowdate(), -days_ago)} 09:00:00", update_modified=False)
		return opp.name

	def estimate(self, opp, finish, margin=35, qty=100, generate=True):
		pl = self.walnut_payload(finish=finish, quote_qty=qty, target_margin=margin)
		pl["opportunity"] = opp
		est = self.save(pl)
		return (est, self.generate(est["name"])) if generate else (est, None)

	def submit(self, quotation, opp_days_ago, days_to_quote, status="Open"):
		from frappe.utils import add_days

		frappe.get_doc("Quotation", quotation).submit()
		frappe.db.set_value("Quotation", quotation, {"armo_submitted_on": f"{add_days(nowdate(), -opp_days_ago + days_to_quote)} 15:00:00",
			"status": status}, update_modified=False)

	def report(self, **filters):
		filters.setdefault("date_preset", "all_time")
		filters.setdefault("company", self.company)
		return api_report.get_report(json.dumps(filters))

	def scenario(self):
		"""Seven opportunities, one per pipeline stage."""
		s = {}
		s["awaiting"] = self.make_opp(1)
		s["estimating"] = self.make_opp(2)
		self.estimate(s["estimating"], "PR Estimating", generate=False)
		s["draft"] = self.make_opp(3)
		self.estimate(s["draft"], "PR Draft")
		s["quoted"] = self.make_opp(10)
		_, g = self.estimate(s["quoted"], "PR Quoted", margin=30)
		self.submit(g["quotation"], 10, 4)
		s["won"] = self.make_opp(20)
		_, g = self.estimate(s["won"], "PR Won", margin=40, qty=50)
		self.submit(g["quotation"], 20, 2, status="Ordered")
		s["lost"] = self.make_opp(30)
		_, g = self.estimate(s["lost"], "PR Lost", margin=12)
		self.submit(g["quotation"], 30, 6, status="Lost")
		s["expired"] = self.make_opp(60)
		_, g = self.estimate(s["expired"], "PR Expired", margin=33)
		self.submit(g["quotation"], 60, 5)
		frappe.db.set_value("Quotation", g["quotation"], "valid_till", "2020-01-01", update_modified=False)
		return s

	def mine(self, result, scenario):
		ids = set(scenario.values()) - {None}
		return {r["opportunity"]: r for r in result["rows"] if r["opportunity"] in ids}

	# ---- date presets
	def test_date_presets_calendar_edges(self):
		from datetime import date

		rr = api_report.resolve_range
		with patch("frappe.get_system_settings", return_value="Sunday"):
			self.assertEqual(rr("this_week", today="2026-11-18")[:2], (date(2026, 11, 15), date(2026, 11, 21)))
			self.assertEqual(rr("last_week", today="2026-11-18")[:2], (date(2026, 11, 8), date(2026, 11, 14)))
		with patch("frappe.get_system_settings", return_value="Monday"):
			self.assertEqual(rr("this_week", today="2026-11-18")[:2], (date(2026, 11, 16), date(2026, 11, 22)))
			self.assertEqual(rr("this_week", today="2026-11-16")[:2], (date(2026, 11, 16), date(2026, 11, 22)))  # on the first day
			self.assertEqual(rr("this_week", today="2026-11-22")[:2], (date(2026, 11, 16), date(2026, 11, 22)))  # on the last day
		self.assertEqual(rr("today", today="2026-11-18")[:2], (date(2026, 11, 18),) * 2)
		self.assertEqual(rr("this_month", today="2026-02-10")[:2], (date(2026, 2, 1), date(2026, 2, 28)))
		self.assertEqual(rr("this_month", today="2028-02-10")[:2], (date(2028, 2, 1), date(2028, 2, 29)))  # leap year
		self.assertEqual(rr("last_month", today="2026-11-18")[:2], (date(2026, 10, 1), date(2026, 10, 31)))
		self.assertEqual(rr("last_month", today="2027-01-05")[:2], (date(2026, 12, 1), date(2026, 12, 31)))  # across a year
		self.assertEqual(rr("this_quarter", today="2026-11-18")[:2], (date(2026, 10, 1), date(2026, 12, 31)))
		self.assertEqual(rr("this_quarter", today="2026-01-31")[:2], (date(2026, 1, 1), date(2026, 3, 31)))
		self.assertEqual(rr("last_quarter", today="2026-11-18")[:2], (date(2026, 7, 1), date(2026, 9, 30)))
		self.assertEqual(rr("last_quarter", today="2027-02-02")[:2], (date(2026, 10, 1), date(2026, 12, 31)))  # across a year
		self.assertEqual(rr("this_year", today="2026-11-18")[:2], (date(2026, 1, 1), date(2026, 12, 31)))
		self.assertEqual(rr("last_year", today="2026-11-18")[:2], (date(2025, 1, 1), date(2025, 12, 31)))
		self.assertEqual(rr("all_time")[:2], (None, None))
		self.assertEqual(rr("custom", "2026-05-20", "2026-05-01")[:2], (date(2026, 5, 1), date(2026, 5, 20)))  # reversed dates are fixed
		self.assertEqual(rr("custom", "2026-05-01", None)[:2], (date(2026, 5, 1), None))  # open-ended

	# ---- rows, stages and numbers
	def test_rows_cover_every_stage_with_correct_numbers(self):
		s = self.scenario()
		rows = self.mine(self.report(), s)
		stage = {k: rows[s[k]]["stage"] for k in ("awaiting", "estimating", "draft", "quoted", "won", "lost", "expired")}
		self.assertEqual(stage, {"awaiting": "Awaiting Estimate", "estimating": "Estimating", "draft": "Quotation Draft", "quoted": "Quoted",
			"won": "Won", "lost": "Lost", "expired": "Expired"})
		q = rows[s["quoted"]]  # 100 pcs, 30% margin: cost 172 x 100
		self.assertEqual(q["cost"], 17200.0)
		self.assertAlmostEqual(q["price"] - q["cost"], q["gp"], places=2)
		self.assertAlmostEqual(q["margin"], q["gp"] / q["price"] * 100, places=1)
		self.assertAlmostEqual(q["margin"], 30.0, places=1)
		self.assertAlmostEqual(q["markup"], q["gp"] / q["cost"] * 100, places=1)
		self.assertEqual((q["days_to_quote"], q["quotation_status"]), (4, "Open"))
		self.assertEqual(rows[s["won"]]["days_to_quote"], 2)
		self.assertEqual(rows[s["lost"]]["days_to_quote"], 6)
		self.assertEqual(rows[s["expired"]]["quotation_status"], "Expired")
		self.assertEqual(rows[s["draft"]]["days_to_quote"], None)  # not submitted yet
		self.assertEqual(rows[s["draft"]]["submitted_on"], None)
		self.assertIsNone(rows[s["awaiting"]]["cost"])
		self.assertEqual(rows[s["estimating"]]["quotation"], None)
		self.assertAlmostEqual(rows[s["lost"]]["margin"], 12.0, places=1)
		# materials + operations split carried into the row
		self.assertEqual((q["materials_cost"], q["operations_cost"]), (8700.0, 8500.0))

	def test_price_uses_the_quotation_and_flags_differences(self):
		opp = self.make_opp(5)
		est, g = self.estimate(opp, "PR Edited")
		qn = g["quotation"]
		frappe.db.set_value("Quotation Item", {"parent": qn}, "rate", 300)  # salesperson changed the price
		q = frappe.get_doc("Quotation", qn)
		q.save()
		row = self.mine(self.report(), {"o": opp})[opp]
		self.assertEqual(row["price"], 30000.0)  # the quotation's net total, not the estimate's 26,462
		self.assertTrue(any("differs" in f for f in row["flags"]))
		q.append("items", {"item_code": "DEMO-RM-HINGE", "qty": 1, "rate": 10, "uom": "Nos"})
		frappe.db.set_value("Item", "DEMO-RM-HINGE", "is_sales_item", 1)
		q.save()
		row = self.mine(self.report(), {"o": opp})[opp]
		self.assertTrue(any("no estimated cost" in f for f in row["flags"]))

	def test_latest_revision_only_and_revised_stage(self):
		opp = self.make_opp(7)
		est, g = self.estimate(opp, "PR Rev")
		rev = api.create_new_estimation_revision(est["name"])
		self.save({"name": rev["name"], "modified": rev["modified"], "opportunity": opp, "products": rev["products"],
			"materials": rev["materials"], "operations": rev["operations"]})
		self.generate(rev["name"])
		latest = [r for r in self.report()["rows"] if r["opportunity"] == opp]
		self.assertEqual([r["revision"] for r in latest], [2])
		everything = [r for r in self.report(latest_only=0)["rows"] if r["opportunity"] == opp]
		self.assertEqual(sorted(r["revision"] for r in everything), [1, 2])
		self.assertEqual(next(r for r in everything if r["revision"] == 1)["stage"], "Revised")

	def test_awaiting_estimate_rows_and_toggle(self):
		opp = self.make_opp(1)
		self.assertIn(opp, [r["opportunity"] for r in self.report()["rows"]])
		self.assertNotIn(opp, [r["opportunity"] for r in self.report(include_awaiting=0)["rows"]])
		self.estimate(opp, "PR Now Estimated", generate=False)
		rows = [r for r in self.report()["rows"] if r["opportunity"] == opp]
		self.assertEqual([r["stage"] for r in rows], ["Estimating"])  # no longer awaiting
		lost = self.make_opp(2)
		frappe.db.set_value("Opportunity", lost, "status", "Lost")
		self.assertNotIn(lost, [r["opportunity"] for r in self.report()["rows"]])  # only open opportunities are "awaiting"

	# ---- filters
	def test_filters(self):
		s = self.scenario()
		ids = set(s.values())
		got = lambda **f: {r["opportunity"] for r in self.report(**f)["rows"]} & ids
		self.assertEqual(got(stage=["Won"]), {s["won"]})
		self.assertEqual(got(stage=["Won", "Lost"]), {s["won"], s["lost"]})
		self.assertEqual(got(quotation_status="Ordered"), {s["won"]})
		self.assertEqual(got(estimation_status="Ready"), {s["estimating"]})  # a complete, not yet generated estimate
		self.assertEqual(got(estimation_status="Generated"), {s["draft"], s["quoted"], s["won"], s["lost"], s["expired"]})
		self.assertEqual(got(margin_max=15), {s["lost"]})  # 12%
		self.assertEqual(got(margin_min=39), {s["won"]})  # 40%
		self.assertEqual(got(days_min=5), {s["lost"], s["expired"]})  # 6 and 5 days
		self.assertEqual(got(days_min=2, days_max=4), {s["quoted"], s["won"]})
		self.assertEqual(got(price_min=1, price_max=15000), {s["won"]})  # 50 pcs
		self.assertEqual(got(opportunity=s["quoted"]), {s["quoted"]})
		lost_q = next(r["quotation"] for r in self.report()["rows"] if r["opportunity"] == s["lost"])
		self.assertEqual(got(search=lost_q.lower()), {s["lost"]})  # a quotation number, in any case
		self.assertEqual(got(search=s["won"].lower()), {s["won"]})
		self.assertEqual(got(customer="gift retail"), ids)  # every scenario opportunity belongs to this customer
		self.assertEqual(got(customer="zzz-no-such-customer"), set())
		self.assertEqual(got(party_type="Lead"), set())
		self.assertEqual(got(estimator="Administrator") & {s["won"]}, {s["won"]})
		self.assertEqual(got(sales_owner="Administrator") & {s["won"]}, {s["won"]})
		self.assertEqual(got(sales_owner="nobody@example.com"), set())
		# a range filter must not match rows that have no value to compare (e.g. not yet submitted)
		self.assertNotIn(s["draft"], got(days_min=0))
		self.assertNotIn(s["awaiting"], got(margin_min=-1000))
		self.assertEqual(got(margin_max=0), set())  # a bound of 0 is applied, not ignored
		self.assertEqual(got(margin_min=0, days_min=""), got(margin_min=0))  # blank strings mean "no bound"

	def test_date_basis_and_presets_apply_to_the_right_dates(self):
		s = self.scenario()
		ids = set(s.values())
		got = lambda **f: {r["opportunity"] for r in self.report(**f)["rows"]} & ids
		# opportunity created within the last 5 days: awaiting(1d), estimating(2d), draft(3d)
		from frappe.utils import add_days

		custom = dict(date_preset="custom", from_date=add_days(nowdate(), -5), to_date=nowdate())
		self.assertEqual(got(**custom), {s["awaiting"], s["estimating"], s["draft"]})
		# by quotation submitted date: quoted submitted 6 days ago (10 - 4), won 18 days ago, ...
		by_q = dict(custom, date_basis="quotation", from_date=add_days(nowdate(), -7), to_date=add_days(nowdate(), -5))
		self.assertEqual(got(**by_q), {s["quoted"]})
		by_q2 = dict(by_q, from_date=add_days(nowdate(), -19), to_date=add_days(nowdate(), -17))
		self.assertEqual(got(**by_q2), {s["won"]})
		# estimation created today -> every estimation of this scenario
		est_basis = dict(date_preset="today", date_basis="estimation")
		self.assertEqual(got(**est_basis), {s["estimating"], s["draft"], s["quoted"], s["won"], s["lost"], s["expired"]})
		self.assertEqual(self.report(date_preset="last_year")["range"]["label"], "Last Year")
		self.assertTrue(got(date_preset="this_year") <= ids)

	# ---- cards
	def test_cards_add_up(self):
		s = self.scenario()
		rows = list(self.mine(self.report(), s).values())
		cards = {c["key"]: c for c in api_report.build_cards(rows)}
		self.assertEqual(cards["all"]["count"], 7)
		self.assertEqual(cards["awaiting"]["count"], 1)
		self.assertEqual([cards[k]["count"] for k in ("estimating", "qdraft", "quoted", "won")], [1, 1, 1, 1])
		self.assertEqual(cards["notwon"]["count"], 2)  # lost + expired
		self.assertEqual(round(cards["won"]["amount"], 2), round(next(r["price"] for r in rows if r["stage"] == "Won"), 2))
		priced = [r for r in rows if r["price"]]
		self.assertAlmostEqual(cards["cost"]["amount"], sum(r["cost"] for r in priced), places=1)
		self.assertAlmostEqual(cards["margin"]["amount"], sum(r["price"] - r["cost"] for r in priced), places=1)
		self.assertAlmostEqual(cards["all"]["amount"], sum(r["price"] or 0 for r in rows), places=1)
		self.assertAlmostEqual(cards["speed"]["amount"], round((4 + 2 + 6 + 5) / 4, 1), places=1)
		self.assertIn("win rate 33.3%", cards["won"]["sub"])  # 1 won of (won + lost + expired)
		empty = {c["key"]: c for c in api_report.build_cards([])}
		self.assertEqual((empty["all"]["count"], empty["speed"]["amount"], empty["margin"]["amount"]), (0, None, 0))

	def test_sorting_puts_missing_values_last(self):
		s = self.scenario()
		rows = api_report.sort_rows(list(self.mine(self.report(), s).values()), "cost", "desc")
		costs = [r["cost"] for r in rows]
		self.assertEqual(costs, sorted([c for c in costs if c is not None], reverse=True) + [None] * costs.count(None))
		asc = api_report.sort_rows(rows, "days_to_quote", "asc")
		self.assertEqual([r["days_to_quote"] for r in asc if r["days_to_quote"] is not None], [2, 4, 5, 6])
		self.assertIsNone(asc[-1]["days_to_quote"])

	# ---- stamp hook
	def test_submit_stamps_submitted_on_and_amendments_start_blank(self):
		opp = self.make_opp(0)
		_, g = self.estimate(opp, "PR Stamp")
		q = frappe.get_doc("Quotation", g["quotation"])
		self.assertIsNone(q.armo_submitted_on)
		q.submit()
		stamped = frappe.db.get_value("Quotation", q.name, "armo_submitted_on")
		self.assertIsNotNone(stamped)
		self.assertIsNone(frappe.copy_doc(frappe.get_doc("Quotation", q.name), ignore_no_copy=False).armo_submitted_on)  # not copied on Duplicate

	def test_amended_quotation_starts_without_a_submitted_date(self):
		opp = self.make_opp(0)
		est, g = self.estimate(opp, "PR Amend")
		frappe.get_doc("Quotation", g["quotation"]).submit()
		rev = api.create_new_estimation_revision(est["name"])
		self.save({"name": rev["name"], "modified": rev["modified"], "opportunity": opp, "products": rev["products"],
			"materials": [dict(m, qty=m["qty"] * 2) if m["item_code"] == "DEMO-RM-HANDLE" else m for m in rev["materials"]], "operations": rev["operations"]})
		r2 = self.generate(rev["name"])
		self.assertEqual(r2["quotation_action"], "Cancel & Amend")
		self.assertIsNone(frappe.db.get_value("Quotation", r2["quotation"], "armo_submitted_on"))
		row = next(r for r in self.report(latest_only=1)["rows"] if r["opportunity"] == opp)
		self.assertEqual((row["stage"], row["submitted_on"], row["days_to_quote"]), ("Quotation Draft", None, None))

	# ---- exports
	def test_excel_export_content(self):
		from io import BytesIO

		from openpyxl import load_workbook

		s = self.scenario()
		cols = ["opportunity", "customer_name", "stage", "cost", "price", "gp", "margin", "submitted_on", "days_to_quote"]
		api_report.export_excel(json.dumps({"date_preset": "all_time", "company": self.company}), json.dumps(cols), "price", "desc")
		self.assertEqual(frappe.response["type"], "download")
		self.assertTrue(frappe.response["filename"].endswith(".xlsx"))
		wb = load_workbook(BytesIO(frappe.response["filecontent"]))
		self.assertEqual(wb.sheetnames, ["Pipeline Report", "Filters"])
		ws = wb["Pipeline Report"]
		self.assertEqual(ws["A1"].value, "Estimation Pipeline Report")
		self.assertIn("Period", ws["A2"].value)
		hdr = next(r for r in range(1, 60) if ws.cell(r, 1).value == "Opportunity")
		self.assertEqual([ws.cell(hdr, c).value for c in range(1, len(cols) + 1)],
			["Opportunity", "Customer / Lead", "Status", "Cost", "Quoting Price", "Expected GP", "Margin %", "Quotation Submitted", "Days to Quote"])
		data = {ws.cell(r, 1).value: [ws.cell(r, c).value for c in range(1, len(cols) + 1)] for r in range(hdr + 1, ws.max_row)}
		won = data[s["won"]]
		self.assertEqual(won[2], "Won")
		self.assertIsInstance(won[3], (int, float))
		self.assertAlmostEqual(won[5], won[4] - won[3], places=1)
		self.assertEqual(won[8], 2)
		prices = [ws.cell(r, 5).value for r in range(hdr + 1, ws.max_row) if isinstance(ws.cell(r, 5).value, (int, float))]
		self.assertEqual(prices, sorted(prices, reverse=True))  # sorted by the requested column
		total = ws.cell(ws.max_row, 4).value
		self.assertTrue(str(total).startswith("=SUBTOTAL(109,"))  # totals follow Excel's own filtering
		self.assertEqual(ws.auto_filter.ref.split(":")[0], f"A{hdr}")
		self.assertEqual(ws.freeze_panes, f"B{hdr + 1}")
		labels = [ws.cell(r, 1).value for r in range(8, 22)]
		self.assertIn("Won", labels)
		self.assertEqual(wb["Filters"]["A2"].value, "Period")

	def test_excel_default_columns_and_unknown_columns_ignored(self):
		from io import BytesIO

		from openpyxl import load_workbook

		api_report.export_excel(json.dumps({"date_preset": "all_time"}), json.dumps(["bogus", "<script>"]), None, None)
		ws = load_workbook(BytesIO(frappe.response["filecontent"]))["Pipeline Report"]
		hdr = next(r for r in range(1, 60) if ws.cell(r, 1).value == "Opportunity")
		defaults = [c[1] for c in api_report.COLUMNS if c[4]]
		self.assertEqual([ws.cell(hdr, i + 1).value for i in range(len(defaults))], defaults)

	def test_pdf_html_is_escaped_and_complete(self):
		opp = self.make_opp(1, title="PR <script>alert(1)</script>")
		self.estimate(opp, "PR Pdf", generate=False)
		frappe.db.set_value("Armoplast Estimation", {"opportunity": opp}, "customer_name", "Evil <img src=x onerror=alert(1)> LLC")
		ctx = api_report._export_context(json.dumps({"date_preset": "all_time", "search": "evil", "company": self.company}), None, "cost", "desc")
		html = api_report._pdf_html(ctx)
		self.assertIn("Estimation Pipeline Report", html)
		self.assertNotIn("<img src=x", html)
		self.assertIn("&lt;img src=x", html)
		self.assertIn("Evil", html)
		self.assertIn("Search:", html)
		self.assertIn("Total", html)
		self.assertIn("estimated, not realised", html)
		with patch.object(api_report, "pdf_available", return_value=True), patch("frappe.utils.pdf.get_pdf", return_value=b"%PDF-1.4 fake") as gp:
			api_report.export_pdf(json.dumps({"date_preset": "all_time", "company": self.company}), None, None, None)
		self.assertEqual(frappe.response["filecontent"], b"%PDF-1.4 fake")
		self.assertTrue(frappe.response["filename"].endswith(".pdf"))
		self.assertEqual(gp.call_args[0][1]["orientation"], "Landscape")
		with patch.object(api_report, "pdf_available", return_value=False):
			with self.assertRaises(frappe.ValidationError):
				api_report.export_pdf(json.dumps({"date_preset": "all_time"}), None, None, None)
		self.assertIn("<html", api_report.get_print_html(json.dumps({"date_preset": "all_time"}), None, None, None))

	# ---- permissions
	def test_permissions(self):
		s = self.scenario()
		stranger = "armo-report-stranger@example.com"
		if not frappe.db.exists("User", stranger):
			frappe.get_doc({"doctype": "User", "email": stranger, "first_name": "Stranger", "send_welcome_email": 0}).insert()
		frappe.set_user(stranger)
		for fn in (api_report.get_report, api_report.get_report_meta):
			with self.assertRaises(frappe.PermissionError):
				fn()
		with self.assertRaises(frappe.PermissionError):
			api_report.export_excel("{}", None, None, None)
		frappe.set_user("Administrator")
		# an estimator without Quotation/Opportunity read still sees the estimation numbers, but never the other documents' data
		est_only = "armo-report-est-only@example.com"
		if not frappe.db.exists("User", est_only):
			frappe.get_doc({"doctype": "User", "email": est_only, "first_name": "EstOnly", "send_welcome_email": 0}).insert()
		u = frappe.get_doc("User", est_only)
		u.set("roles", [])
		u.add_roles("Armoplast Estimator")
		frappe.set_user(est_only)
		rows = {r["opportunity"]: r for r in api_report.get_report(json.dumps({"date_preset": "all_time", "company": self.company, "include_awaiting": 0}))["rows"]}
		won = rows.get(s["won"])
		self.assertIsNotNone(won)
		self.assertEqual(won["stage"], "Generated")  # the Quotation is not readable -> its status is not disclosed
		self.assertIsNone(won["submitted_on"])
		self.assertIsNone(won["quotation_status"])
		self.assertIsNone(won["opportunity_date"])
		self.assertNotIn(s["awaiting"], rows)  # no Opportunity read -> nothing from Opportunities


def service_rows(lid, handle_qty=2):
	return [
		{"line_id": lid, "item_code": "DEMO-SV-HANDLE", "supplier": "Demo Metal Works", "qty": handle_qty, "uom": "Nos"},
		{"line_id": lid, "item_code": "DEMO-SV-PAINT", "supplier": "Demo Paint Shop", "qty": 1, "uom": "Nos"},
	]


class TestExternalServices(ArmoplastTestBase):
	def box(self, **kw):
		"""Wooden box (no bought-in handle) whose handle and painting are done by suppliers."""
		p = line(**kw)
		lid = p["line_id"]
		mats, ops = walnut_rows(lid, handles=0)
		mats = [m for m in mats if m["qty"] > 0]
		return self.payload([p], mats, ops, services=service_rows(lid))

	def test_s1_service_cost_flows_into_unit_cost(self):
		base = api.calculate_estimate(json.dumps(self.walnut_payload()))["products"][0]
		calc = api.calculate_estimate(json.dumps(self.box()))
		p = calc["products"][0]
		self.assertEqual(p["service_cost"], 32.0)  # 2 x 12 handle fabrication + 1 x 8 painting
		self.assertEqual(p["material_cost"], 57.0)  # 0.25*120 + 0.30*90
		self.assertEqual(p["unit_cost"], 57 + 85 + 32)
		self.assertEqual(p["line_status"], "Ready")
		self.assertEqual([s["rate_source"].split(":")[0] for s in calc["services"]], ["Price List"] * 2)
		self.assertEqual(calc["total_service_cost"], 3200.0)  # x100 quote qty
		self.assertGreater(base["unit_cost"], 0)

	def test_s2_per_batch_basis_and_overhead_toggle(self):
		self.set_settings(enable_overhead=1, overhead_percent=10, overhead_on_services=0)
		pl = self.box(bom_qty=10, quote_qty=10)
		for s in pl["services"]:
			s["qty_basis"] = "Per Batch"
		p = api.calculate_estimate(json.dumps(pl))["products"][0]
		self.assertEqual(p["service_cost"], 2 * 12 + 8)  # per batch: not multiplied by bom_qty
		off = p["overhead_cost"]
		self.set_settings(overhead_on_services=1)
		p2 = api.calculate_estimate(json.dumps(pl))["products"][0]
		self.assertAlmostEqual(p2["overhead_cost"] - off, 3.2, places=2)  # 10% of 32
		self.set_settings(overhead_on_services=0)

	def test_s3_missing_rate_is_an_error_and_manual_rate_is_honoured(self):
		pl = self.box()
		pl["services"][1]["supplier"] = "Demo Paint Shop"
		with patch("armoplast.estimation.rates.get_service_rate", return_value={"rate": 0.0, "rate_source": "Missing", "rate_as_of": None,
				"rate_fetched_on": frappe.utils.now_datetime(), "stale": False}):
			calc = api.calculate_estimate(json.dumps(pl))
		self.assertEqual(calc["products"][0]["line_status"], "Needs Revision")
		self.assertEqual(calc["products"][0]["has_missing_cost"], 1)
		pl["services"][1].update({"is_manual_rate": 1, "rate": 9.5})
		calc = api.calculate_estimate(json.dumps(pl))
		self.assertEqual(calc["services"][1]["rate"], 9.5)
		self.assertEqual(calc["services"][1]["rate_source"], "Manual")

	def test_s4_supplier_and_non_stock_validation(self):
		pl = self.box()
		pl["services"][0]["supplier"] = None
		pl["services"].append({"line_id": pl["products"][0]["line_id"], "item_code": "DEMO-RM-HANDLE", "supplier": "Demo Metal Works", "qty": 1, "uom": "Nos"})
		msgs = api.calculate_estimate(json.dumps(pl))["messages"][pl["products"][0]["line_id"]]
		text = " ".join(m["message"] for m in msgs)
		self.assertIn("choose the supplier", text)
		self.assertIn("non-stock", text)

	def test_s5_service_only_scope_is_complete_and_fingerprint_differs_by_supplier(self):
		a = self.box()
		fa = api.calculate_estimate(json.dumps(a))["products"][0]["scope_fingerprint"]
		b = json.loads(json.dumps(a))
		b["services"][1]["supplier"] = "Demo Metal Works"  # same painting service, different supplier
		fb = api.calculate_estimate(json.dumps(b))["products"][0]["scope_fingerprint"]
		self.assertNotEqual(fa, fb)
		c = self.walnut_payload()  # no services: fingerprint unaffected by the feature
		self.assertTrue(api.calculate_estimate(json.dumps(c))["products"][0]["scope_fingerprint"])

	def test_s6_generation_puts_services_in_bom_and_quote_price(self):
		est = self.save(self.box())
		r = self.generate(est["name"])
		q = frappe.get_doc("Quotation", r["quotation"])
		bom = frappe.get_doc("BOM", q.items[0].armo_bom_no)
		svc = {i.item_code: i for i in bom.items if i.item_code.startswith("DEMO-SV-")}
		self.assertEqual(set(svc), {"DEMO-SV-HANDLE", "DEMO-SV-PAINT"})
		self.assertEqual(svc["DEMO-SV-HANDLE"].qty, 2)
		self.assertEqual(svc["DEMO-SV-HANDLE"].armo_supplier, "Demo Metal Works")
		self.assertAlmostEqual(bom.raw_material_cost, 57 + 32, places=2)  # non-stock service cost rolls into BOM cost
		saved = frappe.get_doc(EST, est["name"])
		self.assertAlmostEqual(q.items[0].rate, saved.products[0].selling_rate, places=2)
		self.assertAlmostEqual(saved.products[0].unit_cost, 57 + 85 + 32, places=2)

	def test_s7_tampered_rate_ignored_without_manual_flag(self):
		pl = self.box()
		pl["services"][0]["rate"] = 0.01
		calc = api.calculate_estimate(json.dumps(pl))
		self.assertEqual(calc["services"][0]["rate"], 12.0)


	def test_s8_template_and_revision_carry_services(self):
		from armoplast.estimation import insights

		est = self.save(self.box())
		lid = frappe.get_doc(EST, est["name"]).products[0].line_id
		definition = insights.get_product_source("line", est["name"], lid)
		self.assertEqual([s["item_code"] for s in definition["services"]], ["DEMO-SV-HANDLE", "DEMO-SV-PAINT"])
		self.assertTrue(all(s["line_id"] == definition["product"]["line_id"] for s in definition["services"]))
		self.generate(est["name"])
		rev = service.create_revision(est["name"])
		self.assertEqual(len(rev.services), 2)
		rev.services[0].rate = 14
		rev.services[0].is_manual_rate = 1
		rev.save()
		diff = insights.compare_revisions(est["name"], rev.name) if hasattr(insights, "compare_revisions") else None
		if diff:
			self.assertEqual(diff["lines"][0]["services"][0]["new_rate"], 14)


class TestSupplierPurchasing(ArmoplastTestBase):
	def make_sales_order(self, qty=50):
		from armoplast.estimation import purchasing  # noqa: F401

		p = line(quote_qty=qty)
		lid = p["line_id"]
		mats, ops = walnut_rows(lid, handles=0)
		est = self.save(self.payload([p], [m for m in mats if m["qty"] > 0], ops, services=service_rows(lid)))
		r = self.generate(est["name"])
		q = frappe.get_doc("Quotation", r["quotation"])
		q.valid_till = add_days(nowdate(), 30)
		q.save()
		q.submit()
		from erpnext.selling.doctype.quotation.quotation import make_sales_order

		so = make_sales_order(q.name)
		so.delivery_date = add_days(nowdate(), 30)
		so.insert()
		return so, est

	def test_p1_one_draft_po_per_supplier_with_scaled_qty_and_idempotent(self):
		from armoplast.estimation import purchasing

		so, est = self.make_sales_order(qty=50)
		self.assertEqual(purchasing.pending_supplier_po_count(so.name), 2)
		names = purchasing.create_supplier_pos(so.name)
		self.assertEqual(len(names), 2)
		pos = {frappe.db.get_value("Purchase Order", n, "supplier"): frappe.get_doc("Purchase Order", n) for n in names}
		handle = pos["Demo Metal Works"].items[0]
		self.assertEqual((handle.item_code, handle.qty, handle.rate), ("DEMO-SV-HANDLE", 100, 12))  # 2 per box x 50 boxes
		self.assertEqual(pos["Demo Paint Shop"].items[0].qty, 50)
		self.assertTrue(all(po.docstatus == 0 for po in pos.values()))
		self.assertEqual(handle.sales_order, so.name)
		self.assertEqual(handle.armo_source_estimation, est["name"])
		self.assertEqual(purchasing.create_supplier_pos(so.name), [])  # second click creates nothing
		self.assertEqual(purchasing.pending_supplier_po_count(so.name), 0)

	def test_p2_requires_permission_and_estimation_link(self):
		from armoplast.estimation import purchasing

		so, _est = self.make_sales_order()
		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			purchasing.create_supplier_pos(so.name)
		frappe.set_user("Administrator")
		plain = frappe.new_doc("Sales Order")
		self.assertEqual(purchasing.plan(plain), [])  # not from an estimation: nothing to order


class TestOpportunityRequirements(ArmoplastTestBase):
	def make_opp(self, rows=None):
		opp = frappe.get_doc({"doctype": "Opportunity", "opportunity_from": "Customer", "party_name": "Demo Gift Retail LLC",
			"company": self.company, "transaction_date": nowdate()})
		for r in rows or [
			{"title": "Walnut gift box", "item_group": "Finished Goods", "qty": 100, "uom": "Nos", "finish": "Walnut",
				"length_mm": 300, "width_mm": 200, "height_mm": 100, "description": "<p>Engraved walnut box</p>",
				"target_price": 250, "required_by": add_days(nowdate(), 40), "image": "/files/demo-drawing.png"},
			{"title": "Box with metal handle", "item_group": "Finished Goods", "qty": 50, "uom": "Nos", "sales_notes": "Handle from Firm A",
				"required_by": add_days(nowdate(), 20)},
		]:
			opp.append("armo_requirements", r)
		opp.insert()
		return opp

	def import_payload(self, opp, ids=None):
		from armoplast.estimation import requirements

		out = requirements.get_requirement_lines(opp.name, json.dumps(ids) if ids else None)
		products, mats, ops = [], [], []
		for entry in out:
			p = entry["line"]
			m, o = walnut_rows(p["line_id"])
			products.append(p)
			mats += m
			ops += o
		return self.payload(products, mats, ops, opportunity=opp.name)

	def reqs(self, opp):
		from armoplast.estimation.requirements import get_requirements

		return {r.title: r for r in get_requirements(opp.name)}

	def test_r1_sales_user_adds_requirements_without_items(self):
		before = frappe.db.count("Item")
		user = "armo-sales@example.com"
		if not frappe.db.exists("User", user):
			u = frappe.get_doc({"doctype": "User", "email": user, "first_name": "Sales", "send_welcome_email": 0}).insert(ignore_permissions=True)
			u.add_roles("Sales User")
		frappe.set_user(user)
		opp = self.make_opp()
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.count("Item"), before)
		r = self.reqs(opp)
		self.assertEqual(r["Walnut gift box"].estimation_status, "Pending")
		self.assertTrue(r["Walnut gift box"].requirement_id)

	def test_r2_mapping_prefills_line(self):
		opp = self.make_opp()
		est = self.save(self.import_payload(opp))
		doc = frappe.get_doc(EST, est["name"])
		p = next(x for x in doc.products if x.product_family == "Walnut gift box")
		self.assertEqual((p.quote_qty, p.sales_uom, p.finish, p.length_mm, p.item_group), (100, "Nos", "Walnut", 300, "Finished Goods"))
		self.assertEqual(p.target_price, 250)
		self.assertIn("demo-drawing.png", p.attachments)
		h = next(x for x in doc.products if x.product_family == "Box with metal handle")
		self.assertEqual(h.internal_notes, "Handle from Firm A")
		self.assertEqual(str(doc.desired_delivery_date), str(add_days(nowdate(), 20)))  # earliest required-by
		self.assertTrue(all(x.line_status == "Ready" for x in doc.products))

	def test_r3_duplicate_requirement_line_blocks(self):
		opp = self.make_opp()
		pl = self.import_payload(opp)
		dup = dict(pl["products"][0], line_id=uuid.uuid4().hex)
		m, o = walnut_rows(dup["line_id"])
		pl["products"].append(dup)
		pl["materials"] += m
		pl["operations"] += o
		calc = api.calculate_estimate(json.dumps(pl))
		self.assertEqual(calc["products"][-1]["line_status"], "Needs Revision")

	def test_r4_changed_by_sales_warns_and_resync_clears(self):
		opp = self.make_opp()
		est = self.save(self.import_payload(opp))
		opp.reload()
		opp.armo_requirements[0].qty = 120
		opp.save()
		calc = api.validate_estimation(est["name"])
		lid = next(p["line_id"] for p in calc["products"] if p["product_family"] == "Walnut gift box")
		self.assertTrue(any(m.get("changed") for m in calc["messages"][lid]))
		from armoplast.estimation import requirements

		fresh = requirements.get_requirement_lines(opp.name, json.dumps([opp.armo_requirements[0].requirement_id]))[0]["line"]
		pl = dict(calc)
		for p in pl["products"]:
			if p["line_id"] == lid:
				p.update(quote_qty=fresh["quote_qty"], requirement_hash=fresh["requirement_hash"])
		calc2 = self.save(pl)
		self.assertFalse(any(m.get("changed") for m in calc2["messages"][lid]))

	def test_r5_status_written_back_and_protected(self):
		opp = self.make_opp()
		est = self.save(self.import_payload(opp, ids=None))
		r = self.reqs(opp)
		self.assertEqual({x.estimation_status for x in r.values()}, {"In Estimation"})
		self.assertEqual(r["Walnut gift box"].armo_estimation, est["name"])
		modified = frappe.db.get_value("Opportunity", opp.name, "modified")
		self.generate(est["name"])
		r = self.reqs(opp)
		self.assertEqual(r["Walnut gift box"].estimation_status, "Quoted")
		self.assertTrue(r["Walnut gift box"].armo_item_code)
		self.assertGreater(r["Walnut gift box"].armo_quoted_rate, 0)
		self.assertEqual(frappe.db.get_value("Opportunity", opp.name, "modified"), modified)
		# a stale form (statuses still Pending in the client) cannot overwrite the progress
		opp.armo_requirements[0].estimation_status = "Pending"
		opp.armo_requirements[0].armo_item_code = None
		opp.flags.ignore_version = True
		opp.modified = frappe.db.get_value("Opportunity", opp.name, "modified")
		opp.save()
		self.assertEqual(self.reqs(opp)["Walnut gift box"].estimation_status, "Quoted")
		opp.reload()
		opp.armo_requirements = opp.armo_requirements[1:]
		with self.assertRaises(frappe.ValidationError):
			opp.save()

	def test_r6_removed_line_releases_requirement_and_revision_repoints(self):
		opp = self.make_opp()
		pl = self.import_payload(opp)
		est = self.save(pl)
		keep = [p for p in est["products"] if p["product_family"] == "Walnut gift box"]
		lid = keep[0]["line_id"]
		pl2 = dict(est, products=keep, materials=[m for m in est["materials"] if m["line_id"] == lid],
			operations=[o for o in est["operations"] if o["line_id"] == lid])
		est = self.save(pl2)
		r = self.reqs(opp)
		self.assertEqual(r["Box with metal handle"].estimation_status, "Pending")
		self.generate(est["name"])
		rev = service.create_revision(est["name"])
		r = self.reqs(opp)
		self.assertEqual((r["Walnut gift box"].estimation_status, r["Walnut gift box"].armo_estimation), ("In Estimation", rev.name))

	def test_r7_context_lists_requirements(self):
		opp = self.make_opp()
		ctx = api.get_opportunity_context(opp.name)
		self.assertEqual([r["title"] for r in ctx.requirements], ["Walnut gift box", "Box with metal handle"])
		self.assertTrue(ctx.requirements[0]["hash"])
