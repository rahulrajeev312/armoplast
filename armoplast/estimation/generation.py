"""Transactional, idempotent generation of Items, BOMs and one draft Quotation.

Guarantees
	* Row lock on the estimation (SELECT ... FOR UPDATE) – concurrent clicks serialise; the
	  loser sees status Generated and receives the stored result instead of new documents.
	* Everything is created through Frappe document APIs inside one savepoint.  Any failure
	  rolls back every Item/BOM/Quotation written by this request; only the failure log is kept.
	* Existing BOMs are never modified.  Scope changes create a new BOM (or a new Item).
	* Real permission checks for Item, BOM and Quotation – no ignore_permissions.
"""

import json

import frappe
from frappe import _
from frappe.utils import add_days, cint, escape_html, flt, now_datetime, nowdate

from armoplast.estimation import identity, service
from armoplast.estimation.audit import log_event
from armoplast.estimation.context import get_opportunity_context
from armoplast.estimation.settings import get_settings

DOCTYPE = service.DOCTYPE
RM_COST_AS_PER = {"Price List": "Price List", "Valuation Rate": "Valuation Rate", "Last Purchase Rate": "Last Purchase Rate"}

NEW_ITEM = "New Item + BOM"
NEW_BOM = "New BOM on Existing Item"
REUSE = "Reused Item + BOM"


class GenerationBlocked(frappe.ValidationError):
	pass


# --------------------------------------------------------------------------- planning
def item_has_transactions(item_code):
	checks = (
		("Sales Order Item", {"item_code": item_code, "docstatus": ["<", 2]}),
		("Work Order", {"production_item": item_code, "docstatus": ["<", 2]}),
		("Stock Ledger Entry", {"item_code": item_code, "is_cancelled": 0}),
		("Delivery Note Item", {"item_code": item_code, "docstatus": ["<", 2]}),
		("Sales Invoice Item", {"item_code": item_code, "docstatus": ["<", 2]}),
	)
	return any(frappe.db.exists(dt, f) for dt, f in checks)


def _usable_bom(bom):
	if not bom:
		return False
	row = frappe.db.get_value("BOM", bom, ["docstatus", "is_active", "item"], as_dict=True)
	return bool(row and row.docstatus < 2 and row.is_active and not frappe.db.get_value("Item", row.item, "disabled"))


def plan_line(p, settings, created=None):
	"""Decide how one line becomes production masters. Pure read – creates nothing."""
	fp = p.scope_fingerprint
	created = created or {}
	if fp in created:  # identical scope already resolved earlier in this same estimation
		item, bom = created[fp]
		return {"action": REUSE, "item": item, "bom": bom, "reason": _("Identical to another line in this estimation")}

	if p.prev_item_code and frappe.db.exists("Item", p.prev_item_code) and not frappe.db.get_value("Item", p.prev_item_code, "disabled"):
		if p.prev_fingerprint == fp and _usable_bom(p.prev_bom_no):
			return {"action": REUSE, "item": p.prev_item_code, "bom": p.prev_bom_no, "reason": _("Scope unchanged since previous revision")}
		policy = settings.scope_change_policy
		if policy == "New BOM on Same Item" or (policy == "Auto" and not item_has_transactions(p.prev_item_code)):
			return {"action": NEW_BOM, "item": p.prev_item_code, "bom": None, "reason": _("Scope changed – new BOM version, previous BOM kept")}
		return {"action": NEW_ITEM, "item": None, "bom": None,
			"reason": _("Scope changed and previous Item already has orders/stock – new Item")}

	if settings.reuse_identical_scopes:
		boms = frappe.get_all(
			"BOM",
			filters={"armo_scope_fingerprint": fp, "docstatus": ["<", 2], "is_active": 1},
			fields=["name", "item"],
			order_by="creation desc",
			limit=5,
		)
		for b in boms:
			if _usable_bom(b.name) and frappe.db.get_value("Item", b.item, "item_group") == p.item_group:
				return {"action": REUSE, "item": b.item, "bom": b.name, "reason": _("Identical scope already exists")}
	return {"action": NEW_ITEM, "item": None, "bom": None, "reason": _("New production scope")}


