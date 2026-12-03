"""Estimation-rate lookup for raw materials and UOM conversion.

Rates are *estimates* read from a configured source.  A missing rate is reported as
``rate_source = "Missing"`` – it is never silently treated as a zero cost.
"""

import frappe
from frappe import _
from frappe.utils import date_diff, flt, getdate, now_datetime, nowdate

MISSING = "Missing"
MANUAL = "Manual"


def get_conversion_factor(item_code, uom, stock_uom=None):
	"""Stock-UOM quantity per 1 `uom`, or None when no conversion is defined."""
	stock_uom = stock_uom or frappe.get_cached_value("Item", item_code, "stock_uom")
	if not uom or uom == stock_uom:
		return 1.0
	cf = frappe.db.get_value("UOM Conversion Detail", {"parent": item_code, "parenttype": "Item", "uom": uom}, "conversion_factor")
	if flt(cf) > 0:
		return flt(cf)
	cf = frappe.db.get_value("UOM Conversion Factor", {"from_uom": uom, "to_uom": stock_uom}, "value")
	if flt(cf) > 0:
		return flt(cf)
	inverse = frappe.db.get_value("UOM Conversion Factor", {"from_uom": stock_uom, "to_uom": uom}, "value")
	if flt(inverse) > 0:
		return 1.0 / flt(inverse)
	return None


def _from_price_list(item_code, uom, stock_uom, cf, price_list, currency):
	if not price_list:
		return None
	today = nowdate()
	rows = frappe.get_all(
		"Item Price",
		filters={"price_list": price_list, "item_code": item_code, "uom": ["in", [uom, stock_uom, ""]]},
		or_filters=None,
		fields=["price_list_rate", "uom", "currency", "valid_from", "valid_upto", "modified"],
		order_by="valid_from desc, modified desc",
	)
	rows = [
		r for r in rows
		if (not r.valid_from or getdate(r.valid_from) <= getdate(today))
		and (not r.valid_upto or getdate(r.valid_upto) >= getdate(today))
	]
	if not rows:
		return None
	exact = [r for r in rows if r.uom == uom]
	row = exact[0] if exact else rows[0]
	rate = flt(row.price_list_rate) if row.uom == uom else flt(row.price_list_rate) * flt(cf)
	if row.currency and currency and row.currency != currency:
		from erpnext.setup.utils import get_exchange_rate

		ex = flt(get_exchange_rate(row.currency, currency, today, args="for_buying"))
		if not ex:
			return None
		rate *= ex
	return {"rate": rate, "rate_source": _("Price List: {0}").format(price_list), "rate_as_of": row.valid_from or getdate(row.modified)}


def _from_valuation(item_code, company, cf):
	bins = frappe.db.sql(
		"""select sum(b.stock_value) as value, sum(b.actual_qty) as qty
		from `tabBin` b join `tabWarehouse` w on w.name = b.warehouse
		where b.item_code = %s and w.company = %s and b.actual_qty > 0""",
		(item_code, company),
		as_dict=True,
	)
	rate = 0
	if bins and flt(bins[0].qty) > 0:
		rate = flt(bins[0].value) / flt(bins[0].qty)
	as_of = frappe.db.get_value(
		"Stock Ledger Entry", {"item_code": item_code, "company": company, "is_cancelled": 0}, "posting_date", order_by="posting_date desc"
	)
	if not rate:
		rate = flt(frappe.db.get_value("Item", item_code, "valuation_rate"))
		as_of = as_of or getdate(frappe.db.get_value("Item", item_code, "modified"))
	if rate <= 0:
		return None
	return {"rate": rate * flt(cf), "rate_source": _("Valuation Rate"), "rate_as_of": as_of}


