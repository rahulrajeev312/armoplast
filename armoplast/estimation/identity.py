"""Production identity: proposed Item Name, Item Code allocation/preview and the scope fingerprint.

The fingerprint captures everything that makes two finished goods *physically* different
(scope, specification, drawing, BOM output basis, materials and operations).  Prices, quote
quantity and selling rate are deliberately excluded – a price change is not a new product.
"""

import hashlib
import json
import re

import frappe
from frappe.model.naming import NamingSeries, make_autoname, parse_naming_series
from frappe.utils import cint, flt, strip_html


def _clean(text):
	return re.sub(r"\s+", " ", strip_html(text or "")).strip()


def _num(value):
	v = flt(value)
	return ("%f" % v).rstrip("0").rstrip(".") if v else ""


def dimensions_label(p):
	dims = [_num(p.length_mm), _num(p.width_mm), _num(p.height_mm)]
	dims = [d for d in dims if d]
	return ("x".join(dims) + "mm") if dims else ""


def propose_item_name(p, item_group_name, max_length=140):
	parts = [p.product_family or item_group_name, p.material_spec, p.finish, p.engraving, p.color, dimensions_label(p)]
	seen, clean = set(), []
	for part in parts:
		part = _clean(part)
		if part and part.lower() not in seen:
			seen.add(part.lower())
			clean.append(part)
	name = " - ".join(clean) or "Custom Product"
	if len(name) > max_length:
		name = name[:max_length].rsplit(" ", 1)[0].rstrip(" -")
	return name


def final_item_name(p, max_length=140):
	return (_clean(p.item_name_override) or p.proposed_item_name or "Custom Product")[:max_length]


def scope_fingerprint(p, materials, operations, services=()):
	payload = {
		"item_group": p.item_group or "",
		"family": _clean(p.product_family).lower(),
		"scope": _clean(p.description).lower(),
		"dims": [_num(p.length_mm), _num(p.width_mm), _num(p.height_mm)],
		"material": _clean(p.material_spec).lower(),
		"finish": _clean(p.finish).lower(),
		"engraving": _clean(p.engraving).lower(),
		"color": _clean(p.color).lower(),
		"other": _clean(p.other_specs).lower(),
		"internal": _clean(p.internal_notes).lower(),
		"drawing": p.image or "",
		"stock_uom": p.stock_uom or "",
		"bom_qty": _num(p.bom_qty),
		"materials": sorted(
			[m.item_code or "", m.uom or "", "%.6f" % flt(m.batch_qty_with_waste)] for m in materials
		),
		"operations": [
			[op.operation or "", op.workstation or "", "%.4f" % flt(op.batch_minutes)] for op in operations
		],
		# omitted when empty so fingerprints of existing (service-less) estimations do not change
		**({"services": sorted([s.item_code or "", s.supplier or "", s.uom or "", "%.6f" % flt(s.batch_qty)] for s in services)} if services else {}),
	}
	raw = json.dumps(payload, sort_keys=True, separators=(",", ":"))
	return hashlib.sha256(raw.encode()).hexdigest()


def preview_item_codes(series, count):
	"""Provisional codes for display only – the authoritative code is allocated at generation."""
	if count <= 0:
		return []
	prefix = NamingSeries(series).get_prefix()
	current = cint(frappe.db.get_value("Series", prefix, "current", order_by="name"))
	out = []
	for i in range(1, count + 1):
		out.append(
			parse_naming_series(series, number_generator=lambda _p, digits, n=current + i: str(n).zfill(digits))
		)
	return out


def ensure_series_rows(series_list):
	"""Pre-create naming-series counters for this year and next.

	Allocating the *first* number of a brand-new prefix makes concurrent transactions take gap
	locks and then INSERT the counter row, which MariaDB resolves as a deadlock. With the row
	already present, allocation only locks an existing row and is safe under concurrency."""
	from frappe.utils import getdate, nowdate

	year = getdate(nowdate()).year
	for series in series_list:
		prefix = NamingSeries(series).get_prefix()
		prefixes = {prefix}
		if str(year) in prefix:
			prefixes.add(prefix.replace(str(year), str(year + 1)))
		for p in prefixes:
			if not frappe.db.exists("Series", p):
				frappe.db.sql("insert ignore into `tabSeries` (name, current) values (%s, 0)", p)


def allocate_item_code(series):
	"""Concurrency-safe: make_autoname increments `tabSeries` under a row lock (SELECT ... FOR UPDATE)."""
	code = make_autoname(series, "Item")
	if frappe.db.exists("Item", code):  # a manual Item could have taken the code – skip forward safely
		for _ in range(50):
			code = make_autoname(series, "Item")
			if not frappe.db.exists("Item", code):
				break
		else:
			frappe.throw(frappe._("Could not allocate a free Item Code from series {0}").format(series))
	return code
