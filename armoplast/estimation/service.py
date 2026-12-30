"""Estimation document service: payload mapping, preparation and revisions.

`prepare(doc)` is the single pipeline used by live preview, draft save, validation and
generation: it refreshes server-side defaults/rates, runs the costing engine, proposes the
production identity, fingerprints the scope and derives each line's status.
"""

import json
import uuid
from collections import Counter

import frappe
from frappe import _
from frappe.model.meta import get_field_precision
from frappe.utils import add_days, cint, flt, nowdate, sanitize_html

from armoplast.estimation import costing, identity, rates
from armoplast.estimation.context import get_opportunity_context
from armoplast.estimation.settings import get_settings, user_has_role

DOCTYPE = "Armoplast Estimation"
LOCKED_STATUSES = ("Generated", "Revised")

HEADER_FIELDS = ("opportunity", "desired_delivery_date", "valid_till", "selling_price_list", "tc_name", "estimator_notes")
PRODUCT_FIELDS = (
	"line_id", "item_group", "product_family", "description", "image", "length_mm", "width_mm", "height_mm",
	"material_spec", "finish", "engraving", "color", "other_specs", "internal_notes", "quote_qty", "sales_uom",
	"stock_uom", "uom_conversion_factor", "bom_qty", "item_name_override", "pricing_mode", "target_margin",
	"markup", "selling_rate", "additional_cost", "additional_cost_note", "attachments",
	"opportunity_requirement", "requirement_hash",
)
# carried over from the stored row by line_id; never accepted from the client
PRODUCT_SERVER_FIELDS = ("item_code", "bom_no", "generation_action", "prev_item_code", "prev_bom_no", "prev_fingerprint")
MATERIAL_FIELDS = ("line_id", "item_code", "description", "qty", "qty_basis", "uom", "rate", "is_manual_rate", "waste_percent", "notes")
SERVICE_FIELDS = ("line_id", "item_code", "supplier", "description", "qty", "qty_basis", "uom", "rate", "is_manual_rate", "lead_time_days", "quote_ref", "notes")
OPERATION_FIELDS = ("line_id", "operation", "workstation", "time_value", "time_uom", "time_basis", "hour_rate", "is_manual_rate", "notes")


def currency_precision():
	df = frappe.get_meta("Armoplast Estimate Product").get_field("unit_cost")
	return cint(get_field_precision(df)) or 2


def parse(payload):
	if isinstance(payload, str):
		payload = json.loads(payload or "{}")
	return frappe._dict(payload or {})


# --------------------------------------------------------------------------- payload -> doc
def apply_payload(doc, payload):
	"""Copy only user-editable fields from the page payload onto `doc`."""
	payload = parse(payload)
	for f in HEADER_FIELDS:
		if f in payload:
			doc.set(f, payload.get(f))

	existing = {p.line_id: p for p in (doc.get("products") or []) if p.line_id}
	products = []
	seen = set()
	for raw in payload.get("products") or []:
		raw = frappe._dict(raw)
		row = {f: raw.get(f) for f in PRODUCT_FIELDS}
		row["line_id"] = row.get("line_id") or uuid.uuid4().hex
		if row["line_id"] in seen:
			frappe.throw(_("Duplicate product line {0}").format(row["line_id"]))
		seen.add(row["line_id"])
		old = existing.get(row["line_id"])
		for f in PRODUCT_SERVER_FIELDS:
			row[f] = old.get(f) if old else None
		products.append(row)
	doc.set("products", products)

	line_ids = {p["line_id"] for p in products}
	for table, fields in (("materials", MATERIAL_FIELDS), ("operations", OPERATION_FIELDS), ("services", SERVICE_FIELDS)):
		rows = []
		key = "operation" if table == "operations" else "item_code"
		for raw in payload.get(table) or []:
			raw = frappe._dict(raw)
			if not raw.get(key):
				continue  # blank grid row the user has not filled yet
			if raw.get("line_id") not in line_ids:
				frappe.throw(_("A {0} row references an unknown product line").format(_(table[:-1])))
			rows.append({f: raw.get(f) for f in fields})
		doc.set(table, rows)
	return doc


def rows_for(doc, table, line_id):
	return [r for r in (doc.get(table) or []) if r.line_id == line_id]