def _from_last_purchase(item_code, cf):
	rate = flt(frappe.db.get_value("Item", item_code, "last_purchase_rate"))
	if rate <= 0:
		return None
	as_of = frappe.db.sql(
		"""select max(p.transaction_date) from `tabPurchase Order` p join `tabPurchase Order Item` i on i.parent = p.name
		where i.item_code = %s and p.docstatus = 1""",
		item_code,
	)
	return {"rate": rate * flt(cf), "rate_source": _("Last Purchase Rate"), "rate_as_of": as_of and as_of[0][0]}


def get_material_rate(item_code, company, uom, cf, currency, settings):
	"""Resolve the estimation rate per `uom` following the configured source chain."""
	stock_uom = frappe.get_cached_value("Item", item_code, "stock_uom")
	sources = []
	for s in (settings.material_rate_source, settings.fallback_rate_source):
		if s and s not in sources:
			sources.append(s)
	result = None
	for source in sources:
		if source == "Price List":
			result = _from_price_list(item_code, uom, stock_uom, cf, settings.rate_price_list, currency)
		elif source == "Valuation Rate":
			result = _from_valuation(item_code, company, cf)
		elif source == "Last Purchase Rate":
			result = _from_last_purchase(item_code, cf)
		if result and flt(result["rate"]) > 0:
			break
		result = None
	if not result:
		result = {"rate": 0.0, "rate_source": MISSING, "rate_as_of": None}
	result["rate_fetched_on"] = now_datetime()
	result["stale"] = bool(
		result.get("rate_as_of") and settings.rate_stale_days and date_diff(nowdate(), result["rate_as_of"]) > settings.rate_stale_days
	)
	return result


def get_workstation_rate(workstation):
	return flt(frappe.get_cached_value("Workstation", workstation, "hour_rate")) if workstation else 0.0


def get_service_rate(item_code, supplier, company, uom, cf, currency, settings):
	"""Estimation rate per `uom` for an external service.

	Chain (per ``settings.service_rate_source``): the supplier's last submitted Purchase Order rate,
	then the supplier's buying Price List, then the Item's last purchase rate.  ``Manual Only`` returns
	Missing so the estimator must type the supplier's quote.  Missing is never costed as zero."""
	result = None
	mode = settings.get("service_rate_source") or "Supplier Last PO"
	if mode != "Manual Only":
		if mode == "Supplier Last PO" and supplier:
			result = _from_supplier_po(item_code, supplier, uom, cf)
		if not result:
			pl = (frappe.db.get_value("Supplier", supplier, "default_price_list") if supplier else None) or settings.get("rate_price_list")
			stock_uom = frappe.get_cached_value("Item", item_code, "stock_uom")
			result = _from_price_list(item_code, uom, stock_uom, cf, pl, currency)
		if not result and mode != "Buying Price List":
			result = _from_last_purchase(item_code, cf)
	if not result or flt(result["rate"]) <= 0:
		result = {"rate": 0.0, "rate_source": MISSING, "rate_as_of": None}
	result["rate_fetched_on"] = now_datetime()
	stale_days = settings.get("service_rate_stale_days")
	result["stale"] = bool(result.get("rate_as_of") and stale_days and date_diff(nowdate(), result["rate_as_of"]) > stale_days)
	return result


def _from_supplier_po(item_code, supplier, uom, cf):
	row = frappe.db.sql(
		"""select i.rate, i.uom, i.conversion_factor, p.transaction_date
		from `tabPurchase Order` p join `tabPurchase Order Item` i on i.parent = p.name
		where i.item_code = %s and p.supplier = %s and p.docstatus = 1
		order by p.transaction_date desc, p.creation desc limit 1""",
		(item_code, supplier),
		as_dict=True,
	)
	if not row or flt(row[0].rate) <= 0:
		return None
	r = row[0]
	rate = flt(r.rate) if r.uom == uom else flt(r.rate) / (flt(r.conversion_factor) or 1) * flt(cf)
	return {"rate": rate, "rate_source": _("Last PO: {0}").format(supplier), "rate_as_of": r.transaction_date}
