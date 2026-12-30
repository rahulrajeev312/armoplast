"""Billing, Sales Invoice creation, and Deductible Credit Note lifecycle for Armoplast Sample Requests."""

import json

import frappe
from erpnext.controllers.sales_and_purchase_return import make_return_doc
from frappe import _
from frappe.utils import cint, flt, nowdate

from armoplast.estimation.costing import D, money
from armoplast.estimation.settings import get_settings
from armoplast.samples import source

SAMPLE_DT = "Armoplast Sample Request"
PAID_SAMPLE_TYPES = ("Paid", "Paid - Deductible", "Paid - Separate Invoice")


def _is_deductible(doc):
	return doc.sample_type == "Paid - Deductible" or (
		doc.sample_type == "Paid - Separate Invoice" and cint(doc.get("is_deductible"))
	)


def sync_billing_fields(doc):
	if doc.sample_type in PAID_SAMPLE_TYPES:
		doc.is_deductible = 1 if _is_deductible(doc) else 0
		charge = sum(D(i.qty) * D(i.quoted_sample_price) for i in (doc.get("items") or []))
		doc.customer_charge_amount = money(charge, 2)
		if doc.docstatus == 2:
			doc.billing_status = "Cancelled"
		elif doc.is_deductible and flt(doc.credited_amount) > 0 and flt(doc.credited_amount) >= flt(doc.invoiced_amount) - 0.01:
			doc.billing_status = "Credited"
		elif flt(doc.invoiced_amount) > 0 and flt(doc.paid_amount) >= flt(doc.invoiced_amount) - 0.01:
			doc.billing_status = "Paid"
		elif flt(doc.invoiced_amount) > 0:
			doc.billing_status = "Invoiced"
		else:
			doc.billing_status = "To Invoice"
	else:
		doc.is_deductible = 0
		doc.customer_charge_amount = 0.0
		if doc.docstatus == 2:
			doc.billing_status = "Cancelled"
		elif flt(doc.actual_material_cost) > 0:
			doc.billing_status = "Written Off"
		else:
			doc.billing_status = "Not Applicable"