# --------------------------------------------------------------------------- header
def apply_opportunity_context(doc, ctx=None):
	ctx = ctx or get_opportunity_context(doc.opportunity)
	doc.company = ctx.company
	doc.currency = ctx.currency
	for f in ("opportunity_from", "party_name", "customer_name", "contact_person", "contact_mobile", "contact_email",
			"opportunity_owner", "opportunity_date", "expected_closing"):
		doc.set(f, ctx.get(f))
	settings = get_settings()
	if not doc.selling_price_list:
		doc.selling_price_list = ctx.selling_price_list
	if not doc.tc_name and settings.default_terms:
		doc.tc_name = settings.default_terms
	if not doc.desired_delivery_date and doc.is_new():
		from armoplast.estimation.requirements import earliest_required_by

		doc.desired_delivery_date = earliest_required_by(doc.opportunity)
	if not doc.valid_till and settings.quotation_validity_days:
		doc.valid_till = add_days(nowdate(), settings.quotation_validity_days)
	doc.title = f"{ctx.customer_name or ctx.party_name} – {doc.opportunity}"
	return ctx


# --------------------------------------------------------------------------- attachments
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg")


def is_image(url):
	return (url or "").lower().split("?")[0].endswith(IMAGE_EXT)


def normalize_attachments(value):
	"""JSON list of {url, name}; only /files or /private/files URLs are accepted."""
	try:
		items = json.loads(value) if isinstance(value, str) and value else (value or [])
	except ValueError:
		items = []
	out, seen = [], set()
	for a in items if isinstance(items, list) else []:
		url = (a.get("url") if isinstance(a, dict) else a) or ""
		if not (url.startswith("/files/") or url.startswith("/private/files/")) or url in seen:
			continue
		seen.add(url)
		out.append({"url": url, "name": (a.get("name") if isinstance(a, dict) else None) or url.rsplit("/", 1)[-1]})
	return json.dumps(out) if out else ""


def product_file_urls(doc):
	urls = set()
	for p in doc.products:
		if p.image:
			urls.add(p.image)
		for a in json.loads(p.attachments or "[]"):
			urls.add(a["url"])
	return urls


def link_uploaded_files(doc):
	"""Files uploaded in the editor before the estimation existed are unattached; attach the uploader's own files."""
	for url in product_file_urls(doc):
		for f in frappe.get_all("File", filters={"file_url": url, "attached_to_name": ["is", "not set"], "owner": frappe.session.user}, pluck="name"):
			frappe.db.set_value("File", f, {"attached_to_doctype": DOCTYPE, "attached_to_name": doc.name})


# --------------------------------------------------------------------------- revisions chain
def revision_chain(doc):
	"""All revisions of this estimation (root -> latest), visible to the user."""
	if not doc.name or doc.is_new():
		return []
	root, guard = doc.name, 0
	while guard < 50:
		prev = frappe.db.get_value(DOCTYPE, root, "previous_revision")
		if not prev:
			break
		root, guard = prev, guard + 1
	chain, current = [], root
	while current and len(chain) < 50:
		row = frappe.db.get_value(DOCTYPE, current, ["name", "revision", "status", "quotation", "total_quotation_amount", "gp_percent", "modified"], as_dict=True)
		if not row:
			break
		if frappe.has_permission(DOCTYPE, "read", row.name):
			if row.quotation:
				row.quotation_status = frappe.db.get_value("Quotation", row.quotation, "status")
			chain.append(row)
		current = frappe.db.get_value(DOCTYPE, {"previous_revision": current}, "name")
	return chain


# --------------------------------------------------------------------------- preparation
def _is_whole_uom(uom):
	return bool(frappe.get_cached_value("UOM", uom, "must_be_whole_number"))


def _fractional(value):
	return abs(value - round(value)) > 1e-9


def doc_bom_qty(doc, line_id):
	for p in doc.products:
		if p.line_id == line_id:
			return flt(p.bom_qty) or 1
	return 1


