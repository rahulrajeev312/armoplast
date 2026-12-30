"""Armoplast Production Schedule backend: date-filtered Work Order cards with SO delivery dates."""

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, get_datetime, getdate, nowdate


CLOSED_STATUSES = {"Completed", "Stopped", "Closed", "Cancelled"}


def _week_bounds(today_date):
	# ISO week: Monday (weekday=0) to Sunday (weekday=6)
	start = add_days(today_date, -today_date.weekday())
	end = add_days(start, 6)
	return getdate(start), getdate(end)


@frappe.whitelist()
def get_production_schedule(date_filter="this_week", from_date=None, to_date=None, status="open", search=None, item_type="all"):
	"""Return Work Orders (and Sample Requests) enriched with delivery dates and quick KPIs."""
	frappe.has_permission("Work Order", "read", throw=True)
	today_d = getdate(nowdate())
	week_start, week_end = _week_bounds(today_d)

	rows = frappe.get_list(
		"Work Order",
		filters={"docstatus": ("<", 2)},
		fields=[
			"name",
			"status",
			"docstatus",
			"production_item",
			"item_name",
			"qty",
			"produced_qty",
			"stock_uom",
			"bom_no",
			"company",
			"sales_order",
			"sales_order_item",
			"planned_start_date",
			"planned_end_date",
			"expected_delivery_date",
			"source_warehouse",
			"wip_warehouse",
			"fg_warehouse",
			"skip_transfer",
			"modified",
		],
		order_by="planned_start_date asc, expected_delivery_date asc, modified desc",
		page_length=0,
	)

	so_names = list({r.sales_order for r in rows if r.sales_order})
	so_map = (
		{
			s.name: s
			for s in frappe.get_all(
				"Sales Order",
				filters={"name": ("in", so_names)},
				fields=["name", "customer", "customer_name", "delivery_date"],
				page_length=0,
			)
		}
		if so_names
		else {}
	)

	so_item_names = list({r.sales_order_item for r in rows if r.sales_order_item})
	so_item_dates = (
		dict(
			frappe.get_all(
				"Sales Order Item",
				filters={"name": ("in", so_item_names)},
				fields=["name", "delivery_date"],
				as_list=True,
			)
		)
		if so_item_names
		else {}
	)

	wo_names = [r.name for r in rows]
	jc_counts = {}
	if wo_names:
		for jc in frappe.get_all(
			"Job Card",
			filters={"work_order": ("in", wo_names), "docstatus": ("<", 2)},
			fields=["work_order", "docstatus"],
			page_length=0,
		):
			entry = jc_counts.setdefault(jc.work_order, {"open": 0, "total": 0})
			entry["total"] += 1
			if jc.docstatus == 0:
				entry["open"] += 1

	kpis = {"this_week": 0, "in_process": 0, "overdue": 0, "unscheduled": 0}
	enriched = []

	for r in rows:
		so = so_map.get(r.sales_order) if r.sales_order else None
		so_del = so_item_dates.get(r.sales_order_item) or (so.delivery_date if so else None)
		start_d = getdate(r.planned_start_date) if r.planned_start_date else None
		end_d = getdate(r.planned_end_date) if r.planned_end_date else None
		exp_d = getdate(r.expected_delivery_date) if r.expected_delivery_date else None
		so_del_d = getdate(so_del) if so_del else None
		due_d = exp_d or so_del_d or end_d
		is_open = r.status not in CLOSED_STATUSES
		is_overdue = bool(is_open and due_d and due_d < today_d)

		if is_open:
			if start_d and week_start <= start_d <= week_end:
				kpis["this_week"] += 1
			if r.status == "In Process":
				kpis["in_process"] += 1
			if is_overdue:
				kpis["overdue"] += 1
			if not start_d:
				kpis["unscheduled"] += 1

		jc_info = jc_counts.get(r.name, {"open": 0, "total": 0})
		enriched.append(
			{
				"name": r.name,
				"status": r.status,
				"docstatus": r.docstatus,
				"production_item": r.production_item,
				"item_name": r.item_name or r.production_item,
				"qty": flt(r.qty),
				"produced_qty": flt(r.produced_qty),
				"remaining_qty": max(flt(r.qty) - flt(r.produced_qty), 0.0),
				"progress_pct": round((flt(r.produced_qty) / flt(r.qty) * 100.0), 1) if flt(r.qty) > 0 else 0.0,
				"stock_uom": r.stock_uom,
				"bom_no": r.bom_no,
				"company": r.company,
				"sales_order": r.sales_order or "",
				"customer": (so.customer if so else "") or "",
				"customer_name": (so.customer_name if so else "") or "",
				"planned_start_date": str(r.planned_start_date) if r.planned_start_date else "",
				"planned_end_date": str(r.planned_end_date) if r.planned_end_date else "",
				"planned_date_key": str(start_d) if start_d else "",
				"planned_start_day": str(start_d) if start_d else "",
				"expected_delivery_date": str(exp_d) if exp_d else "",
				"so_delivery_date": str(so_del_d) if so_del_d else "",
				"sales_order_delivery_date": str(so_del_d) if so_del_d else "",
				"skip_transfer": cint(r.skip_transfer),
				"source_warehouse": r.source_warehouse or "",
				"fg_warehouse": r.fg_warehouse or "",
				"open_job_cards": jc_info["open"],
				"total_job_cards": jc_info["total"],
				"is_overdue": is_overdue,
				"is_open": is_open,
			}
		)

	# Filter by status, date preset/range, and global search.
	status_key = (status or "open").strip().lower()
	preset = (date_filter or "this_week").strip().lower()
	from_d = getdate(from_date) if from_date else None
	to_d = getdate(to_date) if to_date else None
	q = (search or "").strip().lower()

	filtered = []
	for item in enriched:
		if status_key == "open" and not item["is_open"]:
			continue
		elif status_key == "draft" and item["docstatus"] != 0:
			continue
		elif status_key == "not_started" and item["status"] != "Not Started":
			continue
		elif status_key == "in_process" and item["status"] != "In Process":
			continue
		elif status_key == "completed" and item["status"] != "Completed":
			continue

		start_d = getdate(item["planned_date_key"]) if item["planned_date_key"] else None
		if preset == "today":
			if start_d != today_d:
				continue
		elif preset == "this_week":
			if not start_d or not (week_start <= start_d <= week_end):
				continue
		elif preset == "upcoming":
			if not start_d or start_d <= week_end:
				continue
		elif preset == "overdue":
			if not item["is_overdue"]:
				continue
		elif preset == "unscheduled":
			if start_d is not None:
				continue
		elif preset == "custom":
			if from_d and (not start_d or start_d < from_d):
				continue
			if to_d and (not start_d or start_d > to_d):
				continue

		if q:
			haystack = f"{item['name']} {item['sales_order']} {item['customer']} {item['customer_name']} {item['production_item']} {item['item_name']}".lower()
			if q not in haystack:
				continue

		filtered.append(item)

	sample_requests = _get_sample_cards(
		today_d, week_start, week_end, date_filter=preset, from_d=from_d, to_d=to_d, status_key=status_key, q=q
	)
	kpis["samples_open"] = sample_requests["open_count"]

	type_key = (item_type or "all").strip().lower()
	return {
		"work_orders": [] if type_key == "samples" else filtered,
		"sample_requests": [] if type_key == "orders" else sample_requests["items"],
		"kpis": kpis,
		"today": str(today_d),
		"week_start": str(week_start),
		"week_end": str(week_end),
	}


