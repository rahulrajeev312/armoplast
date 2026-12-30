"""Production Sheet & Sample Sheet print context and PDF renderer (Armoplast Editorial .aq style)."""

import base64
import os
from urllib.parse import quote

import frappe
from frappe import _
from frappe.utils import cint, flt, format_date, format_datetime
from frappe.utils.pdf import get_pdf
from werkzeug.wrappers import Response


_FONT_CSS_CACHE = None


def _font_face_css():
	"""Browser @font-face rules serving bundled Lato fonts cleanly."""
	global _FONT_CSS_CACHE
	if _FONT_CSS_CACHE is not None:
		return _FONT_CSS_CACHE
	faces = (
		("Lato", "normal", 400, "Lato-Regular.ttf"),
		("Lato", "normal", 700, "Lato-Bold.ttf"),
		("Lato", "italic", 400, "Lato-Italic.ttf"),
		("Lato", "italic", 700, "Lato-BoldItalic.ttf"),
	)
	blocks = [
		f"@font-face {{ font-family: '{family}'; font-style: {style}; font-weight: {weight}; "
		f"src: url('/assets/armoplast/fonts/{filename}') format('truetype'); }}"
		for family, style, weight, filename in faces
		if os.path.exists(frappe.get_app_path("armoplast", "public", "fonts", filename))
	]
	_FONT_CSS_CACHE = "\n  ".join(blocks)
	return _FONT_CSS_CACHE


def _brand_logo_uri():
	path = frappe.get_app_path("armoplast", "public", "images", "armoplast_logo.png")
	if os.path.exists(path):
		with open(path, "rb") as f:
			return "data:image/png;base64," + base64.b64encode(f.read()).decode("ascii")
	return ""