def _prepare_material(m, doc, settings, msgs, refresh_rates):
	item = frappe.get_cached_value("Item", m.item_code, ["item_name", "stock_uom", "description", "disabled", "has_variants"], as_dict=True)
	if not item:
		msgs.error("materials", _("Raw material {0} does not exist").format(m.item_code), m.idx)
		return
	if item.disabled or item.has_variants:
		msgs.error("materials", _("Raw material {0} is disabled or a template").format(m.item_code), m.idx)
	m.currency = doc.currency
	m.item_name = item.item_name
	m.stock_uom = item.stock_uom
	m.uom = m.uom or item.stock_uom
	m.description = m.description or frappe.utils.strip_html(item.description or "")[:500]
	m.qty_basis = m.qty_basis or "Per Batch"
	if flt(m.qty) <= 0:
		msgs.error("materials", _("Row {0}: quantity of {1} must be greater than zero").format(m.idx, m.item_code), m.idx)
	if flt(m.waste_percent) < 0 or flt(m.waste_percent) >= 100:
		msgs.error("materials", _("Row {0}: waste % must be between 0 and 100").format(m.idx), m.idx)
	cf = rates.get_conversion_factor(m.item_code, m.uom, item.stock_uom)
	if not cf:
		msgs.error("materials", _("Row {0}: no UOM conversion from {1} to stock UOM {2} for {3}").format(m.idx, m.uom, item.stock_uom, m.item_code), m.idx)
		cf = 1
	m.conversion_factor = cf
	if m.uom and _is_whole_uom(m.uom):
		mult = flt(doc_bom_qty(doc, m.line_id)) if (m.qty_basis or "Per Batch") == "Per Unit" else 1
		if _fractional(flt(m.qty) * mult * (1 + (flt(m.waste_percent) / 100 if settings.enable_wastage else 0))):
			msgs.error("materials", _("Row {0}: {1} must be a whole number of {2} per BOM batch – use another UOM or adjust qty").format(
				m.idx, m.item_code, m.uom), m.idx)
	if cint(m.is_manual_rate):
		m.rate_source = rates.MANUAL
		if flt(m.rate) <= 0:
			msgs.error("materials", _("Row {0}: manual rate for {1} must be greater than zero").format(m.idx, m.item_code), m.idx)
		return
	if refresh_rates or not m.rate_source:
		r = rates.get_material_rate(m.item_code, doc.company, m.uom, cf, doc.currency, settings)
		m.rate = r["rate"]
		m.rate_source = r["rate_source"]
		m.rate_as_of = r["rate_as_of"]
		m.rate_fetched_on = r["rate_fetched_on"]
		if r["stale"]:
			msgs.warning("materials", _("Row {0}: rate for {1} is older than {2} days").format(m.idx, m.item_code, settings.rate_stale_days), m.idx)
	if m.rate_source == rates.MISSING or flt(m.rate) <= 0:
		msgs.error("materials", _("Row {0}: Missing Cost – no estimation rate found for {1}. Enter a permitted manual rate or add a price.").format(m.idx, m.item_code), m.idx)


def _prepare_service(s, doc, settings, msgs, refresh_rates):
	item = frappe.get_cached_value("Item", s.item_code, ["item_name", "stock_uom", "description", "disabled", "has_variants", "is_stock_item", "is_purchase_item"], as_dict=True)
	if not item:
		msgs.error("services", _("Service item {0} does not exist").format(s.item_code), s.idx)
		return
	if item.disabled or item.has_variants:
		msgs.error("services", _("Service item {0} is disabled or a template").format(s.item_code), s.idx)
	if item.is_stock_item:
		msgs.error("services", _("Row {0}: {1} is a stock item – external services must be non-stock purchase items").format(s.idx, s.item_code), s.idx)
	elif not item.is_purchase_item:
		msgs.error("services", _("Row {0}: {1} is not marked as a purchase item").format(s.idx, s.item_code), s.idx)
	if not s.supplier:
		msgs.error("services", _("Row {0}: choose the supplier who performs {1}").format(s.idx, s.item_code), s.idx)
	elif not frappe.db.exists("Supplier", s.supplier):
		msgs.error("services", _("Row {0}: supplier {1} does not exist").format(s.idx, s.supplier), s.idx)
	s.currency = doc.currency
	s.item_name = item.item_name
	s.stock_uom = item.stock_uom
	s.uom = s.uom or item.stock_uom
	s.description = s.description or frappe.utils.strip_html(item.description or "")[:500]
	s.qty_basis = s.qty_basis or "Per Batch"
	if flt(s.qty) <= 0:
		msgs.error("services", _("Row {0}: quantity of {1} must be greater than zero").format(s.idx, s.item_code), s.idx)
	cf = rates.get_conversion_factor(s.item_code, s.uom, item.stock_uom)
	if not cf:
		msgs.error("services", _("Row {0}: no UOM conversion from {1} to {2} for {3}").format(s.idx, s.uom, item.stock_uom, s.item_code), s.idx)
		cf = 1
	s.conversion_factor = cf
	if cint(s.is_manual_rate):
		s.rate_source = rates.MANUAL
		if flt(s.rate) <= 0:
			msgs.error("services", _("Row {0}: supplier rate for {1} must be greater than zero").format(s.idx, s.item_code), s.idx)
		return
	if refresh_rates or not s.rate_source:
		r = rates.get_service_rate(s.item_code, s.supplier, doc.company, s.uom, cf, doc.currency, settings)
		s.rate = r["rate"]
		s.rate_source = r["rate_source"]
		s.rate_as_of = r["rate_as_of"]
		s.rate_fetched_on = r["rate_fetched_on"]
		if r["stale"]:
			msgs.warning("services", _("Row {0}: rate for {1} is older than {2} days – confirm with the supplier").format(
				s.idx, s.item_code, settings.service_rate_stale_days), s.idx)
	if s.rate_source == rates.MISSING or flt(s.rate) <= 0:
		msgs.error("services", _("Row {0}: Missing Cost – no rate found for {1} from {2}. Enter the supplier's quoted rate (manual).").format(
			s.idx, s.item_code, s.supplier or _("a supplier")), s.idx)


