"""Sales "Product Requirements" on the Opportunity -> pre-filled Smart Estimation lines.

Salespeople describe each custom product on the Opportunity (no Item code – every product is new).
The estimator imports them as product lines; progress is written back to the requirement rows
(Pending -> In Estimation -> Quoted) without touching the Opportunity's own `modified`.
"""

import hashlib
import json
import uuid

import frappe
from frappe import _
from frappe.utils import flt, getdate

from armoplast.estimation.settings import get_settings

CHILD = "Armoplast Opportunity Requirement"
TABLE = "armo_requirements"
PENDING, IN_ESTIMATION, QUOTED = "Pending", "In Estimation", "Quoted"
SERVER_FIELDS = ("requirement_id", "estimation_status", "armo_estimation", "armo_item_code", "armo_quoted_rate")
SALES_FIELDS = ("title", "item_group", "qty", "uom", "required_by", "target_price", "description", "length_mm", "width_mm",
	"height_mm", "material_spec", "finish", "engraving", "color", "other_specs", "sales_notes", "image", "attachment")
# requirement field -> estimate product field
LINE_MAP = {"title": "product_family", "item_group": "item_group", "description": "description", "length_mm": "length_mm",
	"width_mm": "width_mm", "height_mm": "height_mm", "material_spec": "material_spec", "finish": "finish",
	"engraving": "engraving", "color": "color", "other_specs": "other_specs", "sales_notes": "internal_notes",
	"qty": "quote_qty", "target_price": "target_price"}


def requirement_hash(req):
	data = {f: str(req.get(f) if req.get(f) is not None else "") for f in SALES_FIELDS}
	for f in ("qty", "target_price", "length_mm", "width_mm", "height_mm"):
		data[f] = "%.6f" % flt(req.get(f))
	return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:20]


def get_requirements(opportunity):
	if not opportunity:
		return []
	return frappe.get_all(CHILD, filters={"parent": opportunity, "parenttype": "Opportunity", "parentfield": TABLE},
		fields=["name", "idx", *SERVER_FIELDS, *SALES_FIELDS], order_by="idx asc")


def _files(req):
	out = []
	for url in (req.get("image"), req.get("attachment")):
		if url and (url.startswith("/files/") or url.startswith("/private/files/")) and url not in [o["url"] for o in out]:
			out.append({"url": url, "name": url.rsplit("/", 1)[-1]})
	return out


def requirement_to_line(req, settings=None):
	"""A product-line payload pre-filled from a sales requirement (materials/operations come from the estimator)."""
	settings = settings or get_settings()
	line = {target: req.get(source) for source, target in LINE_MAP.items()}
	uom = req.get("uom") or settings.default_stock_uom
	files = _files(req)
	line.update({
		"line_id": uuid.uuid4().hex,
		"opportunity_requirement": req.get("requirement_id"),
		"requirement_hash": requirement_hash(req),
		"sales_uom": uom,
		"stock_uom": uom,
		"uom_conversion_factor": 1,
		"bom_qty": 1,
		"description": req.get("description") or "<p>{0}</p>".format(frappe.utils.escape_html(req.get("title") or "")),
		"image": next((f["url"] for f in files if _is_image(f["url"])), None),
		"attachments": json.dumps(files) if files else "",
		"pricing_mode": settings.default_pricing_mode,
		"target_margin": settings.default_target_margin,
		"markup": settings.default_markup,
	})
	if line.get("item_group") and settings.allowed_item_groups and line["item_group"] not in settings.allowed_item_groups:
		line["item_group"] = None  # estimator picks an allowed group
	return line


def _is_image(url):
	from armoplast.estimation.service import is_image

	return is_image(url)


@frappe.whitelist()
def get_requirement_lines(opportunity, requirement_ids=None):
	"""Line payloads for the given (or all) requirements of an Opportunity."""
	frappe.has_permission("Armoplast Estimation", "read", throw=True)
	frappe.has_permission("Opportunity", "read", opportunity, throw=True)
	if isinstance(requirement_ids, str):
		requirement_ids = json.loads(requirement_ids or "null")
	settings = get_settings()
	reqs = [r for r in get_requirements(opportunity) if not requirement_ids or r.requirement_id in requirement_ids]
	return [{"requirement": r, "line": requirement_to_line(r, settings)} for r in reqs]


def earliest_required_by(opportunity):
	dates = [getdate(r.required_by) for r in get_requirements(opportunity) if r.required_by]
	return min(dates) if dates else None


