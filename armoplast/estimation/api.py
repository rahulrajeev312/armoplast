"""Whitelisted endpoints for the Smart Estimation page (/app/smart-estimation)."""

import frappe
from frappe import _
from frappe.utils import cint, flt

from armoplast.estimation import generation, rates, service
from armoplast.estimation.context import get_opportunity_context as _ctx
from armoplast.estimation.settings import get_settings, public_settings

DOCTYPE = service.DOCTYPE


def _require(ptype="read", name=None):
	frappe.has_permission(DOCTYPE, ptype, name, throw=True)


@frappe.whitelist()
def get_opportunity_context(opportunity):
	_require("read")
	return _ctx(opportunity)


@frappe.whitelist()
def get_estimation_settings():
	_require("read")
	return public_settings()


@frappe.whitelist()
def get_material_defaults(item_code, company, uom=None):
	_require("read")
	frappe.has_permission("Item", "read", item_code, throw=True)
	item = frappe.db.get_value("Item", item_code, ["item_name", "stock_uom", "description", "disabled", "has_variants"], as_dict=True)
	if not item:
		frappe.throw(_("Item {0} not found").format(item_code))
	uom = uom or item.stock_uom
	cf = rates.get_conversion_factor(item_code, uom, item.stock_uom)
	out = {"item_code": item_code, "item_name": item.item_name, "description": frappe.utils.strip_html(item.description or "")[:500],
		"stock_uom": item.stock_uom, "uom": uom, "conversion_factor": cf, "uom_error": None,
		"uoms": [item.stock_uom] + frappe.get_all("UOM Conversion Detail", filters={"parent": item_code, "parenttype": "Item", "uom": ["!=", item.stock_uom]}, pluck="uom")}
	if not cf:
		out["uom_error"] = _("No conversion from {0} to {1}").format(uom, item.stock_uom)
		return out
	currency = frappe.get_cached_value("Company", company, "default_currency")
	out.update(rates.get_material_rate(item_code, company, uom, cf, currency, get_settings()))
	return out


@frappe.whitelist()
def get_service_defaults(item_code, company, supplier=None, uom=None):
	"""Defaults + estimation rate for an external service item performed by `supplier`."""
	_require("read")
	frappe.has_permission("Item", "read", item_code, throw=True)
	item = frappe.db.get_value("Item", item_code, ["item_name", "stock_uom", "description", "is_stock_item"], as_dict=True)
	if not item:
		frappe.throw(_("Item {0} not found").format(item_code))
	if not supplier:  # suggest the item's default supplier
		supplier = frappe.db.get_value("Item Supplier", {"parent": item_code, "parenttype": "Item"}, "supplier")
	uom = uom or item.stock_uom
	cf = rates.get_conversion_factor(item_code, uom, item.stock_uom)
	out = {"item_code": item_code, "item_name": item.item_name, "description": frappe.utils.strip_html(item.description or "")[:500],
		"stock_uom": item.stock_uom, "uom": uom, "conversion_factor": cf, "supplier": supplier, "uom_error": None,
		"is_stock_item": item.is_stock_item}
	if not cf:
		out["uom_error"] = _("No conversion from {0} to {1}").format(uom, item.stock_uom)
		return out
	currency = frappe.get_cached_value("Company", company, "default_currency")
	out.update(rates.get_service_rate(item_code, supplier, company, uom, cf, currency, get_settings()))
	return out


@frappe.whitelist()
def create_service_item(item_name, uom=None):
	"""Create a non-stock purchase Item for an outside service (e.g. "Powder coating")."""
	_require("write")
	frappe.has_permission("Item", "create", throw=True)
	settings = get_settings()
	group = settings.service_item_group or frappe.db.get_value("Item Group", {"item_group_name": "Services"}, "name")
	if not group:
		frappe.throw(_("Set 'Item Group for New Service Items' in Armoplast Estimation Settings first"))
	item_name = (item_name or "").strip()
	if not item_name:
		frappe.throw(_("Enter a service name"))
	existing = frappe.db.get_value("Item", {"item_name": item_name, "is_stock_item": 0, "is_purchase_item": 1}, "name")
	if existing:
		return existing
	item = frappe.get_doc({"doctype": "Item", "item_code": item_name[:140], "item_name": item_name[:140], "item_group": group,
		"stock_uom": uom or settings.default_stock_uom or "Nos", "is_stock_item": 0, "is_purchase_item": 1, "is_sales_item": 0,
		"include_item_in_manufacturing": 0, "description": item_name})
	item.insert()
	return item.name


