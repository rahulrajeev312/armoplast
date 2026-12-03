"""Quick Time Entry: fill and submit all Job Cards of a Work Order from a few workstation totals.

The supervisor enters, per workstation, the total time spent (and optionally who worked).  The time is
split across that workstation's job cards in proportion to their planned time, laid out as back-to-back
time logs ending at "finished at", and every card is saved/submitted through the standard Job Card
document – all ERPNext validations (sequence, quantities, material transfer, overlaps) still apply.

Design notes
* Employees go into the Job Card header ``employee`` multi-select, not on the time-log rows.  ERPNext's
  "employee is working on another workstation" check only looks at time-log employees, so several draft
  cards with the same people do not block each other.
* Each slot is moved earlier until it does not overlap existing time logs on the same workstation, so
  entering several Work Orders for the same day does not trip ERPNext's capacity/overlap check.
"""

import json
from datetime import timedelta

import frappe
from frappe import _
from frappe.utils import cint, flt, get_datetime, now_datetime

JC = "Job Card"


# --------------------------------------------------------------------------- pure helpers
def allocate(planned, total_minutes, overrides=None):
	"""Split `total_minutes` over cards proportionally to `planned` ({card: minutes}).

	Equal split when nothing is planned.  Overridden cards keep their value; the rest share what is left.
	Values are rounded to 0.1 min and the rounding remainder goes to the last card, so the sum is exact."""
	overrides = {k: flt(v) for k, v in (overrides or {}).items() if k in planned and v not in (None, "")}
	cards = list(planned)
	if not cards:
		return {}
	total = max(flt(total_minutes), 0)
	fixed = sum(overrides.values())
	free = [c for c in cards if c not in overrides]
	remaining = max(total - fixed, 0)
	weights = {c: max(flt(planned[c]), 0) for c in free}
	wsum = sum(weights.values())
	out = dict(overrides)
	for c in free:
		share = weights[c] / wsum if wsum > 0 else 1 / len(free)
		out[c] = round(remaining * share, 1)
	if free:
		out[free[-1]] = round(out[free[-1]] + (remaining - sum(out[c] for c in free)), 1)
	return {c: out[c] for c in cards}


# --------------------------------------------------------------------------- read
def _open_cards(work_order):
	cards = frappe.get_all(JC, filters={"work_order": work_order, "docstatus": 0},
		fields=["name", "operation", "workstation", "sequence_id", "operation_id", "for_quantity", "total_completed_qty",
			"total_time_in_mins", "transferred_qty", "status", "is_corrective_job_card"],
		order_by="sequence_id asc, creation asc")
	op_rows = {r.name: r for r in frappe.get_all("Work Order Operation", filters={"parent": work_order},
		fields=["name", "idx", "time_in_mins", "sequence_id"])}
	for c in cards:
		op = op_rows.get(c.operation_id) or {}
		c.planned_minutes = flt(op.get("time_in_mins"))
		c.op_idx = cint(op.get("idx")) or 999
		c.remaining_qty = max(flt(c.for_quantity) - flt(c.total_completed_qty), 0)
		c.has_time = flt(c.total_time_in_mins) > 0
		c.needs_transfer = bool(frappe.db.exists("Job Card Item", {"parent": c.name})) and flt(c.transferred_qty) < flt(c.for_quantity)
		c.has_sub_operations = bool(frappe.db.exists("Job Card Operation", {"parent": c.name}))
	cards.sort(key=lambda c: (cint(c.sequence_id) or 0, c.op_idx, c.name))
	return cards


