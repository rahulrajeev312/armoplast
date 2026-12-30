"""Salesperson-wise Sample Plan, Free-sample quota checks, and manager approval workflow."""

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, now_datetime, nowdate

from armoplast.estimation.settings import get_settings, user_has_role

PLAN_DT = "Armoplast Salesperson Sample Plan"
SAMPLE_DT = "Armoplast Sample Request"
APPROVAL_ROLES = ("Sample Item Request Approval", "Armoplast Estimation Manager", "Sales Manager")


def has_sample_approval_role(user=None):
	return any(user_has_role(r, user) for r in APPROVAL_ROLES)


@frappe.whitelist()
def get_sample_settings():
	"""Safe subset of Armoplast Estimation Settings for Sample Request forms."""
	frappe.has_permission(SAMPLE_DT, "read", throw=True)
	s = get_settings()
	return {
		"enable_salesperson_sample_plan": cint(s.enable_salesperson_sample_plan),
		"enable_sample_margin_guard": cint(s.enable_sample_margin_guard),
		"enforce_so_margin_coverage": cint(s.enforce_so_margin_coverage),
		"default_paid_sample_rate": flt(s.default_paid_sample_rate),
	}


def find_active_plan(sales_person, company, on_date=None):
	if not sales_person or not company:
		return None
	d = getdate(on_date or nowdate())
	return frappe.db.get_value(
		PLAN_DT,
		{
			"enabled": 1,
			"sales_person": sales_person,
			"company": company,
			"from_date": ("<=", d),
			"to_date": (">=", d),
		},
		["name", "from_date", "to_date", "max_free_samples", "free_sample_budget", "max_cost_per_free_sample",
		 "min_net_margin_percent", "require_approval_over_budget"],
		as_dict=True,
		order_by="modified desc",
	)


@frappe.whitelist()
def evaluate_salesperson_plan(sales_person, company, on_date=None, additional_free_cost=0, sample_type="Free", exclude_name=None):
	"""Return Salesperson Sample Plan utilization and whether the request exceeds any quota/limit."""
	plan = find_active_plan(sales_person, company, on_date)
	out = {
		"plan": plan.name if plan else None,
		"from_date": str(plan.from_date) if plan else None,
		"to_date": str(plan.to_date) if plan else None,
		"max_free_samples": cint(plan.max_free_samples) if plan else 0,
		"free_sample_budget": flt(plan.free_sample_budget) if plan else 0.0,
		"max_cost_per_free_sample": flt(plan.max_cost_per_free_sample) if plan else 0.0,
		"min_net_margin_percent": flt(plan.min_net_margin_percent) if plan else None,
		"require_approval_over_budget": cint(plan.require_approval_over_budget) if plan else 0,
		"used_free_count": 0,
		"used_free_cost": 0.0,
		"remaining_free_budget": 0.0,
		"exceeds_quota": False,
		"reasons": [],
	}
	if not plan:
		return out

	rows = frappe.db.sql(
		f"""
		SELECT
			COUNT(*) AS cnt,
			COALESCE(SUM(CASE WHEN actual_total_cost > 0 THEN actual_total_cost ELSE estimated_total_cost END), 0) AS total_cost
		FROM `tab{SAMPLE_DT}`
		WHERE docstatus = 1
		  AND sample_type = 'Free'
		  AND sales_person = %s
		  AND company = %s
		  AND request_date BETWEEN %s AND %s
		  AND name != %s
		""",
		(sales_person, company, plan.from_date, plan.to_date, exclude_name or ""),
		as_dict=True,
	)
	used_count = cint(rows[0].cnt) if rows else 0
	used_cost = flt(rows[0].total_cost) if rows else 0.0
	out["used_free_count"] = used_count
	out["used_free_cost"] = used_cost
	if out["free_sample_budget"] > 0:
		out["remaining_free_budget"] = max(out["free_sample_budget"] - used_cost, 0.0)

	if sample_type != "Free":
		return out

	add_cost = flt(additional_free_cost)
	reasons = []
	if out["max_free_samples"] > 0 and (used_count + 1) > out["max_free_samples"]:
		reasons.append(
			_("Free sample count ({0} + 1) exceeds plan limit ({1}).").format(used_count, out["max_free_samples"])
		)
	if out["free_sample_budget"] > 0 and (used_cost + add_cost) > out["free_sample_budget"]:
		reasons.append(
			_("Free sample budget ({0:.2f} + {1:.2f}) exceeds plan budget ({2:.2f}).").format(
				used_cost, add_cost, out["free_sample_budget"]
			)
		)
	if out["max_cost_per_free_sample"] > 0 and add_cost > out["max_cost_per_free_sample"]:
		reasons.append(
			_("Sample cost ({0:.2f}) exceeds per-sample Free limit ({1:.2f}).").format(
				add_cost, out["max_cost_per_free_sample"]
			)
		)
	out["exceeds_quota"] = bool(reasons)
	out["reasons"] = reasons
	return out


