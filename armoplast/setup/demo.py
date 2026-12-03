"""Idempotent demonstration / test master data (fictional AED prices – NOT real supplier prices).

	bench --site <staging-site> execute armoplast.setup.demo.make_demo_data

Never run on production: it creates sample items, prices, workstations, a customer, a lead
and two opportunities for the default company.
"""

import frappe
from frappe.utils import add_days, nowdate

FG_GROUP = "Finished Goods"
RAW_GROUP = "Raw Material"

RAW_MATERIALS = [
	# code, name, stock uom, AED rate per stock uom, extra uoms {uom: stock qty per uom}
	("DEMO-RM-MDF18", "MDF Board 18mm", "Sheet", 120, {}),
	("DEMO-RM-WALNUT", "Walnut Veneer", "Sheet", 90, {}),
	("DEMO-RM-HANDLE", "Metal Handle", "Nos", 15, {}),
	("DEMO-RM-HINGE", "Brass Hinge", "Nos", 8, {}),
	("DEMO-RM-SCREW", "Wood Screw 4x30", "Nos", 0.25, {"Box": 100}),
	("DEMO-RM-LACQUER", "PU Lacquer", "Litre", 45, {}),
	("DEMO-RM-NOPRICE", "Velvet Lining (no price yet)", "Meter", 0, {}),
]
# external services: code, name, uom, AED rate (Standard Buying), supplier
SERVICES = [
	("DEMO-SV-HANDLE", "Metal Handle Fabrication (outsourced)", "Nos", 12, "Demo Metal Works"),
	("DEMO-SV-PAINT", "Powder Coating / Painting (outsourced)", "Nos", 8, "Demo Paint Shop"),
]
WORKSTATIONS = [("CNC Router", 120), ("Laser Engraver", 90), ("Assembly Bench", 60), ("Finishing Booth", 75)]
OPERATIONS = [("CNC Cutting", "CNC Router"), ("Laser Engraving", "Laser Engraver"), ("Assembly", "Assembly Bench"), ("Finishing", "Finishing Booth")]


def _ensure(doctype, name, values):
	if frappe.db.exists(doctype, name):
		return frappe.get_doc(doctype, name)
	doc = frappe.get_doc({"doctype": doctype, **values})
	doc.insert(ignore_permissions=True)
	return doc