def build_plan(doc, settings):
	plan, seen = {}, {}
	for p in doc.products:
		step = plan_line(p, settings, seen)
		if step["action"] == NEW_ITEM:
			seen[p.scope_fingerprint] = ("__pending__", None)
		plan[p.line_id] = step
	# lines identical to a *pending* new line will reuse what that line creates
	for step in plan.values():
		if step["item"] == "__pending__":
			step["item"] = None
	summary = {
		"new_items": sum(1 for s in plan.values() if s["action"] == NEW_ITEM),
		"reused_items": sum(1 for s in plan.values() if s["action"] in (REUSE, NEW_BOM)),
		"new_boms": sum(1 for s in plan.values() if s["action"] in (NEW_ITEM, NEW_BOM)),
		"reused_boms": sum(1 for s in plan.values() if s["action"] == REUSE),
		"quotations": 1,
	}
	return plan, summary


def missing_permissions(qplan=None):
	needed = [("Item", "create", None), ("BOM", "create", None), ("Quotation", "create", None)]
	if qplan and qplan["action"] == Q_UPDATE:
		needed.append(("Quotation", "write", qplan["previous"]))
	elif qplan and qplan["action"] == Q_AMEND and frappe.db.get_value("Quotation", qplan["previous"], "docstatus") == 1:
		needed.append(("Quotation", "cancel", qplan["previous"]))
	return [f"{dt} ({ptype}{' ' + name if name else ''})" for dt, ptype, name in needed if not frappe.has_permission(dt, ptype, name)]


def preview(name):
	doc = frappe.get_doc(DOCTYPE, name)
	doc.check_permission("read")
	settings = get_settings()
	messages = service.prepare(doc, settings)
	plan, summary = build_plan(doc, settings)
	qplan = plan_quotation(doc)
	return {
		"summary": summary,
		"quotation": qplan,
		"lines": [
			{"line_id": p.line_id, "idx": p.idx, "name": p.proposed_item_name, "status": p.line_status, **plan[p.line_id]}
			for p in doc.products
		],
		"messages": messages,
		"missing_permissions": missing_permissions(qplan),
		"status": doc.status,
	}


# --------------------------------------------------------------------------- creation
def _quote_description(p, settings):
	parts = [p.description or ""]
	if settings.include_specs_in_quote:
		spec = []
		dims = identity.dimensions_label(p)
		for label, value in ((_("Size"), dims), (_("Material"), p.material_spec), (_("Finish"), p.finish),
				(_("Engraving / Printing"), p.engraving), (_("Color"), p.color), (_("Other"), p.other_specs)):
			if value:
				spec.append(f"<b>{escape_html(label)}:</b> {escape_html(value)}")
		if spec:
			parts.append("<p>" + "<br>".join(spec) + "</p>")
	if settings.include_internal_notes_in_quote and p.internal_notes:
		parts.append(f"<p><i>{escape_html(p.internal_notes)}</i></p>")
	return "".join(parts)


def _spec_text(p):
	bits = [identity.dimensions_label(p), p.material_spec, p.finish, p.engraving, p.color, p.other_specs]
	text = " | ".join(b for b in bits if b)
	if p.internal_notes:
		text += ("\n" if text else "") + _("Manufacturing notes: {0}").format(p.internal_notes)
	return text


def _attach_image(file_url, item_code):
	"""Re-attach the estimation drawing to the Item under standard File access rules."""
	if not file_url:
		return
	src = frappe.db.get_value("File", {"file_url": file_url}, ["file_name", "is_private"], as_dict=True)
	if not src:
		return
	f = frappe.get_doc({
		"doctype": "File", "file_url": file_url, "file_name": src.file_name, "is_private": src.is_private,
		"attached_to_doctype": "Item", "attached_to_name": item_code,
	})
	f.insert()


