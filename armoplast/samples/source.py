"""Source intake & pipeline linkage for Armoplast Sample Requests.

Supports creating Sample Requests from Opportunity (requirements or items),
Quotation, or Sales Order while auto-resolving party, company, Sales Person,
and downstream pipeline links without creating per-sample Item masters.
"""

import json
import re

import frappe
from frappe import _
from frappe.utils import cint, flt, nowdate, strip_html

from armoplast.estimation.settings import get_settings

SAMPLE_DT = "Armoplast Sample Request"
VALID_SOURCES = ("Opportunity", "Quotation", "Sales Order")


def _company_abbr(company):
	return frappe.get_cached_value("Company", company, "abbr") if company else ""


def default_stores_warehouse(company):
	if not company:
		return None
	abbr = _company_abbr(company)
	for candidate in (f"Stores - {abbr}", f"Raw Material - {abbr}"):
		if frappe.db.exists("Warehouse", {"name": candidate, "company": company, "is_group": 0, "disabled": 0}):
			return candidate
	return frappe.db.get_value(
		"Warehouse", {"company": company, "warehouse_name": "Stores", "is_group": 0, "disabled": 0}, "name"
	) or frappe.db.get_value("Warehouse", {"company": company, "is_group": 0, "disabled": 0}, "name")


def default_sample_expense_account(company):
	if not company:
		return None
	abbr = _company_abbr(company)
	for candidate in (f"Marketing Expenses - {abbr}", f"Sales Expenses - {abbr}"):
		if frappe.db.exists("Account", {"name": candidate, "company": company, "is_group": 0}):
			return candidate
	return (
		frappe.db.get_value(
			"Account",
			{"company": company, "account_name": ["like", "%Marketing%"], "root_type": "Expense", "is_group": 0},
			"name",
		)
		or frappe.get_cached_value("Company", company, "default_expense_account")
	)


def resolve_sales_person(doc):
	if doc.get("sales_person"):
		return doc.get("sales_person")
	for row in doc.get("sales_team") or []:
		if row.get("sales_person"):
			return row.get("sales_person")
	owner_user = doc.get("opportunity_owner") or doc.get("owner")
	if owner_user:
		emp = frappe.db.get_value("Employee", {"user_id": owner_user}, "name")
		if emp:
			sp = frappe.db.get_value("Sales Person", {"employee": emp, "enabled": 1}, "name")
			if sp:
				return sp
	return None


def _resolve_pipeline_links(source_doctype, doc):
	links = {
		"opportunity": None,
		"estimation": doc.get("armo_source_estimation"),
		"quotation": None,
		"sales_order": None,
	}
	if source_doctype == "Opportunity":
		links["opportunity"] = doc.name
		if not links["estimation"]:
			links["estimation"] = frappe.db.get_value(
				"Armoplast Estimation", {"opportunity": doc.name}, "name", order_by="revision desc, modified desc"
			)
	elif source_doctype == "Quotation":
		links["quotation"] = doc.name
		links["opportunity"] = doc.get("opportunity") or next(
			(r.prevdoc_docname for r in (doc.get("items") or []) if r.get("prevdoc_doctype") == "Opportunity" and r.get("prevdoc_docname")),
			None,
		)
		if not links["opportunity"] and links["estimation"]:
			links["opportunity"] = frappe.db.get_value("Armoplast Estimation", links["estimation"], "opportunity")
	elif source_doctype == "Sales Order":
		links["sales_order"] = doc.name
		links["quotation"] = next(
			(r.prevdoc_docname for r in (doc.get("items") or []) if r.get("prevdoc_docname")),
			None,
		)
		if links["quotation"]:
			q_info = frappe.db.get_value(
				"Quotation", links["quotation"], ["opportunity", "armo_source_estimation"], as_dict=True
			) or {}
			links["opportunity"] = q_info.get("opportunity")
			links["estimation"] = links["estimation"] or q_info.get("armo_source_estimation")
		if not links["opportunity"] and links["estimation"]:
			links["opportunity"] = frappe.db.get_value("Armoplast Estimation", links["estimation"], "opportunity")
	return links