def _prepare_operation(op, doc, msgs):
	op.currency = doc.currency
	if not frappe.db.exists("Operation", op.operation):
		msgs.error("operations", _("Operation {0} does not exist").format(op.operation), op.idx)
		return
	if not op.workstation:
		op.workstation = frappe.get_cached_value("Operation", op.operation, "workstation")
	op.time_uom = op.time_uom or "Minutes"
	op.time_basis = op.time_basis or "Per Batch"
	if flt(op.time_value) <= 0:
		msgs.error("operations", _("Row {0}: planned time for {1} must be greater than zero").format(op.idx, op.operation), op.idx)
	if not cint(op.is_manual_rate):
		op.hour_rate = rates.get_workstation_rate(op.workstation)
	if flt(op.hour_rate) <= 0:
		msgs.error("operations", _("Row {0}: no hourly rate for {1} – set a Workstation rate or a permitted manual rate").format(op.idx, op.operation), op.idx)


def prepare(doc, settings=None, refresh_rates=True):
	"""Normalise, cost and classify every product line. Mutates `doc`; returns {line_id: messages}."""
	settings = settings or get_settings()
	precision = currency_precision()
	doc.currency = doc.currency or frappe.get_cached_value("Company", doc.company, "default_currency")
	all_messages = {}
	allowed = set(settings.allowed_item_groups)

	for idx, p in enumerate(doc.products, start=1):
		p.idx = idx
		p.currency = doc.currency
		p.line_id = p.line_id or uuid.uuid4().hex
		msgs = costing.Messages()
		materials = rows_for(doc, "materials", p.line_id)
		operations = rows_for(doc, "operations", p.line_id)
		services = rows_for(doc, "services", p.line_id)
		for i, sv in enumerate(services, start=1):
			sv.idx = sv.idx or i
		for i, m in enumerate(materials, start=1):
			m.idx = m.idx or i
		for i, op in enumerate(operations, start=1):
			op.idx = op.idx or i

		incomplete = []
		if not p.item_group:
			incomplete.append(_("Item Group"))
		else:
			ig = frappe.get_cached_value("Item Group", p.item_group, ["is_group"], as_dict=True)
			if not ig:
				msgs.error("item_group", _("Item Group {0} does not exist").format(p.item_group))
			elif ig.is_group:
				msgs.error("item_group", _("{0} is a group – choose a leaf Item Group").format(p.item_group))
			elif allowed and p.item_group not in allowed:
				msgs.error("item_group", _("Item Group {0} is not allowed for estimated products").format(p.item_group))
		if not frappe.utils.strip_html(p.description or "").strip():
			incomplete.append(_("Customer-visible scope"))
		if flt(p.quote_qty) <= 0:
			incomplete.append(_("Quotation Qty"))
		if not materials and not services:
			incomplete.append(_("Raw materials or external services"))
		if settings.require_operations and not operations:
			incomplete.append(_("Operations"))

		p.description = sanitize_html(p.description or "")
		p.attachments = normalize_attachments(p.attachments)
		if not p.image:
			first_image = next((a["url"] for a in json.loads(p.attachments or "[]") if is_image(a["url"])), None)
			p.image = first_image
		p.stock_uom = p.stock_uom or settings.default_stock_uom
		p.sales_uom = p.sales_uom or p.stock_uom
		if p.sales_uom == p.stock_uom:
			p.uom_conversion_factor = 1
		elif flt(p.uom_conversion_factor) <= 0:
			msgs.error("uom_conversion_factor", _("Enter how many {0} make one {1}").format(p.stock_uom, p.sales_uom))
		p.bom_qty = flt(p.bom_qty) or 1
		if p.sales_uom and _is_whole_uom(p.sales_uom) and _fractional(flt(p.quote_qty)):
			msgs.error("quote_qty", _("Quotation qty must be a whole number of {0}").format(p.sales_uom))
		if p.stock_uom and _is_whole_uom(p.stock_uom) and _fractional(p.bom_qty):
			msgs.error("bom_qty", _("BOM output qty must be a whole number of {0}").format(p.stock_uom))
		if p.pricing_mode not in ("Target Margin", "Markup", "Selling Rate"):
			p.pricing_mode = settings.default_pricing_mode
		if p.target_margin is None or p.target_margin == "":
			p.target_margin = settings.default_target_margin
		if p.markup is None or p.markup == "":
			p.markup = settings.default_markup

		for m in materials:
			_prepare_material(m, doc, settings, msgs, refresh_rates)
		for op in operations:
			_prepare_operation(op, doc, msgs)
		for sv in services:
			_prepare_service(sv, doc, settings, msgs, refresh_rates)

		calc = costing.compute_product(p, materials, operations, settings, precision, services)
		msgs.items.extend(calc.items)

		group_name = frappe.get_cached_value("Item Group", p.item_group, "item_group_name") if p.item_group else ""
		p.proposed_item_name = identity.propose_item_name(p, group_name, settings.item_name_max_length)
		p.scope_fingerprint = identity.scope_fingerprint(p, materials, operations, services)
		p.has_missing_cost = 1 if any(
			(m.rate_source == rates.MISSING or flt(m.rate) <= 0) for m in materials
		) or any(flt(op.hour_rate) <= 0 for op in operations) or any(
			(sv.rate_source == rates.MISSING or flt(sv.rate) <= 0) for sv in services
		) else 0

		if incomplete:
			msgs.items.insert(0, {"level": "error", "field": "incomplete", "row": None,
				"message": _("Incomplete: {0}").format(", ".join(incomplete))})
		if p.item_code and p.bom_no and doc.status == "Generated":
			p.line_status = "Generated"
		elif incomplete:
			p.line_status = "Incomplete"
		elif msgs.has_errors:
			p.line_status = "Needs Revision"
		else:
			p.line_status = "Ready"
		p.validation_messages = json.dumps(msgs.items) if msgs.items else ""
		all_messages[p.line_id] = msgs.items

	_check_requirements(doc, all_messages)
	costing.compute_totals(doc, precision)
	return all_messages