def create_item(p, doc, settings):
	code = identity.allocate_item_code(settings.item_code_series)
	item = frappe.new_doc("Item")
	item.update({
		"item_code": code,
		"item_name": identity.final_item_name(p, settings.item_name_max_length),
		"item_group": p.item_group,
		"stock_uom": p.stock_uom,
		"description": p.description,
		"disabled": 0,
		"is_stock_item": 1,
		"include_item_in_manufacturing": 1,
		"is_sales_item": 1,
		"is_purchase_item": 0,
		"image": p.image,
		"armo_source_opportunity": doc.opportunity,
		"armo_source_estimation": doc.name,
		"armo_line_id": p.line_id,
		"armo_scope_fingerprint": p.scope_fingerprint,
		"armo_specification": _spec_text(p),
	})
	if p.sales_uom and p.sales_uom != p.stock_uom:
		item.append("uoms", {"uom": p.stock_uom, "conversion_factor": 1})
		item.append("uoms", {"uom": p.sales_uom, "conversion_factor": flt(p.uom_conversion_factor)})
	wh = settings.default_fg_warehouse
	if wh and frappe.db.get_value("Warehouse", wh, "company") == doc.company:
		item.append("item_defaults", {"company": doc.company, "default_warehouse": wh})
	item.insert()
	frappe.clear_document_cache("Item", item.name)
	if cint(frappe.db.get_value("Item", item.name, "disabled")):
		frappe.throw(_("Newly generated Item {0} is unexpectedly disabled.").format(item.name))
	urls = [p.image] + [a["url"] for a in json.loads(p.attachments or "[]")]
	for url in dict.fromkeys(u for u in urls if u):  # every drawing, de-duplicated, under standard File rules
		_attach_image(url, item.name)
	return item.name


def create_bom(p, doc, item_code, settings, warnings):
	materials = service.rows_for(doc, "materials", p.line_id)
	operations = service.rows_for(doc, "operations", p.line_id)
	bom = frappe.new_doc("BOM")
	has_default = frappe.db.get_value("Item", item_code, "default_bom")
	bom.update({
		"item": item_code,
		"company": doc.company,
		"quantity": flt(p.bom_qty),
		"currency": doc.currency,
		"rm_cost_as_per": RM_COST_AS_PER.get(settings.material_rate_source, "Valuation Rate"),
		"is_active": 1,
		# first BOM of an item, or a scope revision of an item that has no orders yet, becomes default
		"is_default": 1,
		"with_operations": 1 if operations else 0,
		"armo_source_estimation": doc.name,
		"armo_line_id": p.line_id,
		"armo_scope_fingerprint": p.scope_fingerprint,
	})
	if bom.rm_cost_as_per == "Price List":
		bom.buying_price_list = settings.rate_price_list
	if has_default and item_has_transactions(item_code):
		bom.is_default = 0
	for m in materials:
		bom.append("items", {
			"item_code": m.item_code,
			"qty": flt(m.batch_qty_with_waste),
			"uom": m.uom,
			"stock_uom": m.stock_uom,
			"conversion_factor": flt(m.conversion_factor) or 1,
			"rate": flt(m.rate),
			"description": m.description,
		})
	for sv in service.rows_for(doc, "services", p.line_id):
		# supplier-performed work: a non-stock service item whose cost rolls into the BOM cost
		bom.append("items", {
			"item_code": sv.item_code,
			"qty": flt(sv.batch_qty),
			"uom": sv.uom,
			"stock_uom": sv.stock_uom,
			"conversion_factor": flt(sv.conversion_factor) or 1,
			"rate": flt(sv.rate),
			"description": "{0} ({1})".format(sv.description or sv.item_name, sv.supplier),
			"armo_supplier": sv.supplier,
		})
	for seq, op in enumerate(operations, start=1):
		bom.append("operations", {
			"operation": op.operation,
			"workstation": op.workstation,
			"time_in_mins": flt(op.batch_minutes),
			"hour_rate": flt(op.hour_rate),
			"sequence_id": seq,
			"description": op.notes or op.operation,
		})
	bom.insert()
	if settings.bom_submit_policy == "Submit if Permitted" and frappe.has_permission("BOM", "submit", bom):
		bom.submit()
		log_event("BOM Submitted", doc.name, {"bom": bom.name}, line_id=p.line_id, reference_doctype="BOM", reference_name=bom.name)
	else:
		warnings.append(_("BOM {0} saved as Draft – it must be submitted by an authorised user before production").format(bom.name))
		log_event("BOM Left Draft", doc.name, {"bom": bom.name, "policy": settings.bom_submit_policy}, line_id=p.line_id,
			reference_doctype="BOM", reference_name=bom.name)
	return bom.name


# --------------------------------------------------------------------------- quotation
Q_CREATE = "Create"
Q_UPDATE = "Update Draft"
Q_AMEND = "Cancel & Amend"