def _workstation_rate(ws_name, fallback_rate=0):
	if flt(fallback_rate) > 0:
		return flt(fallback_rate)
	if ws_name:
		return flt(frappe.get_cached_value("Workstation", ws_name, "hour_rate"))
	return 0.0


def _clean_html_text(val):
	if not val:
		return ""
	txt = re.sub(r"</(?:p|div|li|tr|h[1-6])>|<br\s*/?>", " · ", str(val), flags=re.IGNORECASE)
	txt = strip_html(txt)
	txt = re.sub(r"(?:\s*·\s*)+", " · ", txt).strip(" ·\n\t ")
	return txt


def _spec_summary(row):
	parts = []
	if row.get("length_mm") or row.get("width_mm") or row.get("height_mm"):
		parts.append(f"{row.get('length_mm') or '-'} x {row.get('width_mm') or '-'} x {row.get('height_mm') or '-'} mm")
	for key, label in (
		("material_spec", "Material"),
		("finish", "Finish"),
		("engraving", "Engraving"),
		("color", "Color"),
		("other_specs", "Specs"),
	):
		if row.get(key):
			parts.append(f"{label}: {row.get(key)}")
	return " | ".join(parts)


@frappe.whitelist()
def get_source_context(source_doctype, source_name):
	"""Return party, Sales Person, pipeline links, and selectable rows for creating a Sample Request."""
	if source_doctype not in VALID_SOURCES:
		frappe.throw(_("Invalid source doctype: {0}").format(source_doctype))
	if not source_name or not frappe.db.exists(source_doctype, source_name):
		frappe.throw(_("{0} {1} not found").format(source_doctype, source_name), frappe.DoesNotExistError)

	doc = frappe.get_doc(source_doctype, source_name)
	doc.check_permission("read")

	company = doc.company
	currency = doc.get("currency") or frappe.get_cached_value("Company", company, "default_currency")
	if source_doctype == "Opportunity":
		party_type = doc.opportunity_from
		party_name = doc.party_name
		customer_name = doc.customer_name or doc.party_name
	elif source_doctype == "Quotation":
		party_type = doc.quotation_to
		party_name = doc.party_name
		customer_name = doc.customer_name or doc.party_name
	else:
		party_type = "Customer"
		party_name = doc.customer
		customer_name = doc.customer_name or doc.customer

	links = _resolve_pipeline_links(source_doctype, doc)
	selectable_rows = []

	if source_doctype == "Opportunity":
		for req in doc.get("armo_requirements") or []:
			selectable_rows.append(
				{
					"source_row_id": f"req:{req.requirement_id or req.name}",
					"sample_title": req.title or _("Sample Item"),
					"sample_spec": _spec_summary(req) or _clean_html_text(req.description)[:300],
					"qty": 1,
					"uom": req.uom or "Nos",
					"reference_item_code": req.get("armo_item_code") or None,
					"reference_item_name": req.title,
					"target_selling_price": flt(req.get("armo_quoted_rate") or req.get("target_price")),
					"image": req.get("image"),
				}
			)
		for row in doc.get("items") or []:
			selectable_rows.append(
				{
					"source_row_id": f"opp:{row.name}",
					"sample_title": row.item_name or row.item_code or _("Sample Item"),
					"sample_spec": _clean_html_text(row.description)[:300],
					"qty": 1,
					"uom": row.uom or "Nos",
					"reference_item_code": row.item_code,
					"reference_item_name": row.item_name,
					"target_selling_price": flt(row.get("rate")),
					"image": row.get("image"),
				}
			)
	else:
		prefix = "qtn" if source_doctype == "Quotation" else "so"
		for row in doc.get("items") or []:
			selectable_rows.append(
				{
					"source_row_id": f"{prefix}:{row.name}",
					"sample_title": row.item_name or row.item_code or _("Sample Item"),
					"sample_spec": _clean_html_text(row.description)[:300],
					"qty": 1,
					"uom": row.uom or row.stock_uom or "Nos",
					"reference_item_code": row.item_code,
					"reference_item_name": row.item_name,
					"target_selling_price": flt(row.rate),
					"image": row.get("image"),
				}
			)

	return {
		"source_doctype": source_doctype,
		"source_name": source_name,
		"company": company,
		"currency": currency,
		"party_type": party_type,
		"party_name": party_name,
		"customer_name": customer_name,
		"sales_person": resolve_sales_person(doc),
		"required_by": doc.get("delivery_date") or doc.get("expected_closing") or None,
		"default_paid_sample_rate": flt(get_settings().default_paid_sample_rate),
		"links": links,
		"selectable_rows": selectable_rows,
	}


