"""Reproducible install/migrate setup: roles, role profile, custom fields, settings defaults.

Runs on `after_install` and `after_migrate`; every step is idempotent.
"""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.utils import flt

from armoplast.estimation.settings import DEFAULT_TARGET_MARGIN

ROLES = ("Armoplast Estimator", "Armoplast Estimation Manager", "Sample Item Request Approval")
ROLE_PROFILE = "Armoplast Estimator Profile"
# what an estimator needs to also *generate* (create Item, BOM, Quotation) with standard ERPNext roles
PROFILE_ROLES = ("Armoplast Estimator", "Sales User", "Item Manager", "Manufacturing User", "Stock User")


def _last_field(doctype):
	meta = frappe.get_meta(doctype)
	std = [f.fieldname for f in meta.fields if not f.get("is_custom_field")]
	return std[-1]


def _ro(**kw):
	return {"read_only": 1, "no_copy": 0, **kw}


def custom_field_definitions():
	# Item and BOM are tabbed forms: an own tab at the end keeps the standard layout untouched
	sec = lambda dt: {"fieldname": "armo_tab", "fieldtype": "Tab Break", "label": "Armoplast",
		"insert_after": _last_field(dt)}
	return {
		"Item": [
			sec("Item"),
			{"fieldname": "armo_source_opportunity", "fieldtype": "Link", "options": "Opportunity", "label": "Source Opportunity", "insert_after": "armo_tab", **_ro(no_copy=1)},
			{"fieldname": "armo_source_estimation", "fieldtype": "Link", "options": "Armoplast Estimation", "label": "Source Estimation", "insert_after": "armo_source_opportunity", **_ro(no_copy=1)},
			{"fieldname": "armo_line_id", "fieldtype": "Data", "label": "Estimate Line ID", "insert_after": "armo_source_estimation", **_ro(no_copy=1)},
			{"fieldname": "armo_scope_cb", "fieldtype": "Column Break", "insert_after": "armo_line_id"},
			{"fieldname": "armo_scope_fingerprint", "fieldtype": "Data", "label": "Scope Fingerprint", "insert_after": "armo_scope_cb", **_ro(no_copy=1)},
			{"fieldname": "armo_specification", "fieldtype": "Small Text", "label": "Estimated Specification", "insert_after": "armo_scope_fingerprint", **_ro(no_copy=1)},
		],
		"BOM": [
			sec("BOM"),
			{"fieldname": "armo_source_estimation", "fieldtype": "Link", "options": "Armoplast Estimation", "label": "Source Estimation", "insert_after": "armo_tab", **_ro(no_copy=1)},
			{"fieldname": "armo_line_id", "fieldtype": "Data", "label": "Estimate Line ID", "insert_after": "armo_source_estimation", **_ro(no_copy=1)},
			{"fieldname": "armo_scope_fingerprint", "fieldtype": "Data", "label": "Scope Fingerprint", "insert_after": "armo_line_id", "search_index": 1, **_ro(no_copy=1)},
		],
		"Opportunity": [
			{"fieldname": "armo_req_tab", "fieldtype": "Tab Break", "label": "Product Requirements", "insert_after": _last_field("Opportunity")},
			{"fieldname": "armo_req_help", "fieldtype": "HTML", "insert_after": "armo_req_tab",
				"options": "<div class='text-muted small'>Loading product requirements…</div>"},
			{"fieldname": "armo_requirements", "fieldtype": "Table", "options": "Armoplast Opportunity Requirement", "label": "Product Requirements",
				"insert_after": "armo_req_help", "no_copy": 0},
			{"fieldname": "armo_sample_count", "fieldtype": "Int", "label": "Sample Requests", "insert_after": "armo_requirements", **_ro(no_copy=1)},
			{"fieldname": "armo_sample_cost_total", "fieldtype": "Currency", "label": "Total Sample Cost", "insert_after": "armo_sample_count", **_ro(no_copy=1)},
		],
		"BOM Item": [
			{"fieldname": "armo_supplier", "fieldtype": "Link", "options": "Supplier", "label": "Service Supplier",
				"insert_after": "description", **_ro()},
		],
		"Purchase Order Item": [
			{"fieldname": "armo_section", "fieldtype": "Section Break", "label": "Armoplast", "collapsible": 1, "insert_after": _last_field("Purchase Order Item")},
			{"fieldname": "armo_source_estimation", "fieldtype": "Link", "options": "Armoplast Estimation", "label": "Source Estimation", "insert_after": "armo_section", **_ro(no_copy=1)},
			{"fieldname": "armo_line_id", "fieldtype": "Data", "label": "Estimate Line ID", "insert_after": "armo_source_estimation", **_ro(no_copy=1)},
			{"fieldname": "armo_service_row", "fieldtype": "Data", "label": "Estimate Service Row", "insert_after": "armo_line_id", "search_index": 1, **_ro(no_copy=1)},
		],
		"Quotation": [
			# not no_copy: it must map to the Sales Order created from this Quotation
			{"fieldname": "armo_source_estimation", "fieldtype": "Link", "options": "Armoplast Estimation", "label": "Source Estimation",
				"insert_after": "order_type", **_ro()},
			# when the Quotation was submitted (used by the pipeline report); not copied to amendments or duplicates
			{"fieldname": "armo_submitted_on", "fieldtype": "Datetime", "label": "Submitted On", "insert_after": "armo_source_estimation",
				**_ro(no_copy=1)},
			{"fieldname": "armo_sample_count", "fieldtype": "Int", "label": "Sample Requests", "insert_after": "armo_submitted_on", **_ro(no_copy=1)},
			{"fieldname": "armo_sample_cost_total", "fieldtype": "Currency", "label": "Total Sample Cost", "insert_after": "armo_sample_count", **_ro(no_copy=1)},
			{"fieldname": "armo_sample_recovery_status", "fieldtype": "Select", "label": "Sample Margin Status",
				"options": "\nNot Applicable\nCovered\nMargin Shortfall\nOverridden",
				"insert_after": "armo_sample_cost_total", **_ro(no_copy=1)},
			{"fieldname": "armo_sample_margin_note", "fieldtype": "Small Text", "label": "Sample Margin Note",
				"insert_after": "armo_sample_recovery_status", **_ro(no_copy=1)},
		],
		"Quotation Item": [
			{"fieldname": "armo_section", "fieldtype": "Section Break", "label": "Armoplast", "collapsible": 1, "insert_after": _last_field("Quotation Item")},
			{"fieldname": "armo_line_id", "fieldtype": "Data", "label": "Estimate Line ID", "insert_after": "armo_section", **_ro()},
			{"fieldname": "armo_bom_no", "fieldtype": "Link", "options": "BOM", "label": "Estimated BOM", "insert_after": "armo_line_id", **_ro()},
		],
		"Sales Order": [
			{"fieldname": "armo_source_estimation", "fieldtype": "Link", "options": "Armoplast Estimation", "label": "Source Estimation",
				"insert_after": "order_type", **_ro()},
			{"fieldname": "armo_wo_status", "fieldtype": "Select", "label": "Work Order Status",
				"options": "\nWork Order Not Created\nPartially Created\nWork Order Created",
				"default": "Work Order Not Created", "in_standard_filter": 1, "in_list_view": 1,
				"insert_after": "armo_source_estimation", **_ro(no_copy=1)},
			{"fieldname": "armo_sample_count", "fieldtype": "Int", "label": "Sample Requests", "insert_after": "armo_wo_status", **_ro(no_copy=1)},
			{"fieldname": "armo_sample_cost_total", "fieldtype": "Currency", "label": "Total Sample Cost", "insert_after": "armo_sample_count", **_ro(no_copy=1)},
			{"fieldname": "armo_sample_recovery_status", "fieldtype": "Select", "label": "Sample Margin Status",
				"options": "\nNot Applicable\nCovered\nMargin Shortfall\nOverridden",
				"insert_after": "armo_sample_cost_total", **_ro(no_copy=1)},
			{"fieldname": "armo_sample_margin_note", "fieldtype": "Small Text", "label": "Sample Margin Note",
				"insert_after": "armo_sample_recovery_status", **_ro(no_copy=1)},
		],
		"Sales Order Item": [
			{"fieldname": "armo_section", "fieldtype": "Section Break", "label": "Armoplast", "collapsible": 1, "insert_after": _last_field("Sales Order Item")},
			{"fieldname": "armo_line_id", "fieldtype": "Data", "label": "Estimate Line ID", "insert_after": "armo_section", **_ro()},
			{"fieldname": "armo_bom_no", "fieldtype": "Link", "options": "BOM", "label": "Estimated BOM (locked)", "insert_after": "armo_line_id", **_ro()},
		],
		"Work Order": [
			{"fieldname": "armo_production_draft", "fieldtype": "Long Text", "label": "Armoplast Production Draft",
				"hidden": 1, "insert_after": _last_field("Work Order"), **_ro(no_copy=1)},
		],
		"Material Request": [
			{"fieldname": "armo_sample_request", "fieldtype": "Link", "options": "Armoplast Sample Request", "label": "Sample Request",
				"insert_after": _last_field("Material Request"), **_ro(no_copy=1)},
		],
		"Stock Entry": [
			{"fieldname": "armo_sample_request", "fieldtype": "Link", "options": "Armoplast Sample Request", "label": "Sample Request",
				"insert_after": _last_field("Stock Entry"), **_ro(no_copy=1)},
		],
		"Delivery Note": [
			{"fieldname": "armo_sample_request", "fieldtype": "Link", "options": "Armoplast Sample Request", "label": "Sample Request",
				"insert_after": _last_field("Delivery Note"), **_ro(no_copy=1)},
		],
		"Sales Invoice": [
			{"fieldname": "armo_sample_request", "fieldtype": "Link", "options": "Armoplast Sample Request", "label": "Sample Request",
				"insert_after": _last_field("Sales Invoice"), **_ro(no_copy=1)},
		],
	}