def _latest_amended_quotation(quotation):
	"""Follow any manual ERPNext amendment chain (`amended_from`) forward to the tip Quotation."""
	current, seen = quotation, {quotation}
	for _i in range(50):
		children = frappe.get_all(
			"Quotation",
			filters={"amended_from": current},
			fields=["name", "docstatus"],
			order_by="docstatus asc, creation desc",
			limit=5,
		)
		nxt = next((c.name for c in children if c.name not in seen), None)
		if not nxt:
			break
		seen.add(nxt)
		current = nxt
	return current


def previous_quotation(doc):
	"""Latest Quotation in the amendment chain generated by previous revisions of this estimation."""
	rev_name, seen = doc.get("previous_revision"), set()
	while rev_name and rev_name not in seen and len(seen) < 50:
		seen.add(rev_name)
		row = frappe.db.get_value(DOCTYPE, rev_name, ["quotation", "previous_revision"], as_dict=True)
		if not row:
			break
		if row.quotation and frappe.db.exists("Quotation", row.quotation):
			return _latest_amended_quotation(row.quotation)
		rev_name = row.previous_revision
	return None


def ordered_quotation_info(quotation):
	"""Return (tip_quotation, submitted_sales_orders, is_ordered) for a Quotation chain."""
	if not quotation or not frappe.db.exists("Quotation", quotation):
		return None, [], False
	tip = _latest_amended_quotation(quotation)
	sos = frappe.get_all(
		"Sales Order Item",
		filters={"prevdoc_docname": tip, "docstatus": 1},
		pluck="parent",
		distinct=True,
	)
	q_row = frappe.db.get_value("Quotation", tip, ["docstatus", "status"], as_dict=True) or {}
	is_ordered = bool(sos) or (cint(q_row.get("docstatus")) == 1 and q_row.get("status") in ("Ordered", "Partially Ordered"))
	return tip, sos, is_ordered


def plan_quotation(doc):
	"""How a revision's Quotation is produced:
	draft previous Quotation -> updated in place; submitted/cancelled -> cancelled + amended (QTN-...-1);
	already ordered -> blocked until the submitted Sales Order is cancelled."""
	prev = previous_quotation(doc)
	if not prev:
		return {"action": Q_CREATE, "previous": None, "reason": None}
	docstatus = frappe.db.get_value("Quotation", prev, "docstatus")
	if docstatus == 0:
		return {"action": Q_UPDATE, "previous": prev, "reason": _("Draft Quotation {0} will be updated with this revision").format(prev)}
	_tip, sos, is_ordered = ordered_quotation_info(prev)
	if is_ordered:
		so_label = ", ".join(sos) if sos else _("Ordered")
		return {
			"action": Q_CREATE,
			"previous": prev,
			"blocked": True,
			"sales_orders": sos,
			"reason": _("Quotation {0} is already ordered ({1}). Revision is not possible — please cancel the Sales Order first.").format(prev, so_label),
		}
	if docstatus == 1:
		return {"action": Q_AMEND, "previous": prev, "reason": _("Submitted Quotation {0} will be cancelled and amended").format(prev)}
	return {"action": Q_AMEND, "previous": prev, "reason": _("Cancelled Quotation {0} will be amended").format(prev)}


def _estimation_rows(doc, settings):
	return [{
		"item_code": p.item_code,
		"item_name": frappe.db.get_value("Item", p.item_code, "item_name"),
		"description": _quote_description(p, settings),
		"qty": flt(p.quote_qty),
		"uom": p.sales_uom,
		"stock_uom": p.stock_uom,
		"conversion_factor": flt(p.uom_conversion_factor) or 1,
		"rate": flt(p.selling_rate),
		"image": p.image,
		"prevdoc_doctype": "Opportunity",
		"prevdoc_docname": doc.opportunity,
		"armo_line_id": p.line_id,
		"armo_bom_no": p.bom_no,
	} for p in doc.products]


MANUAL_ROW_SKIP = {"name", "idx", "parent", "parentfield", "parenttype", "doctype", "creation", "modified", "owner", "modified_by", "docstatus"}


