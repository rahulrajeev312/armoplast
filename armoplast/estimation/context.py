"""Permission-checked Opportunity context for the estimation header."""

import frappe
from frappe import _
from frappe.utils import strip_html

from armoplast.estimation.settings import get_settings


def get_opportunity_context(opportunity):
	if not opportunity or not frappe.db.exists("Opportunity", opportunity):
		frappe.throw(_("Opportunity {0} not found").format(opportunity), frappe.DoesNotExistError)
	opp = frappe.get_doc("Opportunity", opportunity)
	# frappe.get_doc does not enforce read access on its own
	opp.check_permission("read")

	settings = get_settings()
	company_currency = frappe.get_cached_value("Company", opp.company, "default_currency")
	ctx = frappe._dict(
		opportunity=opp.name,
		title=opp.title,
		status=opp.status,
		company=opp.company,
		company_currency=company_currency,
		opportunity_currency=opp.currency or company_currency,
		currency=company_currency,
		opportunity_from=opp.opportunity_from,
		party_name=opp.party_name,
		customer_name=opp.customer_name or opp.party_name,
		contact_person=opp.contact_person,
		contact_display=opp.contact_display,
		contact_mobile=opp.contact_mobile or opp.get("phone"),
		contact_email=opp.contact_email,
		opportunity_owner=opp.opportunity_owner,
		opportunity_owner_name=frappe.utils.get_fullname(opp.opportunity_owner) if opp.opportunity_owner else None,
		opportunity_date=opp.transaction_date,
		expected_closing=opp.expected_closing,
		territory=opp.territory,
		warnings=[],
	)

	# Lead-based opportunities often keep contact data on the Lead only
	if opp.opportunity_from == "Lead" and frappe.has_permission("Lead", "read", opp.party_name):
		lead = frappe.db.get_value("Lead", opp.party_name, ["email_id", "mobile_no", "phone", "lead_name", "company_name"], as_dict=True) or {}
		ctx.contact_email = ctx.contact_email or lead.get("email_id")
		ctx.contact_mobile = ctx.contact_mobile or lead.get("mobile_no") or lead.get("phone")
		ctx.customer_name = ctx.customer_name or lead.get("company_name") or lead.get("lead_name")

	ctx.enquiry_items = [
		{"item_code": i.item_code, "item_name": i.item_name, "qty": i.qty, "uom": i.uom, "description": strip_html(i.description or "")}
		for i in (opp.items or [])
	]
	from armoplast.estimation.requirements import get_requirements, requirement_hash

	ctx.requirements = [
		dict(r, description=r.description or "", hash=requirement_hash(r)) for r in get_requirements(opp.name)
	]
	ctx.auto_import_requirements = settings.auto_import_requirements
	ctx.notes = [
		{"note": strip_html(n.note or ""), "added_by": n.added_by, "added_on": n.added_on}
		for n in (opp.get("notes") or [])
	][-5:]
	# Attachments: standard File permission rules apply – only list files the user may read
	files = frappe.get_all(
		"File",
		filters={"attached_to_doctype": "Opportunity", "attached_to_name": opp.name, "is_folder": 0},
		fields=["name", "file_name", "file_url", "is_private"],
		order_by="creation desc",
		limit=20,
	)
	ctx.attachments = [f for f in files if frappe.has_permission("File", "read", f.name)]

	ctx.selling_price_list = (
		settings.default_selling_price_list or frappe.db.get_single_value("Selling Settings", "selling_price_list")
	)
	if ctx.opportunity_currency != company_currency:
		ctx.warnings.append(
			_("Opportunity currency {0} differs from company currency {1}. Estimates and the Quotation are prepared in {1}.").format(
				ctx.opportunity_currency, company_currency
			)
		)
	if opp.status in ("Lost", "Closed", "Converted"):
		ctx.warnings.append(_("Opportunity status is {0}").format(opp.status))
	if frappe.has_permission("Armoplast Estimation", "read"):
		existing = frappe.db.get_value(
			"Armoplast Estimation",
			{"opportunity": opp.name, "status": "Generated"},
			["name", "quotation"],
			as_dict=True,
			order_by="modified desc",
		)
		if existing:
			ctx.generated_estimation = existing
	return ctx