@frappe.whitelist(methods=["POST"])
def create_sample_sales_invoice(sample_request, submit=0, item_rates=None):
	"""Create a Sales Invoice for a Paid or Paid - Deductible Sample Request using the non-stock Sample item."""
	frappe.has_permission(SAMPLE_DT, "read", sample_request, throw=True)
	frappe.has_permission("Sales Invoice", "create", throw=True)
	if cint(submit):
		frappe.has_permission("Sales Invoice", "submit", throw=True)

	doc = frappe.get_doc(SAMPLE_DT, sample_request)
	if doc.docstatus != 1:
		frappe.throw(_("Submit Sample Request {0} before invoicing.").format(doc.name))
	if doc.sample_type not in PAID_SAMPLE_TYPES:
		frappe.throw(_("Only 'Paid' or 'Paid - Deductible' samples can be invoiced."))
	if doc.party_type != "Customer" or not doc.party_name:
		frappe.throw(_("Sales Invoice requires a Customer. Convert Lead {0} to Customer first.").format(doc.party_name or ""))

	if frappe.db.has_column("Sales Invoice", "armo_sample_request"):
		existing_si = frappe.db.get_value(
			"Sales Invoice",
			{"armo_sample_request": doc.name, "docstatus": ("<", 2), "is_return": 0},
			"name",
		)
		if existing_si:
			frappe.throw(_("Sales Invoice {0} already exists for Sample Request {1}.").format(existing_si, doc.name))

	if item_rates:
		rates_payload = json.loads(item_rates) if isinstance(item_rates, str) else item_rates
		changed = False
		for idx, row in enumerate(doc.items or []):
			new_rate = None
			if isinstance(rates_payload, dict):
				if row.name and row.name in rates_payload:
					new_rate = flt(rates_payload[row.name])
				elif str(idx) in rates_payload:
					new_rate = flt(rates_payload[str(idx)])
			elif isinstance(rates_payload, list) and idx < len(rates_payload):
				item_entry = rates_payload[idx]
				new_rate = flt(item_entry.get("rate") if isinstance(item_entry, dict) else item_entry)
			if new_rate is not None and new_rate != flt(row.quoted_sample_price):
				row.quoted_sample_price = max(new_rate, 0.0)
				changed = True
		if changed:
			doc.check_permission("write")
			sync_billing_fields(doc)
			doc.flags.ignore_validate_update_after_submit = True
			doc.save()

	sample_item = get_settings().default_sample_service_item
	if not sample_item or frappe.db.get_value("Item", sample_item, "disabled"):
		sample_item = (
			"ARM-SAMPLE"
			if frappe.db.exists("Item", {"name": "ARM-SAMPLE", "disabled": 0})
			else ("Sample" if frappe.db.exists("Item", {"name": "Sample", "disabled": 0}) else None)
		)
	if not sample_item:
		frappe.throw(_("Set an enabled Default Sample Billing Item (Maintain Stock = No) in Armoplast Estimation Settings."))

	selling_pl = (
		(frappe.db.get_value("Quotation", doc.quotation, "selling_price_list") if doc.quotation else None)
		or frappe.db.get_value("Customer", doc.party_name, "default_price_list")
		or get_settings().default_selling_price_list
		or frappe.db.get_single_value("Selling Settings", "selling_price_list")
		or frappe.db.get_value("Price List", {"enabled": 1, "selling": 1, "currency": doc.currency}, "name")
		or frappe.db.get_value("Price List", {"enabled": 1, "selling": 1}, "name")
	)

	si = frappe.new_doc("Sales Invoice")
	si.update(
		{
			"customer": doc.party_name,
			"company": doc.company,
			"currency": doc.currency,
			"posting_date": nowdate(),
			"selling_price_list": selling_pl,
			"ignore_pricing_rule": 1,
			"armo_sample_request": doc.name,
		}
	)
	if frappe.db.has_column("Sales Invoice", "sales_person") and doc.sales_person:
		si.sales_person = doc.sales_person

	for row in doc.items or []:
		rate = flt(row.quoted_sample_price)
		if rate <= 0:
			continue
		desc = row.sample_title or _("Sample Charge")
		if row.sample_spec:
			desc += f"\n{row.sample_spec}"
		si.append(
			"items",
			{
				"item_code": sample_item,
				"item_name": (row.sample_title or "Sample")[:140],
				"description": desc,
				"qty": flt(row.qty) or 1,
				"uom": row.uom or "Nos",
				"rate": rate,
			},
		)
	if not si.items:
		frappe.throw(_("Enter a positive Customer Charge on at least one Sample Item row before invoicing."))

	rates_by_idx = [it.rate for it in si.items]
	si.set_missing_values()
	for it, r in zip(si.items, rates_by_idx):
		it.rate = r
	si.calculate_taxes_and_totals()
	si.insert()
	if cint(submit):
		si.submit()
	return {"name": si.name, "docstatus": si.docstatus, "grand_total": flt(si.grand_total)}