@frappe.whitelist(methods=["POST"])
def create_sample_request(
	source_doctype,
	source_name,
	sample_type="Free",
	purpose="New Enquiry / Pre-Sales",
	sales_person=None,
	required_by=None,
	is_deductible=0,
	items=None,
	notes=None,
	submit=0,
):
	"""Create an Armoplast Sample Request from Opportunity, Quotation, or Sales Order."""
	frappe.has_permission(SAMPLE_DT, "create", throw=True)
	if cint(submit):
		frappe.has_permission(SAMPLE_DT, "submit", throw=True)

	ctx = get_source_context(source_doctype, source_name)
	sp = sales_person or ctx.get("sales_person")
	if not sp:
		frappe.throw(_("Please select a Sales Person for accountability."))

	parsed_items = json.loads(items) if isinstance(items, str) else (items or [])
	if not parsed_items:
		parsed_items = ctx["selectable_rows"]
	if not parsed_items:
		parsed_items = [
			{
				"sample_title": f"Sample for {ctx['customer_name'] or source_name}",
				"qty": 1,
				"uom": "Nos",
			}
		]

	settings = get_settings()
	doc = frappe.new_doc(SAMPLE_DT)
	doc.update(
		{
			"source_doctype": source_doctype,
			"source_name": source_name,
			"sample_type": sample_type or "Free",
			"purpose": purpose or "New Enquiry / Pre-Sales",
			"is_deductible": 1 if (sample_type == "Paid - Deductible" or cint(is_deductible)) else 0,
			"party_type": ctx["party_type"],
			"party_name": ctx["party_name"],
			"customer_name": ctx["customer_name"],
			"company": ctx["company"],
			"currency": ctx["currency"],
			"sales_person": sp,
			"request_date": nowdate(),
			"required_by": required_by or ctx.get("required_by"),
			"requested_by": frappe.session.user,
			"opportunity": ctx["links"]["opportunity"],
			"estimation": ctx["links"]["estimation"],
			"quotation": ctx["links"]["quotation"],
			"sales_order": ctx["links"]["sales_order"],
			"stores_warehouse": default_stores_warehouse(ctx["company"]),
			"expense_account": default_sample_expense_account(ctx["company"]),
			"inhouse_rate": _workstation_rate(settings.inhouse_workstation, settings.inhouse_hour_rate),
			"outsource_rate": _workstation_rate(settings.outsource_workstation, settings.outsource_hour_rate),
			"notes": notes,
		}
	)
	for row in parsed_items:
		doc.append(
			"items",
			{
				"source_row_id": row.get("source_row_id"),
				"reference_item_code": row.get("reference_item_code"),
				"reference_item_name": row.get("reference_item_name"),
				"sample_title": row.get("sample_title") or row.get("reference_item_name") or _("Sample Item"),
				"sample_spec": row.get("sample_spec") or "",
				"qty": flt(row.get("qty")) or 1,
				"uom": row.get("uom") or "Nos",
				"target_selling_price": flt(row.get("target_selling_price")),
				"quoted_sample_price": flt(row.get("quoted_sample_price")),
				"estimated_cost": flt(row.get("estimated_cost")),
				"image": row.get("image"),
			},
		)
	doc.insert()
	if cint(submit):
		doc.submit()
	return doc.as_dict()