def make_demo_data(company=None, commit=True):
	company = company or frappe.defaults.get_global_default("company") or frappe.get_all("Company", pluck="name", limit=1)[0]
	settings = frappe.get_single("Armoplast Estimation Settings")
	price_list = settings.rate_price_list or "Standard Buying"

	for uom in ("Sheet", "Box", "Litre", "Meter", "Nos", "Set"):
		_ensure("UOM", uom, {"uom_name": uom})
	if not frappe.db.exists("Item Group", FG_GROUP):
		_ensure("Item Group", FG_GROUP, {"item_group_name": FG_GROUP, "parent_item_group": "All Item Groups", "is_group": 0})
	if not frappe.db.exists("Item Group", RAW_GROUP):
		_ensure("Item Group", RAW_GROUP, {"item_group_name": RAW_GROUP, "parent_item_group": "All Item Groups", "is_group": 0})

	for code, name, uom, rate, extra in RAW_MATERIALS:
		item = _ensure("Item", code, {
			"item_code": code, "item_name": name, "item_group": RAW_GROUP, "stock_uom": uom, "is_stock_item": 1,
			"include_item_in_manufacturing": 1, "is_purchase_item": 1, "is_sales_item": 0,
			"uoms": [{"uom": uom, "conversion_factor": 1}] + [{"uom": u, "conversion_factor": cf} for u, cf in extra.items()],
		})
		if rate and not frappe.db.exists("Item Price", {"item_code": item.name, "price_list": price_list}):
			frappe.get_doc({"doctype": "Item Price", "item_code": item.name, "price_list": price_list, "uom": uom,
				"price_list_rate": rate, "valid_from": add_days(nowdate(), -10)}).insert(ignore_permissions=True)

	if not frappe.db.exists("Item Group", "Services"):
		_ensure("Item Group", "Services", {"item_group_name": "Services", "parent_item_group": "All Item Groups", "is_group": 0})
	for code, name, uom, rate, supplier in SERVICES:
		if not frappe.db.exists("Supplier", supplier):
			_ensure("Supplier", supplier, {"supplier_name": supplier, "supplier_group": frappe.db.get_value("Supplier Group", {"is_group": 0}, "name")})
		item = _ensure("Item", code, {
			"item_code": code, "item_name": name, "item_group": "Services", "stock_uom": uom, "is_stock_item": 0,
			"include_item_in_manufacturing": 0, "is_purchase_item": 1, "is_sales_item": 0,
			"supplier_items": [{"supplier": supplier}],
		})
		if not frappe.db.exists("Item Price", {"item_code": item.name, "price_list": price_list}):
			frappe.get_doc({"doctype": "Item Price", "item_code": item.name, "price_list": price_list, "uom": uom,
				"price_list_rate": rate, "valid_from": add_days(nowdate(), -10)}).insert(ignore_permissions=True)

	for ws, rate in WORKSTATIONS:
		_ensure("Workstation", ws, {"workstation_name": ws, "hour_rate_labour": rate, "production_capacity": 1})
	for op, ws in OPERATIONS:
		_ensure("Operation", op, {"name": op, "workstation": ws, "description": op})

	if not frappe.db.exists("Customer", "Demo Gift Retail LLC"):
		_ensure("Customer", "Demo Gift Retail LLC", {"customer_name": "Demo Gift Retail LLC", "customer_type": "Company",
			"customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}, "name"),
			"territory": frappe.db.get_value("Territory", {"is_group": 0}, "name")})
	lead = frappe.db.get_value("Lead", {"email_id": "buyer@demo-events.example"}, "name")
	if not lead:
		lead = frappe.get_doc({"doctype": "Lead", "lead_name": "Sara Demo", "company_name": "Demo Events FZE",
			"email_id": "buyer@demo-events.example", "mobile_no": "+971500000000"}).insert(ignore_permissions=True).name

	opps = {}
	for key, frm, party in (("customer", "Customer", "Demo Gift Retail LLC"), ("lead", "Lead", lead)):
		name = frappe.db.get_value("Opportunity", {"opportunity_from": frm, "party_name": party, "company": company}, "name")
		if not name:
			opp = frappe.get_doc({"doctype": "Opportunity", "opportunity_from": frm, "party_name": party, "company": company,
				"transaction_date": nowdate(), "expected_closing": add_days(nowdate(), 30),
				"currency": frappe.get_cached_value("Company", company, "default_currency")})
			opp.append("notes", {"note": "Customer wants engraved wooden gift boxes; walnut finish; logo on lid."})
			opp.insert(ignore_permissions=True)
			name = opp.name
		opps[key] = name
		if key == "customer" and not frappe.db.exists("Armoplast Opportunity Requirement", {"parent": name}):
			opp = frappe.get_doc("Opportunity", name)
			opp.append("armo_requirements", {"title": "Engraved walnut gift box", "item_group": FG_GROUP, "qty": 100, "uom": "Nos",
				"description": "<p>Wooden gift box, walnut finish, laser-engraved logo on lid.</p>", "length_mm": 300, "width_mm": 200,
				"height_mm": 100, "material_spec": "MDF", "finish": "Walnut", "engraving": "Laser Engraved", "target_price": 280,
				"required_by": add_days(nowdate(), 35)})
			opp.append("armo_requirements", {"title": "Gift box with metal handle", "item_group": FG_GROUP, "qty": 50, "uom": "Nos",
				"description": "<p>Same box family with a fabricated metal handle and powder-coated finish.</p>", "finish": "Powder coated",
				"sales_notes": "Customer liked the brushed-steel handle sample.", "required_by": add_days(nowdate(), 45)})
			opp.save(ignore_permissions=True)

	s = frappe.get_single("Armoplast Estimation Settings")
	if not s.allowed_item_groups:
		s.append("allowed_item_groups", {"item_group": FG_GROUP})
	fg_wh = frappe.db.get_value("Warehouse", {"company": company, "warehouse_name": "Finished Goods"}, "name")
	if fg_wh and not s.default_fg_warehouse:
		s.default_fg_warehouse = fg_wh
	s.save(ignore_permissions=True)
	if commit:
		frappe.db.commit()
	return {"company": company, "opportunities": opps, "lead": lead}


# --------------------------------------------------------------------------- pipeline report demo data
REPORT_DEMO_TAG = "Report Demo"