@frappe.whitelist(methods=["POST"])
def create_sample_credit_note(sample_request, target_sales_invoice=None, posting_date=None, submit=1):
	"""Issue a Credit Note (Sales Invoice is_return=1) for a Paid - Deductible sample and optionally offset a Final Sales Invoice."""
	frappe.has_permission(SAMPLE_DT, "read", sample_request, throw=True)
	frappe.has_permission("Sales Invoice", "create", throw=True)
	if cint(submit):
		frappe.has_permission("Sales Invoice", "submit", throw=True)

	sr = frappe.get_doc(SAMPLE_DT, sample_request)
	if sr.docstatus != 1:
		frappe.throw(_("Sample Request {0} must be submitted.").format(sr.name))
	if not _is_deductible(sr):
		frappe.throw(_("Sample Request {0} is not marked as 'Paid - Deductible'.").format(sr.name))

	if not frappe.db.has_column("Sales Invoice", "armo_sample_request"):
		frappe.throw(_("Missing armo_sample_request link column on Sales Invoice."))

	existing_cn = frappe.db.get_value(
		"Sales Invoice",
		{"armo_sample_request": sr.name, "is_return": 1, "docstatus": ("<", 2)},
		"name",
	)
	if existing_cn:
		frappe.throw(_("Credit Note {0} already exists for Sample Request {1}.").format(existing_cn, sr.name))

	orig_si_name = frappe.db.get_value(
		"Sales Invoice",
		{"armo_sample_request": sr.name, "is_return": 0, "docstatus": 1},
		"name",
		order_by="creation desc",
	)
	if not orig_si_name:
		frappe.throw(_("Create and submit the Sample Sales Invoice for {0} before issuing a Credit Note.").format(sr.name))

	orig_si = frappe.get_doc("Sales Invoice", orig_si_name)
	cn = make_return_doc("Sales Invoice", orig_si.name)
	cn.armo_sample_request = sr.name
	cn.posting_date = posting_date or nowdate()
	cn.set_posting_time = 1
	cn.ignore_pricing_rule = 1
	cn.update_outstanding_for_self = 1 if flt(orig_si.outstanding_amount) <= 0.01 else 0
	if frappe.db.has_column("Sales Invoice", "sales_person") and sr.sales_person:
		cn.sales_person = sr.sales_person
	cn.insert()
	if cint(submit):
		cn.submit()

	reconciled_against = None
	if target_sales_invoice and cint(submit) and cint(cn.update_outstanding_for_self):
		target_si = frappe.get_doc("Sales Invoice", target_sales_invoice)
		if (
			target_si.docstatus == 1
			and not cint(target_si.is_return)
			and target_si.customer == cn.customer
			and target_si.company == cn.company
			and flt(target_si.outstanding_amount) > 0.01
		):
			pr = frappe.new_doc("Payment Reconciliation")
			pr.company = cn.company
			pr.party_type = "Customer"
			pr.party = cn.customer
			pr.receivable_payable_account = target_si.debit_to
			pr.get_unreconciled_entries()
			pay_entry = next((p for p in pr.payments if p.reference_name == cn.name), None)
			inv_entry = next((i for i in pr.invoices if i.invoice_number == target_si.name), None)
			if pay_entry and inv_entry:
				alloc = min(flt(pay_entry.amount), flt(inv_entry.outstanding_amount))
				if alloc > 0:
					pr.allocate_entries({"payments": [pay_entry.as_dict()], "invoices": [inv_entry.as_dict()]})
					for row in list(pr.allocation):
						if row.reference_name == cn.name and row.invoice_number == target_si.name:
							row.allocated_amount = alloc
						else:
							pr.allocation.remove(row)
					if pr.allocation:
						pr.reconcile()
						reconciled_against = target_si.name

			target_so = next((it.sales_order for it in (target_si.items or []) if it.sales_order), None)
			if target_so and not sr.absorbed_in_sales_order:
				sr.db_set("absorbed_in_sales_order", target_so, update_modified=False)

	_refresh_sample_invoice_totals(sr.name)
	return {
		"name": cn.name,
		"docstatus": cn.docstatus,
		"grand_total": flt(cn.grand_total),
		"against_sample_invoice": orig_si.name,
		"reconciled_against": reconciled_against,
	}


def auto_create_sample_credit_notes(final_si):
	"""Automatically issue & reconcile Credit Notes for Paid - Deductible samples on Final Sales Invoice submit."""
	if (
		final_si.doctype != "Sales Invoice"
		or cint(final_si.docstatus) != 1
		or cint(final_si.get("is_return"))
		or final_si.get("armo_sample_request")
		or final_si.flags.get("armo_auto_credit_done")
	):
		return []
	if not (frappe.has_permission("Sales Invoice", "create") and frappe.has_permission("Sales Invoice", "submit")):
		return []

	final_si.flags.armo_auto_credit_done = True
	samples = _linked_samples_for_order(final_si)
	deductibles = _creditable_deductible_samples(samples)
	if not deductibles:
		return []

	created = []
	for s in deductibles:
		remaining = flt(frappe.db.get_value("Sales Invoice", final_si.name, "outstanding_amount"))
		if remaining <= 0.01:
			break
		res = create_sample_credit_note(
			s.name,
			target_sales_invoice=final_si.name,
			posting_date=final_si.posting_date,
			submit=1,
		)
		created.append(res)

	if created and not frappe.flags.in_test:
		links = ", ".join(c["name"] for c in created)
		frappe.msgprint(
			_("Automatically created and applied sample Credit Note(s): {0}").format(links),
			indicator="green",
			alert=True,
		)
	return created