# --------------------------------------------------------------------------- estimation side
def check_lines(doc, all_messages):
	"""Called from service.prepare: link integrity, duplicates and 'changed by sales' warnings."""
	linked = [p for p in doc.products if p.opportunity_requirement]
	if not linked:
		return
	reqs = {r.requirement_id: r for r in get_requirements(doc.opportunity)}
	seen = set()
	for p in linked:
		msgs = all_messages.setdefault(p.line_id, [])
		req = reqs.get(p.opportunity_requirement)
		if not req:
			msgs.append({"level": "warning", "field": "requirement", "row": None,
				"message": _("The sales requirement for this line was removed from Opportunity {0}").format(doc.opportunity)})
			continue
		if p.opportunity_requirement in seen:
			msgs.append({"level": "error", "field": "requirement", "row": None,
				"message": _("Requirement \"{0}\" is already estimated on another line").format(req.title)})
		seen.add(p.opportunity_requirement)
		p.target_price = flt(req.target_price) or None
		if p.requirement_hash and p.requirement_hash != requirement_hash(req):
			msgs.append({"level": "warning", "field": "requirement", "row": None, "changed": 1,
				"message": _("Requirement \"{0}\" was changed by sales after it was imported – review and re-sync").format(req.title)})


def sync_status(doc):
	"""Write estimation progress back to the Opportunity requirement rows (no Opportunity `modified` change)."""
	if not doc.opportunity:
		return
	reqs = {r.requirement_id: r for r in get_requirements(doc.opportunity)}
	if not reqs:
		return
	generated = doc.status == "Generated"
	in_doc = set()
	for p in doc.products:
		req = reqs.get(p.opportunity_requirement)
		if not req:
			continue
		in_doc.add(req.requirement_id)
		if generated:
			values = {"estimation_status": QUOTED, "armo_estimation": doc.name, "armo_item_code": p.item_code, "armo_quoted_rate": p.selling_rate}
		else:
			other = req.armo_estimation and req.armo_estimation not in (doc.name, doc.get("previous_revision"))
			if req.estimation_status == QUOTED and other and frappe.db.get_value(doc.doctype, req.armo_estimation, "status") == "Generated":
				continue  # quoted by a different estimation – leave its progress alone
			values = {"estimation_status": IN_ESTIMATION, "armo_estimation": doc.name}
			if req.estimation_status == QUOTED and req.armo_estimation == doc.get("previous_revision"):
				values.update({"armo_item_code": None, "armo_quoted_rate": 0})
		frappe.db.set_value(CHILD, req.name, values, update_modified=False)
	for req in reqs.values():  # a line removed from this draft releases its requirement
		if req.armo_estimation == doc.name and req.requirement_id not in in_doc and req.estimation_status != QUOTED:
			frappe.db.set_value(CHILD, req.name, {"estimation_status": PENDING, "armo_estimation": None}, update_modified=False)


# --------------------------------------------------------------------------- opportunity side
def opportunity_before_validate(doc, method=None):
	"""Assign ids; keep server-owned progress fields authoritative; protect quoted requirements."""
	rows = doc.get(TABLE) or []
	stored = {r.name: r for r in get_requirements(doc.name)} if not doc.is_new() else {}
	for row in rows:
		saved = stored.get(row.name)
		if saved:
			for f in SERVER_FIELDS:
				row.set(f, saved.get(f))
		else:
			for f in SERVER_FIELDS[1:]:
				row.set(f, None)
			row.estimation_status = PENDING
		if not row.requirement_id:
			row.requirement_id = uuid.uuid4().hex
	kept = {r.name for r in rows}
	for name, saved in stored.items():
		if name not in kept and saved.estimation_status == QUOTED:
			frappe.throw(_("Requirement \"{0}\" is already quoted ({1}) and cannot be removed").format(saved.title, saved.armo_estimation))


@frappe.whitelist()
def requirement_form_info(opportunity=None):
	"""For the Opportunity form: allowed item groups, open estimation, and latest generated estimation."""
	if opportunity:
		frappe.has_permission("Opportunity", "read", opportunity, throw=True)
	out = {"item_groups": get_settings().allowed_item_groups, "open_estimation": None, "generated_estimation": None}
	if opportunity and frappe.has_permission("Armoplast Estimation", "read"):
		out["open_estimation"] = frappe.db.get_value("Armoplast Estimation",
			{"opportunity": opportunity, "status": ["in", ["Draft", "Ready"]]}, "name", order_by="modified desc")
		out["generated_estimation"] = frappe.db.get_value("Armoplast Estimation",
			{"opportunity": opportunity, "status": "Generated"}, "name", order_by="modified desc")
	return out