def make_report_demo_data(commit=True):
	"""A realistic, backdated pipeline for the Estimation Pipeline Report (idempotent; fictional data).

		bench --site <staging-site> execute armoplast.setup.demo.make_report_demo_data
	"""
	import json
	import uuid

	from frappe.utils import add_days, getdate, now_datetime

	from armoplast.estimation import api

	base = make_demo_data(commit=False)
	company = base["company"]
	if frappe.db.exists("Opportunity", {"title": ["like", f"{REPORT_DEMO_TAG}%"]}):
		return {"skipped": True}
	today = getdate(nowdate())

	owners = []
	for first in ("Layla", "Omar"):
		email = f"{first.lower()}.sales@armoplast.example"
		if not frappe.db.exists("User", email):
			u = frappe.get_doc({"doctype": "User", "email": email, "first_name": first, "last_name": "Sales", "send_welcome_email": 0})
			u.insert(ignore_permissions=True)
			u.add_roles("Sales User", "Armoplast Estimator")
		owners.append(email)
	customers = ["Al Noor Hospitality", "Gulf Gifting Co", "Desert Rose Events", "Skyline Corporate", "Marina Boutique", "Oasis Retail Group"]
	for c in customers:
		if not frappe.db.exists("Customer", c):
			frappe.get_doc({"doctype": "Customer", "customer_name": c, "customer_type": "Company",
				"customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}, "name"),
				"territory": frappe.db.get_value("Territory", {"is_group": 0}, "name")}).insert(ignore_permissions=True)

	def make_opp(n, days_ago, owner, party, party_type="Customer"):
		opp = frappe.get_doc({"doctype": "Opportunity", "opportunity_from": party_type, "party_name": party, "company": company,
			"transaction_date": add_days(today, -days_ago), "opportunity_owner": owner, "title": f"{REPORT_DEMO_TAG} {n}"})
		opp.insert(ignore_permissions=True)
		stamp = f"{add_days(today, -days_ago)} 09:{n % 50:02d}:00"
		frappe.db.set_value("Opportunity", opp.name, "creation", stamp, update_modified=False)
		return opp.name

	def line(family, finish, qty, margin, handles=2, engrave=20):
		lid = uuid.uuid4().hex
		p = {"line_id": lid, "item_group": "Finished Goods", "product_family": family, "description": f"<p>{family} – {finish}</p>",
			"finish": finish, "material_spec": "MDF", "quote_qty": qty, "sales_uom": "Nos", "stock_uom": "Nos", "bom_qty": 1,
			"pricing_mode": "Target Margin", "target_margin": margin}
		mats = [{"line_id": lid, "item_code": "DEMO-RM-MDF18", "qty": 0.25, "uom": "Sheet"},
			{"line_id": lid, "item_code": "DEMO-RM-WALNUT", "qty": 0.3, "uom": "Sheet"},
			{"line_id": lid, "item_code": "DEMO-RM-HANDLE", "qty": handles, "uom": "Nos"}]
		ops = [{"line_id": lid, "operation": "CNC Cutting", "time_value": 15}, {"line_id": lid, "operation": "Laser Engraving", "time_value": engrave},
			{"line_id": lid, "operation": "Assembly", "time_value": 25}]
		return p, mats, ops

	# (days ago opportunity created, owner idx, customer idx, qty, margin %, handles, outcome, days until quote submitted)
	plan = [
		(2, 0, 0, 120, 38, 2, "estimating", None), (3, 1, 1, 60, 32, 3, "draft_quote", None), (5, 0, 2, 200, 41, 2, "quoted", 1),
		(8, 1, 3, 80, 28, 4, "quoted", 2), (9, 0, 4, 150, 12, 2, "quoted", 3), (12, 1, 5, 40, 36, 2, "won", 2),
		(15, 0, 0, 300, 30, 3, "won", 4), (19, 1, 1, 90, 22, 2, "lost", 3), (24, 0, 2, 110, 35, 2, "won", 1),
		(33, 1, 3, 70, 8, 5, "lost", 6), (41, 0, 4, 250, 33, 2, "expired", 5), (48, 1, 5, 55, 40, 3, "won", 2),
		(62, 0, 0, 180, 37, 2, "quoted", 7), (75, 1, 1, 95, 29, 2, "won", 3), (90, 0, 2, 140, 31, 4, "lost", 8),
		(110, 1, 3, 65, 34, 2, "expired", 4), (130, 0, 4, 220, 39, 3, "won", 2), (160, 1, 5, 75, 26, 2, "won", 5),
	]
	made = {"estimations": 0, "quotations": 0}
	for n, (ago, o, c, qty, margin, handles, outcome, qdays) in enumerate(plan, start=1):
		opp = make_opp(n, ago, owners[o], customers[c])
		p, m, op = line("Gift Box" if n % 2 else "Keepsake Box", f"Demo Finish {n}", qty, margin, handles, 15 + n)
		est = api.save_estimation_draft(json.dumps({"opportunity": opp, "products": [p], "materials": m, "operations": op}))
		frappe.db.set_value("Armoplast Estimation", est["name"], "creation", f"{add_days(today, -ago)} 11:00:00", update_modified=False)
		made["estimations"] += 1
		if outcome == "estimating":
			continue
		res = api.generate_items_boms_quotation(est["name"], uuid.uuid4().hex)
		q = frappe.get_doc("Quotation", res["quotation"])
		made["quotations"] += 1
		if outcome == "draft_quote":
			continue
		q.valid_till = add_days(today, 30)
		q.save()
		q.submit()
		if outcome == "expired":  # ERPNext refuses a past validity on save, so backdate it after submission
			frappe.db.set_value("Quotation", q.name, "valid_till", add_days(today, -5), update_modified=False)
		stamp = f"{add_days(today, -ago + qdays)} 15:00:00"
		frappe.db.set_value("Quotation", q.name, {"armo_submitted_on": stamp, "transaction_date": add_days(today, -ago + qdays)}, update_modified=False)
		status = {"quoted": "Open", "won": "Ordered", "lost": "Lost", "expired": "Expired"}[outcome]
		frappe.db.set_value("Quotation", q.name, {"status": status}, update_modified=False)
	# open opportunities nobody has estimated yet
	for k, (ago, o, c) in enumerate([(1, 0, 3), (4, 1, 4), (14, 0, 5), (30, 1, 0)], start=len(plan) + 1):
		make_opp(k, ago, owners[o], customers[c])
	if commit:
		frappe.db.commit()
	return made