def _check_requirements(doc, all_messages):
	from armoplast.estimation import requirements

	if not any(p.opportunity_requirement for p in doc.products):
		return
	requirements.check_lines(doc, all_messages)
	for p in doc.products:
		if not p.opportunity_requirement:
			continue
		msgs = all_messages.get(p.line_id) or []
		p.validation_messages = json.dumps(msgs) if msgs else ""
		if p.line_status == "Ready" and any(m["level"] == "error" for m in msgs):
			p.line_status = "Needs Revision"


# --------------------------------------------------------------------------- overrides / audit
def check_overrides(doc):
	"""Role-gate and audit manual rate and item-name overrides that are new or changed."""
	from armoplast.estimation.audit import log_event

	settings = get_settings()
	before = doc.get_doc_before_save() if not doc.is_new() else None
	old_rates = {}
	old_manual = Counter()
	old_names = {}

	def rate_signature(table, row):
		# idx is global to a child table, so inserting/replacing another product's rows can
		# move an unchanged manual rate. Match by product, target and rate context instead.
		# Count occurrences: duplicating an existing rate still needs override permission.
		if table == "operations":
			return (table, row.line_id, row.get("operation"), row.get("workstation"), flt(row.get("hour_rate")))
		return (table, row.line_id, row.get("item_code"), row.get("uom"),
			row.get("supplier") if table == "services" else None, flt(row.get("rate")))

	if before:
		for table in ("materials", "operations", "services"):
			for r in before.get(table) or []:
				key = (table, r.line_id, r.get("item_code") or r.get("operation"), r.idx)
				old_rates[key] = (cint(r.is_manual_rate), flt(r.get("hour_rate") if table == "operations" else r.get("rate")))
				if cint(r.is_manual_rate):
					old_manual[rate_signature(table, r)] += 1
		old_names = {p.line_id: p.item_name_override for p in before.products}

	events = []
	for table in ("materials", "operations", "services"):
		for r in doc.get(table) or []:
			if not cint(r.is_manual_rate):
				continue
			value = flt(r.get("hour_rate") if table == "operations" else r.get("rate"))
			key = (table, r.line_id, r.get("item_code") or r.get("operation"), r.idx)
			signature = rate_signature(table, r)
			if old_manual[signature]:
				old_manual[signature] -= 1
				continue
			if not user_has_role(settings.rate_override_role):
				frappe.throw(
					_("Manual rate for {0} requires the {1} role").format(r.get("item_code") or r.get("operation"), settings.rate_override_role),
					frappe.PermissionError,
				)
			events.append(("Rate Override", r.line_id, {"table": table, "row": r.idx, "target": r.get("item_code") or r.get("operation"),
				"workstation": r.get("workstation"), "rate": value, "previous": old_rates.get(key)}))
	for p in doc.products:
		if p.item_name_override and p.item_name_override != old_names.get(p.line_id):
			if not user_has_role(settings.name_override_role):
				frappe.throw(_("Item name override requires the {0} role").format(settings.name_override_role), frappe.PermissionError)
			events.append(("Name Override", p.line_id, {"name": p.item_name_override, "proposed": p.proposed_item_name}))
	doc.flags.armo_audit_events = events