@frappe.whitelist()
def get_quick_entry(work_order):
	frappe.has_permission("Work Order", "read", work_order, throw=True)
	frappe.has_permission(JC, "read", throw=True)
	wo = frappe.db.get_value("Work Order", work_order, ["name", "production_item", "item_name", "qty", "docstatus", "status", "company"], as_dict=True)
	if not wo:
		frappe.throw(_("Work Order {0} not found").format(work_order))
	cards = _open_cards(work_order)
	groups = {}
	for c in cards:
		g = groups.setdefault(c.workstation or "", {"workstation": c.workstation, "cards": [], "planned_minutes": 0,
			"hour_rate": flt(frappe.get_cached_value("Workstation", c.workstation, "hour_rate")) if c.workstation else 0})
		g["cards"].append(c)
		g["planned_minutes"] += c.planned_minutes
	return {"work_order": wo, "cards": cards, "workstations": list(groups.values()),
		"can_submit": bool(frappe.has_permission(JC, "submit")), "now": str(now_datetime())}


# --------------------------------------------------------------------------- slotting
def _busy(workstation, start, end, exclude):
	"""Existing time logs on `workstation` overlapping [start, end) (other job cards, not cancelled)."""
	return frappe.db.sql(
		"""select min(l.from_time) as first_start from `tabJob Card Time Log` l join `tabJob Card` j on j.name = l.parent
		where l.parenttype = 'Job Card' and l.parentfield = 'time_logs' and j.workstation = %s and j.docstatus < 2
		and j.name not in %s and l.from_time < %s and l.to_time > %s""",
		(workstation, tuple(exclude) or ("",), end, start), as_dict=True)[0].first_start


def _slot(workstation, end, minutes, exclude):
	"""Latest [start, end) of `minutes` ending at or before `end` that is free on the workstation."""
	end = get_datetime(end)
	for _guard in range(100):
		start = end - timedelta(minutes=flt(minutes))
		clash = _busy(workstation, start, end, exclude) if workstation else None
		if not clash:
			return start, end
		end = get_datetime(clash)
	frappe.throw(_("Could not find a free time slot on {0} – choose an earlier 'finished at'").format(workstation))