def _get_sample_cards(today_d, week_start, week_end, date_filter="this_week", from_d=None, to_d=None, status_key="open", q=""):
	if not frappe.db.table_exists("Armoplast Sample Request") or not frappe.has_permission("Armoplast Sample Request", "read"):
		return {"items": [], "open_count": 0}
	rows = frappe.get_list(
		"Armoplast Sample Request",
		filters={"docstatus": 1},
		fields=[
			"name", "title", "sample_type", "purpose", "source_doctype", "source_name",
			"customer_name", "party_name", "company", "sales_person", "request_date",
			"required_by", "production_status", "billing_status", "estimated_total_cost",
			"actual_total_cost", "maker", "inhouse_hours", "outsource_hours", "hours_spent", "opportunity",
			"quotation", "sales_order", "modified",
		],
		order_by="required_by asc, request_date asc, modified desc",
		page_length=0,
	)
	sr_names = [r.name for r in rows]
	item_titles = {}
	if sr_names:
		for it in frappe.get_all(
			"Armoplast Sample Request Item",
			filters={"parent": ("in", sr_names)},
			fields=["parent", "sample_title", "qty", "uom"],
			order_by="idx asc",
			page_length=0,
		):
			item_titles.setdefault(it.parent, []).append(it)

	open_statuses = {"Not Started", "Approved / Queued", "In Production"}
	open_count = 0
	out = []
	for r in rows:
		prod_status = r.production_status or "Approved / Queued"
		needs_billing = bool(
			r.sample_type in ("Paid", "Paid - Deductible", "Paid - Separate Invoice")
			and (r.billing_status or "To Invoice") == "To Invoice"
		)
		is_open = prod_status in open_statuses or needs_billing
		if is_open:
			open_count += 1
		req_d = getdate(r.required_by) if r.required_by else getdate(r.request_date)
		is_overdue = bool((prod_status in open_statuses) and r.required_by and getdate(r.required_by) < today_d)

		if status_key == "open" and not is_open:
			continue
		elif status_key == "in_process" and r.production_status != "In Production":
			continue
		elif status_key == "completed" and (r.production_status not in ("Ready", "Completed", "Dispatched", "Customer Approved") or needs_billing):
			continue
		elif status_key == "draft":
			continue

		if date_filter == "today" and req_d != today_d:
			continue
		elif date_filter == "this_week" and not (week_start <= req_d <= week_end):
			continue
		elif date_filter == "upcoming" and req_d <= week_end:
			continue
		elif date_filter == "overdue" and not is_overdue:
			continue
		elif date_filter == "unscheduled" and r.required_by:
			continue
		elif date_filter == "custom":
			if from_d and req_d < from_d:
				continue
			if to_d and req_d > to_d:
				continue

		sr_items = item_titles.get(r.name, [])
		summary = ", ".join(f"{it.sample_title} ({flt(it.qty)} {it.uom or ''})" for it in sr_items[:3])
		if q:
			hay = f"{r.name} {r.title} {r.customer_name} {r.sales_person} {r.source_name} {summary}".lower()
			if q not in hay:
				continue

		out.append({
			"is_sample": 1,
			"name": r.name,
			"title": r.title,
			"sample_type": r.sample_type,
			"purpose": r.purpose,
			"source_doctype": r.source_doctype,
			"source_name": r.source_name,
			"customer_name": r.customer_name or r.party_name or "",
			"company": r.company,
			"sales_person": r.sales_person,
			"request_date": str(r.request_date or ""),
			"required_by": str(r.required_by or ""),
			"planned_date_key": str(req_d) if req_d else "",
			"production_status": r.production_status or "Approved / Queued",
			"billing_status": r.billing_status or "",
			"estimated_total_cost": flt(r.estimated_total_cost),
			"actual_total_cost": flt(r.actual_total_cost),
			"hours_spent": flt(r.hours_spent),
			"item_summary": summary or r.title,
			"is_overdue": is_overdue,
			"is_open": is_open,
		})
	return {"items": out, "open_count": open_count}