def evaluate_for_doc(doc):
	if not cint(get_settings().enable_salesperson_sample_plan):
		doc.salesperson_plan = None
		doc.over_plan_quota = 0
		doc.plan_check_note = _("Salesperson Sample Plan checks are disabled in Armoplast Estimation Settings.")
		return {"plan": None, "exceeds_quota": False, "require_approval_over_budget": 0, "reasons": []}

	sample_cost = flt(doc.actual_total_cost) or flt(doc.estimated_total_cost)
	res = evaluate_salesperson_plan(
		doc.sales_person,
		doc.company,
		doc.request_date,
		additional_free_cost=sample_cost,
		sample_type=doc.sample_type,
		exclude_name=doc.name,
	)
	doc.salesperson_plan = res["plan"]
	doc.over_plan_quota = 1 if res["exceeds_quota"] else 0
	if res["plan"]:
		summary = _("Plan {0}: Free used {1}{2}, Cost {3:.2f}{4}").format(
			res["plan"],
			res["used_free_count"],
			f"/{res['max_free_samples']}" if res["max_free_samples"] else "",
			res["used_free_cost"],
			f"/{res['free_sample_budget']:.2f}" if res["free_sample_budget"] else "",
		)
		if res["reasons"]:
			summary = summary + " — " + " ".join(res["reasons"])
		doc.plan_check_note = summary
	else:
		doc.plan_check_note = _("No active Salesperson Sample Plan for {0} ({1}).").format(
			doc.sales_person or "-", doc.company or "-"
		)
	return res


def enforce_before_submit(doc):
	if not cint(get_settings().enable_salesperson_sample_plan):
		doc.approval_status = "Approved"
		doc.approved_by = doc.approved_by or frappe.session.user
		doc.approved_on = doc.approved_on or now_datetime()
		return
	res = evaluate_for_doc(doc)
	if doc.sample_type == "Free" and res["exceeds_quota"] and res["require_approval_over_budget"]:
		if doc.approval_status == "Approved":
			return
		if has_sample_approval_role():
			doc.approval_status = "Approved"
			doc.approved_by = frappe.session.user
			doc.approved_on = now_datetime()
			return
		frappe.db.set_value(SAMPLE_DT, doc.name, "approval_status", "Pending Approval", update_modified=False)
		frappe.throw(
			_("Cannot submit Free Sample Request: {0} Manager approval (Sample Item Request Approval) is required.").format(
				" ".join(res["reasons"])
			),
			title=_("Sample Quota Exceeded"),
		)
	if doc.approval_status in (None, "", "Draft", "Pending Approval"):
		doc.approval_status = "Approved"
		doc.approved_by = doc.approved_by or frappe.session.user
		doc.approved_on = doc.approved_on or now_datetime()


@frappe.whitelist(methods=["POST"])
def approve_sample_request(name, override_reason=None, submit=0):
	if not has_sample_approval_role():
		frappe.throw(_("You need Sample Item Request Approval, Armoplast Estimation Manager, or Sales Manager role."), frappe.PermissionError)
	doc = frappe.get_doc(SAMPLE_DT, name)
	doc.check_permission("write")
	doc.approval_status = "Approved"
	doc.approved_by = frappe.session.user
	doc.approved_on = now_datetime()
	if override_reason:
		doc.override_reason = override_reason
	if doc.docstatus == 0:
		doc.save()
		if cint(submit):
			doc.submit()
	else:
		doc.db_set(
			{
				"approval_status": doc.approval_status,
				"approved_by": doc.approved_by,
				"approved_on": doc.approved_on,
				"override_reason": doc.override_reason,
			},
			update_modified=False,
		)
	return doc.as_dict()


@frappe.whitelist(methods=["POST"])
def reject_sample_request(name, reason=None):
	if not has_sample_approval_role():
		frappe.throw(_("You need Sample Item Request Approval, Armoplast Estimation Manager, or Sales Manager role."), frappe.PermissionError)
	doc = frappe.get_doc(SAMPLE_DT, name)
	doc.check_permission("write")
	if doc.docstatus != 0:
		frappe.throw(_("Only draft Sample Requests can be rejected."))
	doc.approval_status = "Rejected"
	if reason:
		doc.override_reason = reason
	doc.save()
	return doc.as_dict()