# --------------------------------------------------------------------------- apply
@frappe.whitelist(methods=["POST"])
def apply_quick_entry(work_order, payload):
	"""payload: {finished_at, submit, workstations: [{workstation, total_minutes, employees[], completed_qty, overrides{card: min}, skip}]}"""
	frappe.has_permission("Work Order", "read", work_order, throw=True)
	frappe.has_permission(JC, "write", throw=True)
	data = frappe._dict(json.loads(payload) if isinstance(payload, str) else payload)
	submit = cint(data.get("submit", 1))
	if submit:
		frappe.has_permission(JC, "submit", throw=True)
	if frappe.db.get_value("Work Order", work_order, "docstatus") != 1:
		frappe.throw(_("Work Order {0} must be submitted first").format(work_order))

	cards = _open_cards(work_order)
	by_ws = {}
	for c in cards:
		by_ws.setdefault(c.workstation or "", []).append(c)

	# 1. allocation per workstation
	plan = {}
	for w in data.get("workstations") or []:
		w = frappe._dict(w)
		ws_cards = by_ws.get(w.workstation or "", [])
		if w.get("skip") or not ws_cards:
			continue
		minutes = allocate({c.name: c.planned_minutes for c in ws_cards}, flt(w.total_minutes), w.get("overrides"))
		employees = [e for e in (w.get("employees") or []) if e]
		for c in ws_cards:
			qty = flt(w.completed_qty) if w.get("completed_qty") not in (None, "") else c.remaining_qty
			plan[c.name] = frappe._dict(minutes=flt(minutes.get(c.name)), employees=employees, qty=min(qty, c.remaining_qty) if qty else c.remaining_qty)

	selected = [c for c in cards if c.name in plan]
	if not selected:
		frappe.throw(_("Enter time for at least one workstation"))
	for c in selected:
		if plan[c.name].minutes <= 0 and not c.has_time:
			frappe.throw(_("{0} ({1}) has no time – enter the workstation's total time").format(c.name, c.operation))

	# 2. lay out the timeline backwards from finished_at, in reverse operation order
	finished_at = get_datetime(data.get("finished_at") or now_datetime())
	if finished_at > now_datetime() + timedelta(minutes=5):
		frappe.throw(_("'Finished at' cannot be in the future"))
	cursor = finished_at
	names = [c.name for c in cards]
	for c in reversed(selected):
		p = plan[c.name]
		if p.minutes > 0:
			p.start, p.end = _slot(c.workstation, cursor, p.minutes, names)
			cursor = p.start

	# 3. save / submit in operation order; one savepoint per card
	results, blocked = [], False
	for c in selected:
		p = plan[c.name]
		res = {"job_card": c.name, "operation": c.operation, "workstation": c.workstation, "minutes": p.minutes,
			"qty": p.qty, "status": None, "message": ""}
		sp = "armo_qjc_" + frappe.generate_hash(length=8)
		frappe.db.savepoint(sp)
		try:
			doc = frappe.get_doc(JC, c.name)
			doc.check_permission("write")
			if c.has_sub_operations:
				raise frappe.ValidationError(_("Has sub-operations – fill it in the Job Card form"))
			if not doc.wip_warehouse:
				# Work Orders that skip the WIP transfer leave their job cards without the (mandatory) WIP warehouse
				doc.wip_warehouse = _fallback_wip(work_order, doc.company)
			if p.minutes > 0:
				doc.append("time_logs", {"from_time": p.start, "to_time": p.end, "time_in_mins": p.minutes,
					"completed_qty": 0 if (blocked or not submit) else p.qty})
			elif submit and not blocked and doc.time_logs:
				doc.time_logs[-1].completed_qty = flt(doc.time_logs[-1].completed_qty) + p.qty
			if p.employees:
				have = {e.employee for e in doc.get("employee") or []}
				for emp in p.employees:
					if emp not in have:
						doc.append("employee", {"employee": emp})
			doc.save()
			if submit and not blocked:
				if c.needs_transfer:
					raise frappe.ValidationError(_("Materials must be transferred to WIP before this job card can be submitted"))
				doc.submit()
				res["status"] = "Submitted"
			else:
				res["status"] = "Saved"
				if submit and blocked:
					res["message"] = _("Time saved – not submitted because an earlier operation could not be submitted")
		except Exception as e:
			frappe.db.rollback(save_point=sp)
			res["status"] = "Failed"
			res["message"] = _strip(e)
			if "overlap" in res["message"].lower():
				res["message"] += " " + _("Try an earlier 'finished at'.")
			if submit:
				blocked = True  # later operations would break ERPNext's sequence rule
			frappe.clear_messages()
		results.append(res)

	return {
		"results": results,
		"submitted": sum(1 for r in results if r["status"] == "Submitted"),
		"saved": sum(1 for r in results if r["status"] == "Saved"),
		"failed": sum(1 for r in results if r["status"] == "Failed"),
		"total_minutes": sum(flt(r["minutes"]) for r in results if r["status"] != "Failed"),
	}


def _fallback_wip(work_order, company):
	wo = frappe.db.get_value("Work Order", work_order, ["wip_warehouse", "fg_warehouse", "source_warehouse"], as_dict=True) or {}
	return (wo.get("wip_warehouse")
		or frappe.db.get_single_value("Manufacturing Settings", "default_wip_warehouse")
		or frappe.db.get_value("Warehouse", {"company": company, "warehouse_name": "Work In Progress", "is_group": 0}, "name")
		or wo.get("source_warehouse") or wo.get("fg_warehouse"))


def _strip(e):
	from frappe.utils import strip_html

	if isinstance(e, frappe.MandatoryError):
		fields = str(e).split(":", 1)[-1].strip()
		labels = [frappe.get_meta(JC).get_label(f.strip()) for f in fields.split(",") if f.strip()]
		return _("Missing in the Job Card: {0}").format(", ".join(labels) or fields)
	msg = str(e) or e.__class__.__name__
	return strip_html(msg)[:500]