@frappe.whitelist(methods=["POST"])
def update_work_order_dates(work_order, planned_start_date=None, planned_end_date=None, expected_delivery_date=None):
	"""Update planned start, planned end, and expected delivery dates on a Work Order."""
	frappe.has_permission("Work Order", "write", work_order, throw=True)
	doc = frappe.get_doc("Work Order", work_order)
	doc.check_permission("write")
	if doc.docstatus == 2:
		frappe.throw(_("Cancelled Work Orders cannot be rescheduled."))

	start_dt = planned_start_date or None
	end_dt = planned_end_date or None
	if start_dt and end_dt and get_datetime(end_dt) < get_datetime(start_dt):
		frappe.throw(_("Planned End Date cannot be before Planned Start Date."))
	exp_dt = getdate(expected_delivery_date) if expected_delivery_date else None

	if doc.docstatus == 0:
		doc.planned_start_date = start_dt
		doc.planned_end_date = end_dt
		doc.expected_delivery_date = exp_dt
		doc.save()
	else:
		doc.db_set(
			{
				"planned_start_date": start_dt,
				"planned_end_date": end_dt,
				"expected_delivery_date": exp_dt,
			}
		)
	return {
		"name": doc.name,
		"planned_start_date": str(doc.planned_start_date or ""),
		"planned_end_date": str(doc.planned_end_date or ""),
		"expected_delivery_date": str(doc.expected_delivery_date or ""),
	}