@frappe.whitelist()
def get_operation_defaults(operation, workstation=None, company=None):
	_require("read")
	op = frappe.db.get_value("Operation", operation, ["name", "workstation", "description"], as_dict=True)
	if not op:
		frappe.throw(_("Operation {0} not found").format(operation))
	workstation = workstation or op.workstation
	return {"operation": operation, "workstation": workstation, "hour_rate": rates.get_workstation_rate(workstation),
		"description": op.description}


def _load_for_edit(payload):
	payload = service.parse(payload)
	if payload.get("name"):
		doc = frappe.get_doc(DOCTYPE, payload.name)
		doc.check_permission("write")
		if doc.status in service.LOCKED_STATUSES:
			frappe.throw(_("Estimation {0} is {1}. Create a New Revision to change it.").format(doc.name, doc.status))
		if payload.get("modified") and str(doc.modified) != str(payload.modified):
			frappe.throw(_("This estimation was changed by {0} after you opened it. Reload to continue.").format(doc.modified_by),
				frappe.TimestampMismatchError)
	else:
		_require("create")
		doc = frappe.new_doc(DOCTYPE)
	service.apply_payload(doc, payload)
	return doc


@frappe.whitelist(methods=["POST"])
def calculate_estimate(payload):
	"""Live, non-persisting recalculation – the page shows exactly what the server computes."""
	payload = service.parse(payload)
	if payload.get("name") and frappe.db.exists(DOCTYPE, payload.name):
		_require("read", payload.name)
		doc = frappe.get_doc(DOCTYPE, payload.name)
		if doc.status in service.LOCKED_STATUSES:
			return service.serialize(doc)
	else:
		_require("create")
		doc = frappe.new_doc(DOCTYPE)
	service.apply_payload(doc, payload)
	if not doc.opportunity:
		frappe.throw(_("Select an Opportunity first"))
	service.apply_opportunity_context(doc)
	messages = service.prepare(doc)
	return service.serialize(doc, messages)


@frappe.whitelist(methods=["POST"])
def save_estimation_draft(payload):
	doc = _load_for_edit(payload)
	doc.save()
	return service.serialize(doc, doc.flags.armo_messages)


@frappe.whitelist()
def get_estimation(name):
	doc = frappe.get_doc(DOCTYPE, name)
	doc.check_permission("read")
	return service.serialize(doc)


@frappe.whitelist(methods=["POST"])
def validate_estimation(name):
	doc = frappe.get_doc(DOCTYPE, name)
	doc.check_permission("read")
	if doc.status in service.LOCKED_STATUSES:
		return service.serialize(doc)
	messages = service.prepare(doc)
	return service.serialize(doc, messages)


@frappe.whitelist()
def get_generation_preview(name):
	return generation.preview(name)


@frappe.whitelist(methods=["POST"])
def generate_items_boms_quotation(estimation, idempotency_key=None):
	return generation.generate(estimation, idempotency_key)


@frappe.whitelist()
def get_estimation_linked_documents(name):
	return generation.linked_documents(name)


@frappe.whitelist(methods=["POST"])
def create_new_estimation_revision(name):
	doc = service.create_revision(name)
	return service.serialize(doc)


@frappe.whitelist()
def list_estimations(opportunity=None, txt=None, start=0, page_length=20):
	filters = {}
	if opportunity:
		filters["opportunity"] = opportunity
	or_filters = None
	if txt:
		or_filters = {"name": ["like", f"%{txt}%"], "customer_name": ["like", f"%{txt}%"], "opportunity": ["like", f"%{txt}%"]}
	return frappe.get_list(
		DOCTYPE, filters=filters, or_filters=or_filters,
		fields=["name", "title", "opportunity", "customer_name", "status", "revision", "total_quotation_amount", "currency", "modified"],
		order_by="modified desc", start=cint(start), page_length=min(cint(page_length) or 20, 100),
	)


@frappe.whitelist()
def item_group_query(doctype, txt, searchfield, start, page_len, filters):
	"""Link query: leaf Item Groups, restricted to the configured allow-list when set."""
	allowed = get_settings().allowed_item_groups
	cond = {"is_group": 0}
	if allowed:
		cond["name"] = ["in", allowed]
	return frappe.get_list("Item Group", filters=cond, or_filters={"name": ["like", f"%{txt}%"]} if txt else None,
		fields=["name", "parent_item_group"], start=cint(start), page_length=cint(page_len), as_list=True, order_by="name")


__all__ = ["flt"]