def _fill_quotation(q, doc, settings, warnings):
	"""Header + rows from the estimation. Rows the user added by hand (no armo_line_id) are kept at the end."""
	manual = [{k: v for k, v in r.as_dict().items() if k not in MANUAL_ROW_SKIP} for r in (q.get("items") or []) if not r.get("armo_line_id") and r.get("item_code")]
	q.set("items", [])
	q.opportunity = doc.opportunity
	q.company = doc.company
	q.currency = doc.currency
	q.conversion_rate = 1
	q.ignore_pricing_rule = 1  # the estimator's explicit price must not be re-priced silently
	q.transaction_date = nowdate()
	q.set("payment_schedule", [])
	q.selling_price_list = doc.selling_price_list or q.selling_price_list
	valid_till = doc.valid_till
	if not valid_till or str(valid_till) < nowdate():
		valid_till = add_days(nowdate(), settings.quotation_validity_days or 30)
	q.valid_till = valid_till
	if doc.tc_name:
		q.tc_name = doc.tc_name
		q.terms = frappe.db.get_value("Terms and Conditions", doc.tc_name, "terms")
	q.armo_source_estimation = doc.name
	for row in _estimation_rows(doc, settings):
		q.append("items", row)
	for row in manual:
		q.append("items", row)
	if manual:
		warnings.append(_("Kept {0} manually added Quotation row(s) at the end: {1}").format(
			len(manual), ", ".join(r.get("item_code") for r in manual)))
	q.run_method("set_missing_values")
	q.run_method("calculate_taxes_and_totals")
	q.run_method("set_payment_schedule")
	_normalize_created_user(q, warnings)


def _verify_quotation(q, doc):
	by_line = {i.armo_line_id: i for i in q.items if i.armo_line_id}
	for p in doc.products:
		row = by_line.get(p.line_id)
		if not row or abs(flt(row.rate) - flt(p.selling_rate)) > 0.0001 or abs(flt(row.qty) - flt(p.quote_qty)) > 0.0001:
			frappe.throw(_("Quotation line for {0} did not keep the estimated rate/qty – generation aborted").format(p.item_code))



def _normalize_created_user(q, warnings):
	"""Normalize the optional site-specific Created field after Opportunity mapping."""
	field = q.meta.get_field("created")
	if not field or field.fieldtype != "Link" or field.options != "User":
		return
	value = q.get("created")
	if not value or frappe.db.exists("User", value):
		return

	# Opportunity may store a display name rather than the User document ID.
	full_name_field = q.meta.get_field("custom_created_full_name")
	if full_name_field and full_name_field.fieldtype in ("Data", "Small Text", "Read Only"):
		q.set("custom_created_full_name", value)

	matches = frappe.get_all("User", filters={"full_name": value}, pluck="name", limit_page_length=2)
	if len(matches) == 1:
		q.set("created", matches[0])
	elif field.reqd:
		frappe.throw(_("Created must reference a unique existing User. Please correct the source Opportunity."))
	else:
		q.set("created", None)
		warnings.append(_("Created could not be mapped to a unique User; the optional User link was left empty."))


def _latest_estimation_revision(estimation):
	current, seen = estimation, {estimation}
	for _i in range(50):
		nxt = frappe.db.get_value(DOCTYPE, {"previous_revision": current}, "name")
		if not nxt or nxt in seen:
			break
		seen.add(nxt)
		current = nxt
	return current


def block_direct_quotation_cancel(doc, method=None):
	"""Prevent direct cancellation of Quotations linked to Smart Estimation."""
	est = doc.get("armo_source_estimation")
	if not est or doc.flags.get("armo_allow_direct_cancel"):
		return
	target_est = _latest_estimation_revision(est) if frappe.db.exists(DOCTYPE, est) else est
	link = f'<a href="/app/smart-estimation/{escape_html(target_est)}">{escape_html(target_est)}</a>'
	frappe.throw(
		_("Quotation {0} is linked to Smart Estimation {1} and cannot be cancelled directly. Open Smart Estimation {2} and use <b>New Revision</b> instead.").format(
			escape_html(doc.name), escape_html(target_est), link
		),
		frappe.ValidationError,
		title=_("Direct Cancellation Not Allowed"),
	)