def validate_sample_source(doc):
	if not doc.requested_by:
		doc.requested_by = frappe.session.user
	if doc.source_doctype and doc.source_name:
		if doc.source_doctype not in VALID_SOURCES:
			frappe.throw(_("Invalid Source Type {0}").format(doc.source_doctype))
		if not frappe.db.exists(doc.source_doctype, doc.source_name):
			frappe.throw(_("{0} {1} does not exist").format(doc.source_doctype, doc.source_name))
		if not doc.party_name or not doc.company:
			ctx = get_source_context(doc.source_doctype, doc.source_name)
			doc.party_type = doc.party_type or ctx["party_type"]
			doc.party_name = doc.party_name or ctx["party_name"]
			doc.customer_name = doc.customer_name or ctx["customer_name"]
			doc.company = doc.company or ctx["company"]
			doc.currency = doc.currency or ctx["currency"]
			doc.sales_person = doc.sales_person or ctx["sales_person"]
			for f in ("opportunity", "estimation", "quotation", "sales_order"):
				if not doc.get(f) and ctx["links"].get(f):
					doc.set(f, ctx["links"][f])

	if doc.company:
		doc.stores_warehouse = doc.stores_warehouse or default_stores_warehouse(doc.company)
		doc.expense_account = doc.expense_account or default_sample_expense_account(doc.company)

	settings = get_settings()
	if flt(doc.inhouse_rate) == 0:
		doc.inhouse_rate = _workstation_rate(settings.inhouse_workstation, settings.inhouse_hour_rate)
	if flt(doc.outsource_rate) == 0:
		doc.outsource_rate = _workstation_rate(settings.outsource_workstation, settings.outsource_hour_rate)

	if doc.sample_type in ("Paid", "Paid - Deductible", "Paid - Separate Invoice"):
		if doc.sample_type == "Paid - Deductible":
			doc.is_deductible = 1
		elif doc.sample_type == "Paid":
			doc.is_deductible = 0
		default_paid_rate = flt(settings.default_paid_sample_rate)
		total_charge = sum(flt(r.qty or 1) * flt(r.quoted_sample_price) for r in (doc.get("items") or []))
		if total_charge <= 0 and default_paid_rate > 0:
			for r in doc.get("items") or []:
				if flt(r.quoted_sample_price) <= 0:
					r.quoted_sample_price = default_paid_rate
			total_charge = sum(flt(r.qty or 1) * flt(r.quoted_sample_price) for r in (doc.get("items") or []))
		if total_charge <= 0:
			frappe.throw(
				_(
					"Enter a positive Sales Amount (Charge) on at least one Sample Item for '{0}', or set a Default Paid Sample Sales Amount in Armoplast Estimation Settings."
				).format(doc.sample_type)
			)
	else:
		doc.is_deductible = 0

	first_title = (doc.items[0].sample_title if doc.get("items") else "") or doc.source_name or "Sample"
	doc.title = f"{doc.customer_name or doc.party_name or ''} — {first_title}".strip(" —")[:140]


def _linked_sample_names(doctype, name):
	if not name:
		return []
	field = {"Opportunity": "opportunity", "Quotation": "quotation", "Sales Order": "sales_order"}.get(doctype)
	if not field:
		return []
	return frappe.db.sql_list(
		f"""
		SELECT DISTINCT name FROM `tab{SAMPLE_DT}`
		WHERE docstatus = 1 AND (`{field}` = %s OR (source_doctype = %s AND source_name = %s))
		""",
		(name, doctype, name),
	)