def _fmt_mins(mins):
	m = flt(mins)
	if m <= 0:
		return "—"
	hrs = int(m // 60)
	rem = int(round(m % 60))
	if hrs and rem:
		return f"{hrs}h {rem:02d}m"
	if hrs:
		return f"{hrs}h 00m"
	return f"{rem}m"


def _fmt_hrs(mins):
	m = flt(mins)
	return f"{flt(m / 60.0, 2):g} hrs" if m > 0 else "—"


def _resolve_company_meta(company_name):
	info = (
		frappe.db.get_value("Company", company_name, ["tax_id", "phone_no", "email", "website"], as_dict=True)
		or {}
	)
	is_joinery = "laith" in (company_name or "").lower()
	return {
		"name": company_name or "",
		"tax_id": info.get("tax_id") or "",
		"phone_no": info.get("phone_no") or "",
		"email": info.get("email") or "",
		"website": info.get("website") or "",
		"is_joinery": is_joinery,
		"footer_tagline": "Armoplast · Est. 1995 · Dubai",
	}


def _actual_consumed_by_item(wo):
	"""Return {item_code: total_consumed_stock_qty} from submitted Manufacture Stock Entries (fallback: WO required_items)."""
	rows = frappe.db.sql(
		"""
		SELECT sed.item_code,
		       COALESCE(SUM(COALESCE(sed.transfer_qty, sed.qty * COALESCE(sed.conversion_factor, 1))), 0) AS consumed_qty
		FROM `tabStock Entry Detail` sed
		INNER JOIN `tabStock Entry` se ON se.name = sed.parent
		WHERE se.docstatus = 1
		  AND se.purpose = 'Manufacture'
		  AND se.work_order = %s
		  AND IFNULL(sed.s_warehouse, '') != ''
		GROUP BY sed.item_code
		""",
		(wo.name,),
		as_dict=True,
	)
	out = {r.item_code: flt(r.consumed_qty) for r in rows if r.item_code}
	if not out:
		for ri in wo.get("required_items") or []:
			if ri.item_code and flt(ri.consumed_qty) > 0:
				out[ri.item_code] = out.get(ri.item_code, 0.0) + flt(ri.consumed_qty)
	return out


def _resolve_pipeline(wo_docs):
	primary = wo_docs[0]
	so_name = next((w.sales_order for w in wo_docs if w.sales_order), None)
	so_doc = frappe.get_doc("Sales Order", so_name) if so_name and frappe.db.exists("Sales Order", so_name) else None

	quotation = None
	estimation = None
	opportunity = None
	sales_person = None
	customer_name = primary.get("customer_name") or primary.get("customer") or ""
	delivery_date = primary.get("expected_delivery_date")

	if so_doc:
		customer_name = so_doc.customer_name or so_doc.customer or customer_name
		delivery_date = so_doc.delivery_date or delivery_date
		estimation = so_doc.get("armo_source_estimation")
		quotation = next(
			(r.prevdoc_docname for r in (so_doc.get("items") or []) if r.get("prevdoc_docname")),
			None,
		)
		sales_person = so_doc.get("sales_person") or next(
			(t.sales_person for t in (so_doc.get("sales_team") or []) if t.sales_person),
			None,
		)

	if quotation and frappe.db.exists("Quotation", quotation):
		q_fields = ["opportunity", "armo_source_estimation"]
		if frappe.db.has_column("Quotation", "sales_person"):
			q_fields.append("sales_person")
		q_info = frappe.db.get_value("Quotation", quotation, q_fields, as_dict=True) or {}
		estimation = estimation or q_info.get("armo_source_estimation")
		opportunity = q_info.get("opportunity")
		sales_person = sales_person or q_info.get("sales_person")

	if estimation and not opportunity and frappe.db.exists("Armoplast Estimation", estimation):
		opportunity = frappe.db.get_value("Armoplast Estimation", estimation, "opportunity")

	if opportunity and not sales_person and frappe.db.exists("Opportunity", opportunity):
		if frappe.db.has_column("Opportunity", "sales_person"):
			sales_person = frappe.db.get_value("Opportunity", opportunity, "sales_person")

	if not sales_person and so_doc:
		from armoplast.samples.source import resolve_sales_person

		sales_person = resolve_sales_person(so_doc)

	starts = [w.planned_start_date for w in wo_docs if w.get("planned_start_date")]
	ends = [w.planned_end_date for w in wo_docs if w.get("planned_end_date")]

	return {
		"sales_order": so_name or "—",
		"quotation": quotation or "—",
		"estimation": estimation or "—",
		"opportunity": opportunity or "—",
		"customer_name": customer_name or "Internal / Stock",
		"sales_person": sales_person or "—",
		"plan_start": format_datetime(min(starts), "dd-MM-yyyy HH:mm") if starts else "—",
		"plan_end": format_datetime(max(ends), "dd-MM-yyyy HH:mm") if ends else "—",
		"delivery_date": format_date(delivery_date) if delivery_date else "—",
		"so_doc": so_doc,
	}


def get_production_print_context(work_order, scope="sales_order"):
	"""Build consolidated Production Sheet context for a Work Order (or its entire Sales Order)."""
	if not work_order or not frappe.db.exists("Work Order", work_order):
		frappe.throw(_("Work Order {0} not found").format(work_order), frappe.DoesNotExistError)
	frappe.has_permission("Work Order", "read", work_order, throw=True)

	primary_wo = frappe.get_doc("Work Order", work_order)
	primary_wo.check_permission("read")

	scope_key = (scope or "sales_order").strip().lower()
	wo_names = [primary_wo.name]
	so_wo_count = 1
	if primary_wo.sales_order:
		all_so_wos = frappe.get_all(
			"Work Order",
			filters={"sales_order": primary_wo.sales_order, "docstatus": ("<", 2)},
			fields=["name", "sales_order_item", "creation"],
			order_by="creation asc",
			page_length=0,
		)
		so_item_idx = {}
		for idx, it in enumerate(
			frappe.get_all(
				"Sales Order Item",
				filters={"parent": primary_wo.sales_order},
				fields=["name", "idx"],
				order_by="idx asc",
				page_length=0,
			)
		):
			so_item_idx[it.name] = cint(it.idx) or idx
		all_so_wos.sort(key=lambda r: (so_item_idx.get(r.sales_order_item, 9999), str(r.creation)))
		so_wo_count = len(all_so_wos) or 1
		if scope_key != "work_order" and all_so_wos:
			wo_names = [r.name for r in all_so_wos]

	wo_docs = [frappe.get_doc("Work Order", n) for n in wo_names]
	pipe = _resolve_pipeline(wo_docs)
	so_doc = pipe.pop("so_doc")
	so_items_by_name = {r.name: r for r in (so_doc.get("items") or [])} if so_doc else {}
	so_items_by_code = {}
	if so_doc:
		for r in so_doc.get("items") or []:
			so_items_by_code.setdefault(r.item_code, r)

	item_blocks = []
	ops_grouped = {}
	op_order = []

	for idx, wo in enumerate(wo_docs, start=1):
		so_row = so_items_by_name.get(wo.sales_order_item) or so_items_by_code.get(wo.production_item)
		desc = (so_row.description if so_row else None) or wo.description or frappe.db.get_value("Item", wo.production_item, "description") or ""
		item_title = wo.item_name or (so_row.item_name if so_row else None) or wo.production_item

		# Raw materials strictly scaled from BOM when present, fallback to WO required_items
		raw_materials = []
		is_completed = wo.docstatus == 1 and wo.status == "Completed"
		consumed_pool = _actual_consumed_by_item(wo) if is_completed else {}
		bom_doc = frappe.get_doc("BOM", wo.bom_no) if wo.bom_no and frappe.db.exists("BOM", wo.bom_no) else None
		scale = (flt(wo.qty) / flt(bom_doc.quantity)) if bom_doc and flt(bom_doc.quantity) > 0 else 1.0
		if bom_doc and bom_doc.items:
			same_code_counts = {}
			for bi in bom_doc.items:
				same_code_counts[bi.item_code] = same_code_counts.get(bi.item_code, 0) + 1
			seen_code_counts = {}
			for m_idx, bi in enumerate(bom_doc.items, start=1):
				seen_code_counts[bi.item_code] = seen_code_counts.get(bi.item_code, 0) + 1
				cf = flt(bi.conversion_factor) or 1.0
				planned_uom_qty = flt(flt(bi.qty) * scale, 3)
				if is_completed:
					avail_stock = flt(consumed_pool.get(bi.item_code, 0.0))
					is_last_occ = seen_code_counts[bi.item_code] >= same_code_counts[bi.item_code]
					take_stock = avail_stock if is_last_occ else min(avail_stock, flt(planned_uom_qty * cf))
					consumed_pool[bi.item_code] = max(0.0, avail_stock - take_stock)
					actual_qty = flt(take_stock / cf, 3)
				else:
					actual_qty = None
				raw_materials.append(
					{
						"idx": f"{m_idx:02d}",
						"item_code": bi.item_code,
						"item_name": bi.item_name or bi.item_code,
						"uom": bi.uom or bi.stock_uom or "Nos",
						"qty": planned_uom_qty,
						"actual_qty": actual_qty,
					}
				)
		elif wo.required_items:
			for m_idx, ri in enumerate(wo.required_items, start=1):
				if is_completed:
					avail_stock = flt(consumed_pool.pop(ri.item_code, flt(ri.consumed_qty)))
					actual_qty = flt(avail_stock, 3)
				else:
					actual_qty = None
				raw_materials.append(
					{
						"idx": f"{m_idx:02d}",
						"item_code": ri.item_code,
						"item_name": ri.item_name or ri.item_code,
						"uom": frappe.db.get_value("Item", ri.item_code, "stock_uom") or "Nos",
						"qty": flt(ri.required_qty, 3),
						"actual_qty": actual_qty,
					}
				)

		if is_completed and consumed_pool:
			for item_code, rem_qty in consumed_pool.items():
				if flt(rem_qty) <= 1e-6:
					continue
				item_info = frappe.db.get_value("Item", item_code, ["item_name", "stock_uom"], as_dict=True) or {}
				raw_materials.append(
					{
						"idx": f"{len(raw_materials) + 1:02d}",
						"item_code": item_code,
						"item_name": item_info.get("item_name") or item_code,
						"uom": item_info.get("stock_uom") or "Nos",
						"qty": 0.0,
						"actual_qty": flt(rem_qty, 3),
					}
				)

		item_blocks.append(
			{
				"idx": f"{idx:02d}",
				"work_order": wo.name,
				"bom_no": wo.bom_no or "—",
				"item_code": wo.production_item,
				"item_name": item_title,
				"description": desc,
				"qty": flt(wo.qty, 3),
				"uom": wo.stock_uom or "Nos",
				"status": "Draft" if wo.docstatus == 0 else ("Cancelled" if wo.docstatus == 2 else wo.status),
				"planned_start": format_datetime(wo.planned_start_date, "dd-MM-yyyy HH:mm") if wo.planned_start_date else "—",
				"planned_end": format_datetime(wo.planned_end_date, "dd-MM-yyyy HH:mm") if wo.planned_end_date else "—",
				"raw_materials": raw_materials,
			}
		)

		# Job Cards -> fallback Work Order Operations -> fallback scaled BOM Operations
		jcs = frappe.get_all(
			"Job Card",
			filters={"work_order": wo.name, "docstatus": ("<", 2)},
			fields=["name", "operation", "workstation", "time_required", "total_time_in_mins", "status"],
			order_by="creation asc",
			page_length=0,
		)
		item_label = f"{item_title} ({wo.name})"
		if jcs:
			op_rows = [
				{
					"operation": jc.operation or _("Operation"),
					"workstation": jc.workstation or "",
					"planned_mins": flt(jc.time_required),
					"actual_mins": flt(jc.total_time_in_mins),
					"jc_name": jc.name,
				}
				for jc in jcs
			]
		elif wo.operations:
			op_rows = [
				{
					"operation": op.operation or _("Operation"),
					"workstation": op.workstation or "",
					"planned_mins": flt(op.time_in_mins),
					"actual_mins": flt(op.actual_operation_time),
					"jc_name": None,
				}
				for op in wo.operations
			]
		elif bom_doc and bom_doc.operations:
			op_rows = [
				{
					"operation": op.operation or _("Operation"),
					"workstation": op.workstation or "",
					"planned_mins": flt(flt(op.time_in_mins) * scale, 2),
					"actual_mins": 0.0,
					"jc_name": None,
				}
				for op in bom_doc.operations
			]
		else:
			op_rows = []

		for r in op_rows:
			op_name = (r["operation"] or "").strip() or _("Operation")
			if op_name not in ops_grouped:
				ops_grouped[op_name] = {
					"operation": op_name,
					"workstations": [],
					"job_cards": [],
					"items": [],
					"planned_mins": 0.0,
					"actual_mins": 0.0,
				}
				op_order.append(op_name)
			g = ops_grouped[op_name]
			if r["workstation"] and r["workstation"] not in g["workstations"]:
				g["workstations"].append(r["workstation"])
			if r["jc_name"] and r["jc_name"] not in g["job_cards"]:
				g["job_cards"].append(r["jc_name"])
			if item_label not in g["items"]:
				g["items"].append(item_label)
			g["planned_mins"] += flt(r["planned_mins"])
			g["actual_mins"] += flt(r["actual_mins"])

	operations_summary = []
	total_planned_mins = 0.0
	total_actual_mins = 0.0
	for o_idx, op_name in enumerate(op_order, start=1):
		g = ops_grouped[op_name]
		total_planned_mins += flt(g["planned_mins"])
		total_actual_mins += flt(g["actual_mins"])
		operations_summary.append(
			{
				"idx": f"{o_idx:02d}",
				"operation": g["operation"],
				"workstations": ", ".join(g["workstations"]) or "—",
				"job_cards": ", ".join(g["job_cards"]) or _("Planned ({0} item{1})").format(len(g["items"]), "s" if len(g["items"]) != 1 else ""),
				"item_count": len(g["items"]),
				"planned_mins": flt(g["planned_mins"], 2),
				"actual_mins": flt(g["actual_mins"], 2),
				"planned_hrs": _fmt_hrs(g["planned_mins"]),
				"planned_dur": _fmt_mins(g["planned_mins"]),
				"actual_hrs": _fmt_hrs(g["actual_mins"]),
			}
		)

	ref_doc = pipe["sales_order"] if (scope_key != "work_order" and pipe["sales_order"] != "—") else primary_wo.name
	return {
		"mode": "production",
		"doc_title": _("Production Sheet"),
		"doc_ref": ref_doc,
		"primary_work_order": primary_wo.name,
		"scope": "work_order" if scope_key == "work_order" or not primary_wo.sales_order else "sales_order",
		"so_wo_count": so_wo_count,
		"has_sales_order": bool(primary_wo.sales_order),
		"status_flag": _("Draft") if primary_wo.docstatus == 0 else (_("Cancelled") if primary_wo.docstatus == 2 else ""),
		"company": _resolve_company_meta(primary_wo.company),
		"logo_src": _brand_logo_uri(),
		"facts": pipe,
		"items": item_blocks,
		"operations_summary": operations_summary,
		"total_planned_mins": flt(total_planned_mins, 2),
		"total_actual_mins": flt(total_actual_mins, 2),
		"total_planned_hrs": _fmt_hrs(total_planned_mins),
		"total_planned_dur": _fmt_mins(total_planned_mins),
		"total_actual_hrs": _fmt_hrs(total_actual_mins),
		"printed_on": format_datetime(frappe.utils.now_datetime(), "dd-MM-yyyy HH:mm"),
	}


def get_sample_print_context(sample_request):
	"""Build Sample Production Sheet print context matching Armoplast .aq layout."""
	if not sample_request or not frappe.db.exists("Armoplast Sample Request", sample_request):
		frappe.throw(_("Sample Request {0} not found").format(sample_request), frappe.DoesNotExistError)
	frappe.has_permission("Armoplast Sample Request", "read", sample_request, throw=True)
	sr = frappe.get_doc("Armoplast Sample Request", sample_request)
	sr.check_permission("read")

	sample_done = (sr.production_status or "") in ("Ready", "Completed", "Dispatched")
	raw_materials = [
		{
			"idx": f"{i:02d}",
			"item_code": m.item_code,
			"item_name": m.item_name or m.item_code,
			"uom": m.uom or "Nos",
			"qty": flt(m.qty, 3),
			"actual_qty": flt(getattr(m, "issued_qty", 0), 3) if (sample_done and flt(getattr(m, "issued_qty", 0)) > 0) else None,
		}
		for i, m in enumerate(sr.get("materials") or [], start=1)
	]

	item_blocks = []
	for i, it in enumerate(sr.get("items") or [], start=1):
		item_blocks.append(
			{
				"idx": f"{i:02d}",
				"work_order": sr.name,
				"bom_no": sr.sample_type,
				"item_code": it.reference_item_code or "SAMPLE",
				"item_name": it.sample_title or _("Sample Item"),
				"description": it.sample_spec or "",
				"qty": flt(it.qty, 3) or 1.0,
				"uom": it.uom or "Nos",
				"status": sr.production_status or "Approved / Queued",
				"planned_start": format_date(sr.request_date) if sr.request_date else "—",
				"planned_end": format_date(sr.required_by) if sr.required_by else "—",
				"raw_materials": raw_materials if i == 1 else [],
			}
		)

	ops = []
	if flt(sr.inhouse_hours) > 0:
		ops.append(
			{
				"idx": f"{len(ops) + 1:02d}",
				"operation": _("In-House Sample Work"),
				"workstations": sr.maker or "In House",
				"job_cards": sr.name,
				"item_count": len(item_blocks) or 1,
				"planned_mins": flt(sr.inhouse_hours) * 60.0,
				"actual_mins": flt(sr.inhouse_hours) * 60.0,
				"planned_hrs": f"{flt(sr.inhouse_hours, 2):g} hrs",
				"planned_dur": _fmt_mins(flt(sr.inhouse_hours) * 60.0),
				"actual_hrs": f"{flt(sr.inhouse_hours, 2):g} hrs",
			}
		)
	if flt(sr.outsource_hours) > 0:
		ops.append(
			{
				"idx": f"{len(ops) + 1:02d}",
				"operation": _("Outsource Sample Work"),
				"workstations": "Outsource",
				"job_cards": sr.name,
				"item_count": len(item_blocks) or 1,
				"planned_mins": flt(sr.outsource_hours) * 60.0,
				"actual_mins": flt(sr.outsource_hours) * 60.0,
				"planned_hrs": f"{flt(sr.outsource_hours, 2):g} hrs",
				"planned_dur": _fmt_mins(flt(sr.outsource_hours) * 60.0),
				"actual_hrs": f"{flt(sr.outsource_hours, 2):g} hrs",
			}
		)

	tot_mins = sum(o["planned_mins"] for o in ops)
	return {
		"mode": "sample",
		"doc_title": _("Sample Sheet"),
		"doc_ref": sr.name,
		"primary_work_order": sr.name,
		"scope": "sample",
		"so_wo_count": 1,
		"has_sales_order": False,
		"status_flag": sr.production_status or "",
		"company": _resolve_company_meta(sr.company),
		"logo_src": _brand_logo_uri(),
		"facts": {
			"sales_order": sr.sales_order or (sr.source_name if sr.source_doctype == "Sales Order" else "—"),
			"quotation": sr.quotation or (sr.source_name if sr.source_doctype == "Quotation" else "—"),
			"estimation": sr.estimation or "—",
			"opportunity": sr.opportunity or (sr.source_name if sr.source_doctype == "Opportunity" else "—"),
			"customer_name": sr.customer_name or sr.party_name or "",
			"sales_person": sr.sales_person or "—",
			"plan_start": format_date(sr.request_date) if sr.request_date else "—",
			"plan_end": format_date(sr.required_by) if sr.required_by else "—",
			"delivery_date": format_date(sr.required_by) if sr.required_by else "—",
		},
		"items": item_blocks,
		"operations_summary": ops,
		"total_planned_mins": tot_mins,
		"total_actual_mins": tot_mins,
		"total_planned_hrs": _fmt_hrs(tot_mins),
		"total_planned_dur": _fmt_mins(tot_mins),
		"total_actual_hrs": _fmt_hrs(tot_mins),
		"printed_on": format_datetime(frappe.utils.now_datetime(), "dd-MM-yyyy HH:mm"),
	}


@frappe.whitelist()
def production_print_view(work_order=None, sample_request=None, scope="sales_order", download_pdf=0):
	"""Render HTML print view or PDF download for Production Sheet / Sample Sheet."""
	if sample_request:
		ctx = get_sample_print_context(sample_request)
		pdf_url = (
			f"/api/method/armoplast.manufacturing.print_sheet.production_print_view"
			f"?sample_request={quote(sample_request)}&download_pdf=1"
		)
		toggle_url = ""
	elif work_order:
		ctx = get_production_print_context(work_order, scope=scope)
		other_scope = "work_order" if ctx["scope"] == "sales_order" else "sales_order"
		pdf_url = (
			f"/api/method/armoplast.manufacturing.print_sheet.production_print_view"
			f"?work_order={quote(work_order)}&scope={ctx['scope']}&download_pdf=1"
		)
		toggle_url = (
			f"/api/method/armoplast.manufacturing.print_sheet.production_print_view"
			f"?work_order={quote(work_order)}&scope={other_scope}"
		)
	else:
		frappe.throw(_("Specify work_order or sample_request"))

	ctx["pdf_url"] = pdf_url
	ctx["toggle_url"] = toggle_url
	ctx["for_pdf"] = cint(download_pdf)
	ctx["font_face_css"] = "" if ctx["for_pdf"] else _font_face_css()

	html = frappe.render_template("armoplast/templates/includes/production_sheet.html", ctx)
	if cint(download_pdf):
		frappe.local.response.filename = f"{ctx['doc_ref']}.pdf"
		frappe.local.response.filecontent = get_pdf(html)
		frappe.local.response.type = "pdf"
		return

	return Response(html, mimetype="text/html")
