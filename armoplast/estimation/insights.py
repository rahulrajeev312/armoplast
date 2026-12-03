"""Estimator productivity endpoints: product templates / past products, price hints,
revision comparison and the material picker query. All reads are permission-aware."""

import json
import uuid

import frappe
from frappe import _
from frappe.utils import cint, flt, strip_html

from armoplast.estimation import service
from armoplast.estimation.settings import get_settings

DOCTYPE = service.DOCTYPE
CHILD = "Armoplast Estimate Product"
TEMPLATE = "Armoplast Product Template"

ROW_META = {"name", "idx", "parent", "parentfield", "parenttype", "doctype", "owner", "creation", "modified", "modified_by", "docstatus"}
# generated identity of a product line – never copied into a new product
PRODUCT_GENERATED = {"item_code", "bom_no", "generation_action", "prev_item_code", "prev_bom_no", "prev_fingerprint",
	"scope_fingerprint", "line_status", "validation_messages"}


def _clean_row(row, line_id=None, drop=frozenset()):
	out = {k: v for k, v in dict(row).items() if k not in ROW_META and k not in drop and not k.startswith("_")}
	if line_id:
		out["line_id"] = line_id
	return out


def _definition(product, materials, operations, services=()):
	"""A reusable product definition with fresh line ids (nothing generated attached)."""
	line_id = uuid.uuid4().hex
	return {
		"product": _clean_row(product, line_id, PRODUCT_GENERATED),
		"materials": [_clean_row(m, line_id) for m in materials],
		"operations": [_clean_row(o, line_id) for o in operations],
		"services": [_clean_row(v, line_id) for v in services],
	}


# --------------------------------------------------------------------------- templates & past products
@frappe.whitelist()
def list_product_sources(txt=None, limit=20):
	frappe.has_permission(DOCTYPE, "read", throw=True)
	txt = (txt or "").strip().lower()
	limit = min(cint(limit) or 20, 50)
	out = []
	if frappe.has_permission(TEMPLATE, "read"):
		for t in frappe.get_list(TEMPLATE, fields=["name", "title", "item_group", "product_family", "summary", "modified"],
				or_filters={"title": ["like", f"%{txt}%"], "product_family": ["like", f"%{txt}%"]} if txt else None,
				order_by="modified desc", limit=limit):
			out.append({"kind": "template", "name": t.name, "title": t.title, "item_group": t.item_group,
				"subtitle": t.summary or t.product_family or "", "modified": t.modified})
	rows = frappe.get_list(
		DOCTYPE,
		fields=["name", "customer_name", "modified", f"`tab{CHILD}`.line_id as line_id", f"`tab{CHILD}`.proposed_item_name as title",
			f"`tab{CHILD}`.item_name_override as override", f"`tab{CHILD}`.selling_rate as selling_rate", f"`tab{CHILD}`.item_group as item_group"],
		filters=[[CHILD, "line_id", "is", "set"]] + ([[CHILD, "proposed_item_name", "like", f"%{txt}%"]] if txt else []),
		order_by="modified desc", limit=limit * 2,
	)
	seen = set()
	for r in rows:
		key = (r.title or "", r.selling_rate)
		if key in seen:
			continue
		seen.add(key)
		out.append({"kind": "line", "name": r.name, "line_id": r.line_id, "title": r.override or r.title, "item_group": r.item_group,
			"subtitle": _("{0} · {1} · quoted {2}").format(r.name, r.customer_name or "", frappe.format_value(r.selling_rate, {"fieldtype": "Currency"})),
			"modified": r.modified})
		if len([o for o in out if o["kind"] == "line"]) >= limit:
			break
	return out


@frappe.whitelist()
def get_product_source(kind, name, line_id=None):
	if kind == "template":
		t = frappe.get_doc(TEMPLATE, name)
		t.check_permission("read")
		data = json.loads(t.payload or "{}")
		return _definition(data.get("product") or {}, data.get("materials") or [], data.get("operations") or [], data.get("services") or [])
	doc = frappe.get_doc(DOCTYPE, name)
	doc.check_permission("read")
	p = next((x for x in doc.products if x.line_id == line_id), None)
	if not p:
		frappe.throw(_("Product line not found"))
	return _definition(p.as_dict(), [m.as_dict() for m in service.rows_for(doc, "materials", line_id)],
		[o.as_dict() for o in service.rows_for(doc, "operations", line_id)],
		[v.as_dict() for v in service.rows_for(doc, "services", line_id)])