def ensure_roles():
	for role in ROLES:
		if not frappe.db.exists("Role", role):
			frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": 1}).insert(ignore_permissions=True)
	if not frappe.db.exists("Role Profile", ROLE_PROFILE):
		rp = frappe.get_doc({"doctype": "Role Profile", "role_profile": ROLE_PROFILE})
		for r in PROFILE_ROLES:
			if frappe.db.exists("Role", r):
				rp.append("roles", {"role": r})
		rp.insert(ignore_permissions=True)


def ensure_settings_defaults():
	first_time = not frappe.db.sql("select 1 from `tabSingles` where doctype='Armoplast Estimation Settings' limit 1")
	s = frappe.get_single("Armoplast Estimation Settings")
	changed = False
	if first_time:  # Check/Percent defaults are only applied once, so admins can later turn them off
		s.update({"enable_wastage": 1, "block_below_cost": 1, "reuse_identical_scopes": 1, "include_specs_in_quote": 1,
			"default_target_margin": DEFAULT_TARGET_MARGIN, "default_markup": 40, "min_margin_warning": 15, "show_currency_code": 1})
		changed = True
	defaults = {
		"material_rate_source": "Price List",
		"fallback_rate_source": "Valuation Rate",
		"rate_stale_days": 90,
		"rate_override_role": "Armoplast Estimation Manager",
		"name_override_role": "Armoplast Estimation Manager",
		"default_pricing_mode": "Target Margin",
		"item_code_series": "ARM-FG-.YYYY.-.#####",
		"item_name_max_length": 140,
		"bom_submit_policy": "Submit if Permitted",
		"scope_change_policy": "Auto",
		"rounding_method": "Nearest",
		"quotation_validity_days": 30,
		"default_min_net_margin_after_sample": 15,
	}
	if not s.rate_price_list and frappe.db.exists("Price List", "Standard Buying"):
		defaults["rate_price_list"] = "Standard Buying"
	if not s.raw_material_item_group and frappe.db.exists("Item Group", "Raw Material"):
		defaults["raw_material_item_group"] = "Raw Material"
	if not s.service_item_group and frappe.db.exists("Item Group", "Services"):
		defaults["service_item_group"] = "Services"
	if not s.default_stock_uom and frappe.db.exists("UOM", "Nos"):
		defaults["default_stock_uom"] = "Nos"
	for ws_field, ws_name, rate_field in (
		("inhouse_workstation", "In House", "inhouse_hour_rate"),
		("outsource_workstation", "Outsource", "outsource_hour_rate"),
	):
		if not s.get(ws_field):
			if not frappe.db.exists("Workstation", ws_name):
				frappe.get_doc(
					{
						"doctype": "Workstation",
						"workstation_name": ws_name,
						"production_capacity": 10,
						"hour_rate_labour": 0.0,
					}
				).insert(ignore_permissions=True)
			defaults[ws_field] = ws_name
		target_ws = s.get(ws_field) or ws_name
		if target_ws and flt(s.get(rate_field)) == 0:
			existing_rate = frappe.db.get_value("Workstation", target_ws, "hour_rate") or 0
			if existing_rate:
				defaults[rate_field] = existing_rate
	if (
		not s.default_sample_service_item
		or frappe.db.get_value("Item", s.default_sample_service_item, "disabled")
	):
		if frappe.db.exists("Item", {"name": "Sample", "disabled": 0}):
			s.default_sample_service_item = "Sample"
			changed = True
		else:
			if not frappe.db.exists("Item", "ARM-SAMPLE"):
				ig = (
					"Samples"
					if frappe.db.exists("Item Group", "Samples")
					else frappe.db.get_value("Item Group", {"is_group": 0}, "name") or "All Item Groups"
				)
				uom = s.default_stock_uom or defaults.get("default_stock_uom") or "Nos"
				frappe.get_doc(
					{
						"doctype": "Item",
						"item_code": "ARM-SAMPLE",
						"item_name": "Sample Prototype / Charge",
						"item_group": ig,
						"stock_uom": uom,
						"is_stock_item": 0,
						"is_sales_item": 1,
						"is_purchase_item": 0,
						"disabled": 0,
					}
				).insert(ignore_permissions=True)
			s.default_sample_service_item = "ARM-SAMPLE"
			changed = True
	for k, v in defaults.items():
		if not s.get(k):
			s.set(k, v)
			changed = True
	# Check fields added after first install get their default once
	for field, value in (
		("show_currency_code", 1),
		("auto_import_requirements", 1),
		("enable_salesperson_sample_plan", 0),
		("enable_sample_margin_guard", 0),
		("enforce_so_margin_coverage", 0),
	):
		if not frappe.db.sql("select 1 from `tabSingles` where doctype='Armoplast Estimation Settings' and field=%s", field):
			s.set(field, value)
			changed = True
	if s.is_new() or changed:
		s.flags.ignore_permissions = True
		s.save()


