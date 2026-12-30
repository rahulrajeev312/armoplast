import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, nowdate

from armoplast.estimation.settings import get_settings
from armoplast.samples import plan as sample_plan


def execute(filters=None):
	filters = frappe._dict(filters or {})
	columns = get_columns()
	data = get_data(filters)
	chart = get_chart(data)
	return columns, data, None, chart


def get_columns():
	s = get_settings()
	cols = [
		{"fieldname": "sales_person", "label": _("Sales Person"), "fieldtype": "Link", "options": "Sales Person", "width": 130},
		{"fieldname": "company", "label": _("Company"), "fieldtype": "Link", "options": "Company", "width": 160},
	]
	if cint(s.enable_salesperson_sample_plan):
		cols.extend([
			{"fieldname": "plan", "label": _("Plan"), "fieldtype": "Link", "options": "Armoplast Salesperson Sample Plan", "width": 120},
			{"fieldname": "free_budget", "label": _("Free Budget"), "fieldtype": "Currency", "width": 100},
		])
	cols.extend([
		{"fieldname": "total_samples", "label": _("Samples"), "fieldtype": "Int", "width": 75},
		{"fieldname": "free_count", "label": _("Free"), "fieldtype": "Int", "width": 65},
		{"fieldname": "free_cost", "label": _("Free Cost"), "fieldtype": "Currency", "width": 100},
	])
	if cint(s.enable_salesperson_sample_plan):
		cols.append({"fieldname": "remaining_budget", "label": _("Budget Left"), "fieldtype": "Currency", "width": 100})
	cols.extend([
		{"fieldname": "paid_billed", "label": _("Paid Billed"), "fieldtype": "Currency", "width": 100},
		{"fieldname": "deductible_billed", "label": _("Deductible Billed"), "fieldtype": "Currency", "width": 115},
		{"fieldname": "collected", "label": _("Collected"), "fieldtype": "Currency", "width": 95},
		{"fieldname": "credited", "label": _("Credited"), "fieldtype": "Currency", "width": 95},
		{"fieldname": "won_samples", "label": _("Won"), "fieldtype": "Int", "width": 65},
		{"fieldname": "conversion_pct", "label": _("Conv %"), "fieldtype": "Percent", "width": 80},
		{"fieldname": "won_order_value", "label": _("Won SO Value"), "fieldtype": "Currency", "width": 115},
	])
	return cols


def get_data(filters):
	conds = ["docstatus = 1"]
	params = {}
	if filters.get("company"):
		conds.append("company = %(company)s")
		params["company"] = filters.company
	if filters.get("from_date"):
		conds.append("request_date >= %(from_date)s")
		params["from_date"] = filters.from_date
	if filters.get("to_date"):
		conds.append("request_date <= %(to_date)s")
		params["to_date"] = filters.to_date
	if filters.get("sales_person"):
		conds.append("sales_person = %(sales_person)s")
		params["sales_person"] = filters.sales_person
	if filters.get("sample_type"):
		conds.append("sample_type = %(sample_type)s")
		params["sample_type"] = filters.sample_type

	rows = frappe.db.sql(
		f"""
		SELECT
			sales_person,
			company,
			sample_type,
			is_deductible,
			billing_status,
			outcome_status,
			sales_order,
			invoiced_amount,
			paid_amount,
			credited_amount,
			CASE WHEN actual_total_cost > 0 THEN actual_total_cost ELSE estimated_total_cost END AS eff_cost
		FROM `tabArmoplast Sample Request`
		WHERE {' AND '.join(conds)}
		""",
		params,
		as_dict=True,
	)

	groups = {}
	so_by_key = {}
	for r in rows:
		key = (r.sales_person or "Unassigned", r.company or "")
		g = groups.setdefault(
			key,
			{
				"sales_person": r.sales_person or "Unassigned",
				"company": r.company or "",
				"total_samples": 0,
				"free_count": 0,
				"free_cost": 0.0,
				"paid_billed": 0.0,
				"deductible_billed": 0.0,
				"collected": 0.0,
				"credited": 0.0,
				"won_samples": 0,
			},
		)
		g["total_samples"] += 1
		cost = flt(r.eff_cost)
		if r.sample_type == "Free":
			g["free_count"] += 1
			g["free_cost"] += cost
		elif r.sample_type == "Paid - Deductible" or (r.sample_type == "Paid - Separate Invoice" and cint(r.is_deductible)):
			g["deductible_billed"] += flt(r.invoiced_amount)
			g["collected"] += flt(r.paid_amount)
			g["credited"] += flt(r.credited_amount)
		elif r.sample_type in ("Paid", "Paid - Separate Invoice"):
			g["paid_billed"] += flt(r.invoiced_amount)
			g["collected"] += flt(r.paid_amount)
			g["credited"] += flt(r.credited_amount)
		if r.outcome_status == "Won / Ordered" or r.sales_order:
			g["won_samples"] += 1
			if r.sales_order:
				so_by_key.setdefault(key, set()).add(r.sales_order)

	all_sos = list({so for sos in so_by_key.values() for so in sos})
	so_totals = {}
	if all_sos:
		for s in frappe.get_all(
			"Sales Order",
			filters={"name": ("in", all_sos), "docstatus": 1},
			fields=["name", "base_net_total"],
		):
			so_totals[s.name] = flt(s.base_net_total)

	ref_date = getdate(filters.get("to_date") or nowdate())
	out = []
	for key, g in sorted(groups.items(), key=lambda x: (-x[1]["free_cost"], x[0][0])):
		p = sample_plan.find_active_plan(g["sales_person"], g["company"], ref_date)
		budget = flt(p.free_sample_budget) if p else 0.0
		g["plan"] = p.name if p else None
		g["free_budget"] = budget
		g["remaining_budget"] = max(budget - g["free_cost"], 0.0) if budget > 0 else 0.0
		g["conversion_pct"] = round(g["won_samples"] / g["total_samples"] * 100.0, 1) if g["total_samples"] else 0.0
		g["won_order_value"] = sum(so_totals.get(so, 0.0) for so in so_by_key.get(key, ()))
		out.append(g)
	return out


def get_chart(data):
	if not data:
		return None
	labels = [d["sales_person"] for d in data[:12]]
	return {
		"data": {
			"labels": labels,
			"datasets": [
				{"name": _("Free Cost"), "values": [flt(d["free_cost"]) for d in data[:12]]},
				{"name": _("Collected"), "values": [flt(d["collected"]) for d in data[:12]]},
				{"name": _("Credited"), "values": [flt(d["credited"]) for d in data[:12]]},
			],
		},
		"type": "bar",
	}