def _refresh_sample_invoice_totals(sr_name):
	if not sr_name or not frappe.db.exists(SAMPLE_DT, sr_name):
		return
	row = frappe.db.sql(
		"""
		SELECT
			COALESCE(SUM(CASE WHEN is_return = 0 THEN grand_total ELSE 0 END), 0) AS invoiced,
			COALESCE(SUM(CASE WHEN is_return = 0 THEN (grand_total - outstanding_amount) ELSE 0 END), 0) AS orig_settled,
			COALESCE(SUM(CASE WHEN is_return = 1 THEN ABS(grand_total) ELSE 0 END), 0) AS credited,
			COALESCE(SUM(CASE WHEN is_return = 1 AND update_outstanding_for_self = 0 THEN ABS(grand_total) ELSE 0 END), 0) AS direct_return
		FROM `tabSales Invoice`
		WHERE armo_sample_request = %s AND docstatus = 1
		""",
		(sr_name,),
		as_dict=True,
	)[0]
	sr = frappe.get_doc(SAMPLE_DT, sr_name)
	sr.invoiced_amount = flt(row.invoiced)
	sr.credited_amount = flt(row.credited)
	sr.paid_amount = max(flt(row.orig_settled) - flt(row.direct_return), 0.0)
	sync_billing_fields(sr)
	sr.db_set(
		{
			"invoiced_amount": sr.invoiced_amount,
			"paid_amount": sr.paid_amount,
			"credited_amount": sr.credited_amount,
			"billing_status": sr.billing_status,
		},
		update_modified=False,
	)


def sync_sample_invoice_status(doc, method=None):
	"""Sync invoiced/paid/credited amounts on Armoplast Sample Request and auto-issue Credit Notes on Final Invoices."""
	if doc.doctype == "Sales Invoice":
		if doc.get("armo_sample_request"):
			_refresh_sample_invoice_totals(doc.armo_sample_request)
		elif method == "on_submit" and doc.docstatus == 1 and not cint(doc.get("is_return")):
			auto_create_sample_credit_notes(doc)
	elif doc.doctype == "Payment Entry":
		si_names = [
			r.reference_name
			for r in (doc.get("references") or [])
			if r.reference_doctype == "Sales Invoice" and r.reference_name
		]
		if not si_names or not frappe.db.has_column("Sales Invoice", "armo_sample_request"):
			return
		srs = frappe.get_all(
			"Sales Invoice",
			filters={"name": ("in", si_names), "armo_sample_request": ("is", "set")},
			pluck="armo_sample_request",
		)
		for sr_name in set(srs):
			_refresh_sample_invoice_totals(sr_name)


def _linked_samples_for_order(doc):
	"""Return submitted Sample Requests linked to Quotation, Sales Order, or Final Sales Invoice."""
	opp = doc.get("opportunity")
	est = doc.get("armo_source_estimation")
	qtn = None
	so = None
	if doc.doctype == "Quotation":
		qtn = doc.name if not doc.is_new() else None
		if not opp:
			opp = next(
				(r.prevdoc_docname for r in (doc.get("items") or []) if r.get("prevdoc_doctype") == "Opportunity" and r.get("prevdoc_docname")),
				None,
			)
	elif doc.doctype == "Sales Order":
		so = doc.name if not doc.is_new() else None
		qtn = next((r.prevdoc_docname for r in (doc.get("items") or []) if r.get("prevdoc_docname")), None)
		if qtn and not opp:
			opp = frappe.db.get_value("Quotation", qtn, "opportunity")
	elif doc.doctype == "Sales Invoice":
		so = next((r.sales_order for r in (doc.get("items") or []) if r.get("sales_order")), None)
		if so:
			so_doc = frappe.db.get_value("Sales Order", so, ["armo_source_estimation"], as_dict=True) or {}
			est = est or so_doc.get("armo_source_estimation")
			qtn = frappe.db.get_value("Sales Order Item", {"parent": so, "prevdoc_docname": ("is", "set")}, "prevdoc_docname")
			if qtn:
				opp = frappe.db.get_value("Quotation", qtn, "opportunity")
	if not opp and est:
		opp = frappe.db.get_value("Armoplast Estimation", est, "opportunity")

	clauses, params = [], {}
	if doc.doctype == "Quotation" and not doc.is_new():
		clauses.append("quotation = %(doc)s OR (source_doctype = 'Quotation' AND source_name = %(doc)s)")
		params["doc"] = doc.name
	elif doc.doctype == "Sales Order" and so:
		clauses.append("sales_order = %(so)s OR (source_doctype = 'Sales Order' AND source_name = %(so)s)")
		params["so"] = so
	elif doc.doctype == "Sales Invoice" and so:
		clauses.append("sales_order = %(so)s")
		params["so"] = so
	if qtn:
		clauses.append("quotation = %(qtn)s")
		params["qtn"] = qtn
	if opp:
		clauses.append("opportunity = %(opp)s")
		params["opp"] = opp
	if est:
		clauses.append("estimation = %(est)s")
		params["est"] = est

	# On Final Sales Invoice (non-return, non-sample), also surface customer's Paid - Deductible samples ready to credit
	if doc.doctype == "Sales Invoice" and doc.get("customer") and not doc.get("armo_sample_request") and not cint(doc.get("is_return")):
		clauses.append(
			"(party_type = 'Customer' AND party_name = %(cust)s AND sample_type = 'Paid - Deductible' AND invoiced_amount > 0 AND COALESCE(credited_amount, 0) < invoiced_amount - 0.01)"
		)
		params["cust"] = doc.customer

	if not clauses:
		return []

	return frappe.db.sql(
		f"""
		SELECT name, sample_type, is_deductible, actual_total_cost, estimated_total_cost,
		       invoiced_amount, paid_amount, credited_amount, billing_status, production_status,
		       absorbed_in_sales_order, sales_person
		FROM `tab{SAMPLE_DT}`
		WHERE docstatus = 1 AND ({' OR '.join(f'({c})' for c in clauses)})
		ORDER BY creation ASC
		""",
		params,
		as_dict=True,
	)