# --------------------------------------------------------------------------- serialisation
def serialize(doc, messages=None, settings=None):
	settings = settings or get_settings()
	data = doc.as_dict(convert_dates_to_str=True)
	data["is_new"] = doc.is_new() or not doc.name
	from armoplast.estimation.generation import plan_line

	code_preview = {}
	pending = []
	for p in doc.products:
		if p.item_code:
			continue
		if p.prev_item_code and p.scope_fingerprint:  # revision line: show the Item it will keep, if any
			step = plan_line(p, settings)
			if step.get("item"):
				code_preview[p.line_id] = step["item"]
				continue
		pending.append(p)
	previews = identity.preview_item_codes(settings.item_code_series, len(pending)) if pending else []
	for p, code in zip(pending, previews):
		code_preview[p.line_id] = code
	data["item_code_preview"] = code_preview
	data["messages"] = messages if messages is not None else {
		p.line_id: json.loads(p.validation_messages) if p.validation_messages else [] for p in doc.products
	}
	data["revision_chain"] = revision_chain(doc)
	data["can_generate"] = doc.status not in LOCKED_STATUSES and bool(doc.products) and all(p.line_status == "Ready" for p in doc.products)
	data["locked"] = doc.status in LOCKED_STATUSES
	if doc.status == "Generated" and doc.quotation:
		from armoplast.estimation.generation import ordered_quotation_info

		tip, sos, is_ordered = ordered_quotation_info(doc.quotation)
		data["active_quotation"] = tip
		data["ordered_sales_orders"] = sos
		data["is_quotation_ordered"] = is_ordered
	return data


# --------------------------------------------------------------------------- revisions
def create_revision(name):
	from armoplast.estimation.audit import log_event
	from armoplast.estimation.generation import ordered_quotation_info

	src = frappe.get_doc(DOCTYPE, name)
	src.check_permission("write")
	if src.status != "Generated":
		frappe.throw(_("Only a generated estimation can be revised – edit the draft directly instead"))
	tip, sos, is_ordered = ordered_quotation_info(src.quotation)
	if is_ordered:
		so_label = ", ".join(sos) if sos else _("Ordered")
		frappe.throw(
			_("Quotation {0} is already ordered ({1}). Revision is not possible — please cancel the Sales Order first.").format(tip, so_label),
			frappe.ValidationError,
			title=_("Quotation Already Ordered"),
		)
	new = frappe.copy_doc(src, ignore_no_copy=False)
	new.status = "Draft"
	new.revision = cint(src.revision) + 1
	new.previous_revision = src.name
	new.quotation = new.generated_by = new.generated_on = new.idempotency_key = new.generation_summary = None
	new.valid_till = None  # re-filled from settings: a revised quote gets a fresh validity period
	for p in new.products:
		p.prev_item_code = p.item_code
		p.prev_bom_no = p.bom_no
		p.prev_fingerprint = p.scope_fingerprint
		p.item_code = p.bom_no = p.generation_action = None
	new.insert()
	src.db_set("status", "Revised")
	log_event("Revision Created", new.name, {"from": src.name, "revision": new.revision}, reference_doctype=DOCTYPE, reference_name=src.name)
	return new