def make_work_order_demo(qty=10, commit=True):
	"""A submitted Work Order (3 operations on 2 workstations) with open Job Cards, for trying Quick Time Entry.

		bench --site <staging-site> execute armoplast.setup.demo.make_work_order_demo
	"""
	import json
	import uuid

	from armoplast.estimation import api

	base = make_demo_data(commit=False)
	company = base["company"]
	wip = frappe.db.get_value("Warehouse", {"company": company, "warehouse_name": "Work In Progress"}, "name")
	fg = frappe.db.get_value("Warehouse", {"company": company, "warehouse_name": "Finished Goods"}, "name")
	lid = uuid.uuid4().hex
	p = {"line_id": lid, "item_group": FG_GROUP, "product_family": "Display Box", "description": "<p>Demo box for job card entry</p>",
		"finish": f"Demo {lid[:4]}", "quote_qty": qty, "sales_uom": "Nos", "stock_uom": "Nos", "bom_qty": 1,
		"pricing_mode": "Target Margin", "target_margin": 30}
	mats = [{"line_id": lid, "item_code": "DEMO-RM-MDF18", "qty": 0.25, "uom": "Sheet"}]
	ops = [{"line_id": lid, "operation": "CNC Cutting", "time_value": 15},
		{"line_id": lid, "operation": "Assembly", "workstation": "Assembly Bench", "time_value": 10},
		{"line_id": lid, "operation": "Finishing", "workstation": "Assembly Bench", "time_value": 30}]
	est = api.save_estimation_draft(json.dumps({"opportunity": base["opportunities"]["customer"], "products": [p], "materials": mats, "operations": ops}))
	bom = api.generate_items_boms_quotation(est["name"], uuid.uuid4().hex)["boms"][0]
	wo = frappe.new_doc("Work Order")
	wo.update({"production_item": frappe.db.get_value("BOM", bom, "item"), "bom_no": bom, "qty": qty, "company": company,
		"wip_warehouse": wip, "fg_warehouse": fg, "skip_transfer": 1})
	wo.get_items_and_operations_from_bom()
	wo.insert(ignore_permissions=True)
	wo.submit()
	if commit:
		frappe.db.commit()
	return wo.name