def _creditable_deductible_samples(samples):
	out = []
	for s in samples:
		if not (s.sample_type == "Paid - Deductible" or cint(s.is_deductible)):
			continue
		if flt(s.invoiced_amount) <= 0:
			continue
		if flt(s.credited_amount) >= flt(s.invoiced_amount) - 0.01:
			continue
		has_cn = frappe.db.exists(
			"Sales Invoice",
			{"armo_sample_request": s.name, "is_return": 1, "docstatus": ("<", 2)},
		)
		if not has_cn:
			out.append(s)
	return out


def compute_order_margin_summary(doc):
	samples = _linked_samples_for_order(doc)
	return {
		"samples": samples,
		"deductible_samples": _creditable_deductible_samples(samples),
		"status": "Not Applicable",
		"note": "",
	}


def check_order_margin_coverage(doc, method=None):
	"""Margin coverage guard disabled — clear legacy fields on Quotation / Sales Order."""
	if frappe.db.has_column(doc.doctype, "armo_sample_recovery_status"):
		doc.armo_sample_recovery_status = "Not Applicable"
		doc.armo_sample_margin_note = ""


def recheck_linked_orders_for_sample(sample_doc):
	"""Margin coverage guard disabled."""
	return


@frappe.whitelist()
def get_order_sample_summary(doctype, docname):
	"""Used by Opportunity, Quotation, Sales Order, and Final Sales Invoice client banners."""
	if doctype not in ("Opportunity", "Quotation", "Sales Order", "Sales Invoice"):
		frappe.throw(_("Invalid doctype"))
	doc = frappe.get_doc(doctype, docname)
	doc.check_permission("read")
	if doctype == "Opportunity":
		names = source._linked_sample_names("Opportunity", docname)
		samples = (
			frappe.get_all(
				SAMPLE_DT,
				filters={"name": ("in", names)},
				fields=[
					"name", "title", "sample_type", "sales_person", "production_status",
					"billing_status", "actual_total_cost", "estimated_total_cost",
					"customer_charge_amount", "invoiced_amount", "paid_amount", "credited_amount",
					"is_deductible", "absorbed_in_sales_order",
				],
				order_by="creation desc",
			)
			if names
			else []
		)
		return {"samples": samples, "deductible_samples": [], "margin": None}

	if doctype == "Sales Invoice" and doc.get("armo_sample_request"):
		return {"samples": [], "deductible_samples": [], "margin": None}

	summary = compute_order_margin_summary(doc)
	return {
		"samples": summary["samples"],
		"deductible_samples": summary["deductible_samples"],
		"margin": None,
	}