@frappe.whitelist(methods=["POST"])
def save_product_template(title, payload):
	frappe.has_permission(TEMPLATE, "create", throw=True)
	data = json.loads(payload) if isinstance(payload, str) else payload
	definition = _definition(data.get("product") or {}, data.get("materials") or [], data.get("operations") or [], data.get("services") or [])
	p = definition["product"]
	summary = strip_html(p.get("description") or "")[:200]
	t = frappe.get_doc({"doctype": TEMPLATE, "title": (title or "").strip() or p.get("product_family") or _("Product Template"),
		"item_group": p.get("item_group"), "product_family": p.get("product_family"), "summary": summary,
		"payload": json.dumps(definition, default=str)})
	t.insert()
	return t.name


# --------------------------------------------------------------------------- price hints
@frappe.whitelist()
def get_price_hints(estimation=None, party_name=None, item_group=None, product_family=None, scope_fingerprint=None):
	"""Earlier quotes for the same scope, and for this customer, from generated estimations the user can read."""
	frappe.has_permission(DOCTYPE, "read", throw=True)
	fields = ["name", "customer_name", "party_name", "modified", "currency", f"`tab{CHILD}`.selling_rate as rate",
		f"`tab{CHILD}`.proposed_item_name as title", f"`tab{CHILD}`.quote_qty as qty", f"`tab{CHILD}`.gp_percent as gp_percent"]
	base = [[DOCTYPE, "status", "in", ["Generated", "Revised"]]]
	if estimation:
		base.append([DOCTYPE, "name", "!=", estimation])
	hints = []
	if scope_fingerprint:
		for r in frappe.get_list(DOCTYPE, fields=fields, filters=base + [[CHILD, "scope_fingerprint", "=", scope_fingerprint]],
				order_by="modified desc", limit=3):
			hints.append({"kind": "same_scope", "estimation": r.name, "customer": r.customer_name, "rate": flt(r.rate),
				"qty": r.qty, "gp_percent": r.gp_percent, "date": str(r.modified)[:10], "title": r.title, "currency": r.currency})
	if party_name and (product_family or item_group):
		filters = base + [[DOCTYPE, "party_name", "=", party_name]]
		filters.append([CHILD, "product_family", "=", product_family] if product_family else [CHILD, "item_group", "=", item_group])
		for r in frappe.get_list(DOCTYPE, fields=fields, filters=filters, order_by="modified desc", limit=3):
			if any(h["estimation"] == r.name and h["rate"] == flt(r.rate) for h in hints):
				continue
			hints.append({"kind": "customer", "estimation": r.name, "customer": r.customer_name, "rate": flt(r.rate),
				"qty": r.qty, "gp_percent": r.gp_percent, "date": str(r.modified)[:10], "title": r.title, "currency": r.currency})
	return hints


# --------------------------------------------------------------------------- revision compare
PRODUCT_COMPARE = ("proposed_item_name", "quote_qty", "sales_uom", "selling_rate", "unit_cost_sales_uom", "gp_percent", "line_amount", "pricing_mode")