def create_quotation(doc, settings, qplan=None, warnings=None):
	"""Returns (quotation name, action actually taken). Everything runs inside the generation savepoint."""
	from erpnext.crm.doctype.opportunity.opportunity import make_quotation

	warnings = warnings if warnings is not None else []
	qplan = qplan or plan_quotation(doc)
	action, prev = qplan["action"], qplan.get("previous")
	if qplan.get("reason") and action == Q_CREATE and prev:
		warnings.append(qplan["reason"])

	if action == Q_UPDATE:
		q = frappe.get_doc("Quotation", prev)
		q.check_permission("write")
		_fill_quotation(q, doc, settings, warnings)
		q.save()
	elif action == Q_AMEND:
		old = frappe.get_doc("Quotation", prev)
		wf_name = (
			frappe.db.get_value("Workflow", {"document_type": "Quotation", "is_active": 1}, "name")
			if old.meta.has_field("workflow_state")
			else None
		)
		if old.docstatus == 1:
			old.check_permission("cancel")
			old.flags.armo_allow_direct_cancel = True
			old.cancel()
			if wf_name:
				cancelled_state = frappe.db.get_value(
					"Workflow Document State",
					{"parent": wf_name, "doc_status": "2"},
					"state",
					order_by="idx asc",
				)
				if cancelled_state:
					old.db_set("workflow_state", cancelled_state, update_modified=False)
		q = frappe.copy_doc(old)  # keeps party, address, taxes and terms the user set on the quote
		q.amended_from = old.name  # standard ERPNext amendment -> name becomes <old>-1, -2, ...
		q.armo_submitted_on = None  # copy_doc keeps no_copy fields; the amendment is submitted afresh
		q.docstatus = 0
		q.status = "Draft"
		if q.meta.has_field("workflow_state"):
			q.workflow_state = (
				frappe.db.get_value(
					"Workflow Document State",
					{"parent": wf_name, "doc_status": "0"},
					"state",
					order_by="idx asc",
				)
				if wf_name
				else None
			)
		_fill_quotation(q, doc, settings, warnings)
		q.insert()
	else:
		q = make_quotation(doc.opportunity)  # standard Opportunity -> Quotation mapping (party, contact, address)
		_fill_quotation(q, doc, settings, warnings)
		q.insert()
	_verify_quotation(q, doc)
	return q.name, action


# --------------------------------------------------------------------------- orchestration
def _blocking_report(doc, messages):
	lines = []
	for p in doc.products:
		errs = [m["message"] for m in messages.get(p.line_id, []) if m["level"] == "error"]
		if p.line_status != "Ready" or errs:
			label = escape_html(p.proposed_item_name or _("Line {0}").format(p.idx))
			lines.append(f"<li><b>#{p.idx} {label}</b> ({p.line_status}): {escape_html('; '.join(errs) or p.line_status)}</li>")
	return "<ul>" + "".join(lines) + "</ul>" if lines else ""


def _run(doc, idempotency_key):
	settings = get_settings()
	ctx = get_opportunity_context(doc.opportunity)  # permission-checked refresh
	if ctx.party_name != doc.party_name or ctx.company != doc.company:
		frappe.throw(_("Opportunity {0} party/company changed since this estimation was saved. Re-save the draft to refresh.").format(doc.opportunity), GenerationBlocked)
	if not doc.products:
		frappe.throw(_("Add at least one product before generating"), GenerationBlocked)

	messages = service.prepare(doc, settings)  # recompute everything server-side
	report = _blocking_report(doc, messages)
	if report:
		frappe.throw(_("Fix these lines before generating:") + report, GenerationBlocked, title=_("Generation blocked"))

	plan, summary = build_plan(doc, settings)
	warnings, created, lines = [], {}, []
	for p in doc.products:
		step = plan[p.line_id]
		if p.scope_fingerprint in created:
			step = {"action": REUSE, "item": created[p.scope_fingerprint][0], "bom": created[p.scope_fingerprint][1],
				"reason": _("Identical to another line in this estimation")}
		if step["action"] == REUSE:
			item_code, bom_no = step["item"], step["bom"]
		elif step["action"] == NEW_BOM:
			item_code = step["item"]
			bom_no = create_bom(p, doc, item_code, settings, warnings)
		else:
			item_code = create_item(p, doc, settings)
			bom_no = create_bom(p, doc, item_code, settings, warnings)
		created[p.scope_fingerprint] = (item_code, bom_no)
		p.item_code, p.bom_no, p.generation_action, p.line_status = item_code, bom_no, step["action"], "Generated"
		lines.append({"line_id": p.line_id, "idx": p.idx, "item_code": item_code, "bom_no": bom_no,
			"bom_docstatus": frappe.db.get_value("BOM", bom_no, "docstatus"), "action": step["action"], "reason": step["reason"]})

	qplan = plan_quotation(doc)
	if qplan.get("blocked"):
		frappe.throw(qplan["reason"], GenerationBlocked, title=_("Quotation Already Ordered"))
	quotation, q_action = create_quotation(doc, settings, qplan, warnings)
	result = {
		"estimation": doc.name,
		"quotation": quotation,
		"quotation_action": q_action,
		"previous_quotation": qplan.get("previous"),
		"lines": lines,
		"items": sorted({line["item_code"] for line in lines}),
		"boms": sorted({line["bom_no"] for line in lines}),
		"new_items": sum(1 for line in lines if line["action"] == NEW_ITEM),
		"new_boms": sum(1 for line in lines if line["action"] in (NEW_ITEM, NEW_BOM)),
		"warnings": warnings,
		"generated_by": frappe.session.user,
		"generated_on": str(now_datetime()),
	}
	doc.status = "Generated"
	doc.quotation = quotation
	doc.generated_by = frappe.session.user
	doc.generated_on = now_datetime()
	doc.idempotency_key = idempotency_key
	doc.generation_summary = json.dumps(result, indent=1, default=str)
	doc.flags.armo_generating = True
	doc.save()
	log_event("Generated", doc.name, result, reference_doctype="Quotation", reference_name=quotation)
	return result