def after_install():
	after_migrate()


def remove_obsolete_fields():
	# early dev builds used a Section Break named armo_section on Item/BOM (now the armo_tab Tab Break)
	for dt in ("Item", "BOM"):
		name = f"{dt}-armo_section"
		if frappe.db.get_value("Custom Field", name, "fieldtype") == "Section Break":
			frappe.delete_doc("Custom Field", name, ignore_permissions=True)
	# the page moved to /app/smart-estimation (the old slug collided with the Armoplast Estimation list route)
	if frappe.db.exists("Page", "armoplast-estimation"):
		frappe.delete_doc("Page", "armoplast-estimation", ignore_permissions=True, force=True)
	# Report name with '&' broke Frappe's Python module scrub (now 'Work Order Costing and Variance')
	if frappe.db.exists("Report", "Work Order Costing & Variance"):
		frappe.delete_doc("Report", "Work Order Costing & Variance", ignore_permissions=True, force=True)


def ensure_series():
	from armoplast.estimation.identity import ensure_series_rows
	from armoplast.estimation.settings import get_settings

	frappe.clear_document_cache("Armoplast Estimation Settings", "Armoplast Estimation Settings")
	ensure_series_rows([get_settings().item_code_series, "ARM-EST-.YYYY.-", "ARM-SMP-.YYYY.-"])


def after_migrate():
	ensure_roles()
	remove_obsolete_fields()
	create_custom_fields(custom_field_definitions(), update=True)
	ensure_settings_defaults()
	ensure_series()
	from armoplast.overrides.sales_order import backfill_sales_order_wo_status

	backfill_sales_order_wo_status()
	from armoplast.estimation.flow import ensure_flow_block

	ensure_flow_block()
	frappe.clear_cache()