@frappe.whitelist()
def compare_revisions(old, new):
	a, b = frappe.get_doc(DOCTYPE, old), frappe.get_doc(DOCTYPE, new)
	a.check_permission("read")
	b.check_permission("read")

	def rows(doc, table, line_id, key):
		return {r.get(key): r for r in service.rows_for(doc, table, line_id)}

	out = {"old": {"name": a.name, "revision": a.revision, "total": a.total_quotation_amount, "gp_percent": a.gp_percent},
		"new": {"name": b.name, "revision": b.revision, "total": b.total_quotation_amount, "gp_percent": b.gp_percent}, "lines": []}
	old_lines = {p.line_id: p for p in a.products}
	for p in b.products:
		o = old_lines.pop(p.line_id, None)
		entry = {"line_id": p.line_id, "title": p.item_name_override or p.proposed_item_name, "state": "added" if not o else "same",
			"fields": [], "materials": [], "operations": [], "services": []}
		if o:
			for f in PRODUCT_COMPARE:
				if str(o.get(f) or "") != str(p.get(f) or ""):
					entry["fields"].append({"field": f, "label": frappe.get_meta(CHILD).get_label(f), "old": o.get(f), "new": p.get(f)})
			om, nm = rows(a, "materials", o.line_id, "item_code"), rows(b, "materials", p.line_id, "item_code")
			for code in sorted(set(om) | set(nm)):
				x, y = om.get(code), nm.get(code)
				if not x or not y or flt(x.qty) != flt(y.qty) or x.uom != y.uom or flt(x.rate) != flt(y.rate):
					entry["materials"].append({"item_code": code, "old_qty": x and x.qty, "new_qty": y and y.qty,
						"old_rate": x and x.rate, "new_rate": y and y.rate, "uom": (y or x).uom})
			oo, no = rows(a, "operations", o.line_id, "operation"), rows(b, "operations", p.line_id, "operation")
			for op in sorted(set(oo) | set(no)):
				x, y = oo.get(op), no.get(op)
				if not x or not y or flt(x.batch_minutes) != flt(y.batch_minutes) or flt(x.hour_rate) != flt(y.hour_rate):
					entry["operations"].append({"operation": op, "old_minutes": x and x.batch_minutes, "new_minutes": y and y.batch_minutes,
						"old_rate": x and x.hour_rate, "new_rate": y and y.hour_rate})
			osv, nsv = rows(a, "services", o.line_id, "item_code"), rows(b, "services", p.line_id, "item_code")
			for code in sorted(set(osv) | set(nsv)):
				x, y = osv.get(code), nsv.get(code)
				if not x or not y or flt(x.qty) != flt(y.qty) or flt(x.rate) != flt(y.rate) or x.supplier != y.supplier:
					entry["services"].append({"item_code": code, "old_qty": x and x.qty, "new_qty": y and y.qty, "old_rate": x and x.rate,
						"new_rate": y and y.rate, "old_supplier": x and x.supplier, "new_supplier": y and y.supplier})
			if entry["fields"] or entry["materials"] or entry["operations"] or entry["services"] or o.scope_fingerprint != p.scope_fingerprint:
				entry["state"] = "changed"
		out["lines"].append(entry)
	for o in old_lines.values():
		out["lines"].append({"line_id": o.line_id, "title": o.item_name_override or o.proposed_item_name, "state": "removed",
			"fields": [], "materials": [], "operations": [], "services": []})
	return out


# --------------------------------------------------------------------------- material picker
@frappe.whitelist()
def material_item_query_all(doctype, txt, searchfield, start, page_len, filters):
	"""Same as material_item_query but across every item group ("Search all items")."""
	return material_item_query(doctype, txt, searchfield, start, page_len, filters, all_items=True)


@frappe.whitelist()
def material_item_query(doctype, txt, searchfield, start, page_len, filters, all_items=False):
	"""Raw-material search: configured group first, with UOM + estimation rate (a separate endpoint searches every item)."""
	settings = get_settings()
	conds = {"disabled": 0, "has_variants": 0}
	group = settings.raw_material_item_group
	if group and not all_items:
		lft, rgt = frappe.db.get_value("Item Group", group, ["lft", "rgt"]) or (0, 0)
		conds["item_group"] = ["in", frappe.get_all("Item Group", filters={"lft": [">=", lft], "rgt": ["<=", rgt]}, pluck="name")]
	rows = frappe.get_list("Item", filters=conds,
		or_filters={"name": ["like", f"%{txt}%"], "item_name": ["like", f"%{txt}%"]} if txt else None,
		fields=["name", "item_name", "stock_uom"], start=cint(start), page_length=cint(page_len) or 20, order_by="name")
	prices = {}
	if rows and settings.rate_price_list:
		for ip in frappe.get_all("Item Price", filters={"price_list": settings.rate_price_list, "item_code": ["in", [r.name for r in rows]]},
				fields=["item_code", "price_list_rate", "uom", "currency"]):
			prices.setdefault(ip.item_code, ip)
	out = []
	for r in rows:
		ip = prices.get(r.name)
		rate = f"{ip.currency} {flt(ip.price_list_rate):,.2f}/{ip.uom or r.stock_uom}" if ip else _("no price")
		out.append([r.name, r.item_name, r.stock_uom, rate])
	return out