def sync_source_sample_totals(sample_doc=None, doctype=None, name=None):
	targets = set()
	if sample_doc:
		for dt, fn in (("Opportunity", "opportunity"), ("Quotation", "quotation"), ("Sales Order", "sales_order")):
			if sample_doc.get(fn):
				targets.add((dt, sample_doc.get(fn)))
		if sample_doc.get("source_doctype") in VALID_SOURCES and sample_doc.get("source_name"):
			targets.add((sample_doc.source_doctype, sample_doc.source_name))
	if doctype and name:
		targets.add((doctype, name))

	for dt, docname in targets:
		if not frappe.db.exists(dt, docname) or not frappe.db.has_column(dt, "armo_sample_count"):
			continue
		names = _linked_sample_names(dt, docname)
		if names:
			row = frappe.db.sql(
				f"""
				SELECT COUNT(*), COALESCE(SUM(CASE WHEN actual_total_cost > 0 THEN actual_total_cost ELSE estimated_total_cost END), 0)
				FROM `tab{SAMPLE_DT}` WHERE name IN %s
				""",
				(tuple(names),),
			)[0]
			cnt, cost = int(row[0] or 0), flt(row[1])
		else:
			cnt, cost = 0, 0.0
		frappe.db.set_value(
			dt,
			docname,
			{"armo_sample_count": cnt, "armo_sample_cost_total": cost},
			update_modified=False,
		)


def propagate_pipeline_links(doc, method=None):
	"""Forward-link Opportunity/Quotation samples when Quotation or Sales Order is created/submitted/cancelled."""
	if doc.doctype == "Quotation":
		opp = doc.get("opportunity") or next(
			(r.prevdoc_docname for r in (doc.get("items") or []) if r.get("prevdoc_doctype") == "Opportunity" and r.get("prevdoc_docname")),
			None,
		)
		est = doc.get("armo_source_estimation")
		conditions, params = [], {}
		if opp:
			conditions.append("opportunity = %(opp)s")
			params["opp"] = opp
		if est:
			conditions.append("estimation = %(est)s")
			params["est"] = est
		if conditions:
			rows = frappe.db.sql(
				f"""
				SELECT name, quotation FROM `tab{SAMPLE_DT}`
				WHERE docstatus < 2 AND ({' OR '.join(conditions)})
				""",
				params,
				as_dict=True,
			)
			for r in rows:
				if not r.quotation and doc.docstatus < 2:
					frappe.db.set_value(SAMPLE_DT, r.name, "quotation", doc.name, update_modified=False)
		sync_source_sample_totals(doctype="Quotation", name=doc.name)

	elif doc.doctype == "Sales Order":
		qtn = next((r.prevdoc_docname for r in (doc.get("items") or []) if r.get("prevdoc_docname")), None)
		est = doc.get("armo_source_estimation")
		opp = frappe.db.get_value("Quotation", qtn, "opportunity") if qtn else None
		conditions, params = [], {}
		if qtn:
			conditions.append("quotation = %(qtn)s")
			params["qtn"] = qtn
		if est:
			conditions.append("estimation = %(est)s")
			params["est"] = est
		if opp:
			conditions.append("opportunity = %(opp)s")
			params["opp"] = opp
		if conditions:
			rows = frappe.db.sql(
				f"""
				SELECT name, sales_order, outcome_status FROM `tab{SAMPLE_DT}`
				WHERE docstatus < 2 AND ({' OR '.join(conditions)})
				""",
				params,
				as_dict=True,
			)
			for r in rows:
				vals = {}
				if doc.docstatus < 2 and not r.sales_order:
					vals["sales_order"] = doc.name
				if doc.docstatus == 1 and r.outcome_status != "Won / Ordered":
					vals["outcome_status"] = "Won / Ordered"
				elif doc.docstatus == 2 and r.sales_order == doc.name:
					vals["sales_order"] = None
					if r.outcome_status == "Won / Ordered":
						vals["outcome_status"] = "Pending"
				if vals:
					frappe.db.set_value(SAMPLE_DT, r.name, vals, update_modified=False)
		sync_source_sample_totals(doctype="Sales Order", name=doc.name)