def generate(name, idempotency_key=None):
	if not frappe.db.exists(DOCTYPE, name):
		frappe.throw(_("Estimation {0} not found").format(name), frappe.DoesNotExistError)
	frappe.has_permission(DOCTYPE, "write", name, throw=True)

	# serialise concurrent generation of the same estimation
	row = frappe.db.sql(
		f"select status, generation_summary from `tab{DOCTYPE}` where name=%s for update", name, as_dict=True
	)[0]
	if row.status == "Generated":
		result = json.loads(row.generation_summary or "{}")
		result["already_generated"] = True
		return result
	if row.status == "Revised":
		frappe.throw(_("Estimation {0} has already been revised – generate the latest revision instead").format(name), GenerationBlocked)

	qplan = plan_quotation(frappe._dict(previous_revision=frappe.db.get_value(DOCTYPE, name, "previous_revision")))
	if qplan.get("blocked"):
		frappe.throw(qplan["reason"], GenerationBlocked, title=_("Quotation Already Ordered"))
	missing = missing_permissions(qplan)
	if missing:
		frappe.throw(_("You are not permitted to generate: missing create permission for {0}").format(", ".join(missing)), frappe.PermissionError)

	frappe.db.savepoint("armo_generate")
	try:
		doc = frappe.get_doc(DOCTYPE, name)
		result = _run(doc, idempotency_key)
	except Exception as e:
		frappe.db.rollback(save_point="armo_generate")
		log_event("Generation Failed", name, {"error": str(e)[:2000], "type": type(e).__name__, "idempotency_key": idempotency_key})
		if not frappe.flags.in_test:
			frappe.db.commit()  # keep the failure log; every generated document was rolled back above
		raise
	result["already_generated"] = False
	return result


def linked_documents(name):
	doc = frappe.get_doc(DOCTYPE, name)
	doc.check_permission("read")
	out = {"estimation": name, "status": doc.status, "quotation": None, "lines": [], "sales_orders": [], "work_orders": [],
		"revisions": frappe.get_all(DOCTYPE, filters={"opportunity": doc.opportunity}, fields=["name", "revision", "status", "quotation"], order_by="revision desc")}
	if doc.quotation and frappe.has_permission("Quotation", "read", doc.quotation):
		out["quotation"] = frappe.db.get_value("Quotation", doc.quotation, ["name", "status", "docstatus", "grand_total", "currency"], as_dict=True)
		sos = frappe.get_all("Sales Order Item", filters={"prevdoc_docname": doc.quotation}, pluck="parent", distinct=True)
		out["sales_orders"] = [s for s in sos if frappe.has_permission("Sales Order", "read", s)]
		if out["sales_orders"]:
			out["work_orders"] = frappe.get_list("Work Order", filters={"sales_order": ["in", out["sales_orders"]]}, fields=["name", "bom_no", "production_item", "status"])
	for p in doc.products:
		out["lines"].append({
			"line_id": p.line_id, "idx": p.idx, "item_code": p.item_code, "bom_no": p.bom_no,
			"bom_docstatus": frappe.db.get_value("BOM", p.bom_no, "docstatus") if p.bom_no else None,
			"action": p.generation_action,
		})
	return out


__all__ = ["generate", "preview", "linked_documents", "plan_line", "build_plan", "cint"]
