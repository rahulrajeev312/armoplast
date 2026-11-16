"""Estimation Pipeline Report — one row per estimation (plus open Opportunities still awaiting an estimate).

Management view of: Opportunity -> Estimation (cost) -> Quotation (quoting price, expected margin,
submission date) -> outcome, with summary cards and Excel / PDF export.

Definitions
	Opportunity Created   the Opportunity record's creation date
	Quotation Submitted   when the Quotation was submitted (Quotation.armo_submitted_on, stamped on submit)
	Days to Quote         whole days from Opportunity Created to Quotation Submitted
	Cost                  estimated cost from the estimation (not realised cost)
	Quoting Price         net total of the Quotation (before tax); the estimation total until a Quotation exists
	Expected GP / Margin  Quoting Price - Cost, and that as a % of Quoting Price
All reads go through frappe.get_list, so role and user permissions apply to every document shown.
"""

import io
import json
import shutil
from datetime import date, timedelta

import frappe
from frappe import _
from frappe.utils import cint, flt, get_fullname, getdate, now_datetime, nowdate

EST = "Armoplast Estimation"
MAX_ROWS = 10000
CHUNK = 500

PRESETS = [
	("today", "Today"), ("this_week", "This Week"), ("last_week", "Last Week"), ("this_month", "This Month"),
	("last_month", "Last Month"), ("this_quarter", "This Quarter"), ("last_quarter", "Last Quarter"),
	("this_year", "This Year"), ("last_year", "Last Year"), ("all_time", "All Time"), ("custom", "Custom"),
]
DATE_BASES = [("opportunity", "Opportunity Created"), ("estimation", "Estimation Created"), ("quotation", "Quotation Submitted")]

AWAITING, ESTIMATING, Q_DRAFT, QUOTED, WON, LOST, EXPIRED, CANCELLED, REVISED, GENERATED = (
	"Awaiting Estimate", "Estimating", "Quotation Draft", "Quoted", "Won", "Lost", "Expired", "Cancelled", "Revised", "Generated")
STAGES = [AWAITING, ESTIMATING, Q_DRAFT, QUOTED, WON, LOST, EXPIRED, CANCELLED, REVISED, GENERATED]
STAGE_COLOR = {AWAITING: "grey", ESTIMATING: "orange", Q_DRAFT: "purple", QUOTED: "blue", WON: "green", LOST: "red",
	EXPIRED: "red", CANCELLED: "grey", REVISED: "grey", GENERATED: "blue"}
ESTIMATION_STATUSES = ["Draft", "Ready", "Generated", "Revised"]
QUOTATION_STATUSES = ["Draft", "Open", "Replied", "Partially Ordered", "Ordered", "Lost", "Expired", "Cancelled"]

# key, label, type, pdf width weight, visible by default
COLUMNS = [
	("opportunity", "Opportunity", "link", 11, 1),
	("opportunity_date", "Opportunity Created", "date", 8, 1),
	("customer_name", "Customer / Lead", "text", 15, 1),
	("party_type", "Type", "text", 6, 0),
	("sales_owner", "Sales Owner", "text", 9, 0),
	("estimator", "Estimator", "text", 9, 0),
	("estimation", "Estimation", "link", 11, 0),
	("revision", "Rev", "int", 3, 0),
	("estimation_status", "Estimation Status", "text", 8, 0),
	("quotation", "Quotation", "link", 11, 1),
	("quotation_status", "Quotation Status", "text", 8, 0),
	("stage", "Status", "stage", 9, 1),
	("cost", "Cost", "money", 9, 1),
	("price", "Quoting Price", "money", 9, 1),
	("gp", "Expected GP", "money", 9, 1),
	("margin", "Margin %", "percent", 6, 1),
	("markup", "Markup %", "percent", 6, 0),
	("materials_cost", "Materials Cost", "money", 8, 0),
	("operations_cost", "Operations Cost", "money", 8, 0),
	("submitted_on", "Quotation Submitted", "date", 8, 1),
	("days_to_quote", "Days to Quote", "int", 5, 1),
	("valid_till", "Valid Till", "date", 8, 0),
	("notes", "Notes", "text", 12, 0),
]
COLUMN_MAP = {c[0]: c for c in COLUMNS}


# --------------------------------------------------------------------------- date presets
def _week_start(d):
	names = {"Monday": 0, "Tuesday": 1, "Wednesday": 2, "Thursday": 3, "Friday": 4, "Saturday": 5, "Sunday": 6}
	first = names.get(frappe.get_system_settings("first_day_of_the_week") or "Sunday", 6)
	return d - timedelta(days=(d.weekday() - first) % 7)


def _quarter_start(d):
	return date(d.year, 3 * ((d.month - 1) // 3) + 1, 1)


def _month_end(d):
	nxt = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
	return nxt - timedelta(days=1)


def resolve_range(preset, from_date=None, to_date=None, today=None):
	"""-> (from_date, to_date, label). Dates are `date` objects, or None for an open end (All Time / blank custom side)."""
	today = getdate(today or nowdate())
	preset = preset or "this_month"
	if preset == "today":
		return today, today, _("Today")
	if preset == "this_week":
		s = _week_start(today)
		return s, s + timedelta(days=6), _("This Week")
	if preset == "last_week":
		s = _week_start(today) - timedelta(days=7)
		return s, s + timedelta(days=6), _("Last Week")
	if preset == "this_month":
		s = today.replace(day=1)
		return s, _month_end(s), _("This Month")
	if preset == "last_month":
		e = today.replace(day=1) - timedelta(days=1)
		return e.replace(day=1), e, _("Last Month")
	if preset == "this_quarter":
		s = _quarter_start(today)
		return s, _month_end(date(s.year, s.month + 2, 1)), _("This Quarter")
	if preset == "last_quarter":
		e = _quarter_start(today) - timedelta(days=1)
		s = _quarter_start(e)
		return s, e, _("Last Quarter")
	if preset == "this_year":
		return date(today.year, 1, 1), date(today.year, 12, 31), _("This Year")
	if preset == "last_year":
		return date(today.year - 1, 1, 1), date(today.year - 1, 12, 31), _("Last Year")
	if preset == "all_time":
		return None, None, _("All Time")
	f = getdate(from_date) if from_date else None
	t = getdate(to_date) if to_date else None
	if f and t and f > t:
		f, t = t, f
	return f, t, _("Custom")


# --------------------------------------------------------------------------- filters
def parse_filters(raw):
	f = frappe._dict(json.loads(raw) if isinstance(raw, str) and raw else (raw or {}))
	listy = ("stage", "estimation_status", "quotation_status")
	for k in listy:
		v = f.get(k)
		f[k] = [x for x in (v if isinstance(v, list) else [v]) if x] if v else []
	for k in ("margin_min", "margin_max", "price_min", "price_max", "days_min", "days_max"):
		v = f.get(k)
		f[k] = None if v is None or (isinstance(v, str) and not v.strip()) else flt(v)  # 0 is a real bound, not "unset"
	f.latest_only = cint(f.get("latest_only", 1))
	f.include_awaiting = cint(f.get("include_awaiting", 1))
	f.date_basis = f.get("date_basis") if f.get("date_basis") in dict(DATE_BASES) else "opportunity"
	f.search = (f.get("search") or "").strip().lower()
	return f


def describe_filters(f, rng):
	"""Human-readable list of the filters that are active (used by the UI, Excel and PDF)."""
	frm, to, label = rng
	out = []
	basis = dict(DATE_BASES)[f.date_basis]
	if frm or to:
		out.append((_("Period"), f"{label}: {frm.strftime('%d %b %Y') if frm else '…'} – {to.strftime('%d %b %Y') if to else '…'} ({basis})"))
	else:
		out.append((_("Period"), _("All Time")))
	pairs = [("company", _("Company")), ("opportunity", _("Opportunity")), ("party_type", _("Type")), ("customer", _("Customer / Lead")),
		("sales_owner", _("Sales Owner")), ("estimator", _("Estimator"))]
	for k, label_ in pairs:
		if f.get(k):
			out.append((label_, f.get(k)))
	for k, label_ in (("stage", _("Status")), ("estimation_status", _("Estimation Status")), ("quotation_status", _("Quotation Status"))):
		if f.get(k):
			out.append((label_, ", ".join(f.get(k))))
	for lo, hi, label_ in (("margin_min", "margin_max", _("Margin %")), ("price_min", "price_max", _("Quoting Price")), ("days_min", "days_max", _("Days to Quote"))):
		if f.get(lo) is not None or f.get(hi) is not None:
			out.append((label_, f"{'' if f.get(lo) is None else f.get(lo)} – {'' if f.get(hi) is None else f.get(hi)}"))
	if f.search:
		out.append((_("Search"), f.search))
	out.append((_("Revisions"), _("Latest revision only") if f.latest_only else _("All revisions")))
	if f.include_awaiting:
		out.append((_("Awaiting estimate"), _("Open opportunities without an estimate are included")))
	return out


# --------------------------------------------------------------------------- data
def _chunks(seq):
	seq = list(seq)
	for i in range(0, len(seq), CHUNK):
		yield seq[i:i + CHUNK]


def _fetch(doctype, names, fields):
	"""{name: row} for the documents the user may read; without read access to the doctype nothing is disclosed."""
	out = {}
	if not frappe.has_permission(doctype, "read"):
		return out
	for chunk in _chunks(names):
		for r in frappe.get_list(doctype, filters={"name": ["in", chunk]}, fields=fields, limit_page_length=0):
			out[r.name] = r
	return out


def _datestr(v):
	return str(v)[:10] if v else None


def _stage(est, q, qstatus, today):
	if est and est.status == "Revised":
		return REVISED
	if est is None:
		return AWAITING
	if not est.quotation:
		return ESTIMATING
	if q is None:
		return GENERATED  # quotation exists but the user cannot read it
	if q.docstatus == 0:
		return Q_DRAFT
	if q.docstatus == 2:
		return CANCELLED
	if qstatus in ("Ordered", "Partially Ordered"):
		return WON
	return {"Lost": LOST, "Expired": EXPIRED, "Cancelled": CANCELLED}.get(qstatus, QUOTED)


def _quotation_status(q, today):
	if q is None:
		return None
	if q.docstatus == 0:
		return "Draft"
	if q.docstatus == 2:
		return "Cancelled"
	if q.status in ("Open", "Replied") and q.valid_till and getdate(q.valid_till) < today:
		return "Expired"
	return q.status


def _row(est, opp, q, qflags, today, user_names):
	"""One report row. `est` None means an Opportunity still waiting for an estimate."""
	name_of = lambda u: user_names.setdefault(u, get_fullname(u)) if u else None
	if est is None:
		return frappe._dict(
			opportunity=opp.name, opportunity_date=_datestr(opp.creation), customer_name=opp.customer_name or opp.party_name,
			party_type=opp.opportunity_from, sales_owner=name_of(opp.opportunity_owner), sales_owner_user=opp.opportunity_owner,
			estimator=None, estimation=None, revision=None, estimation_status=None, quotation=None, quotation_status=None,
			stage=AWAITING, cost=None, price=None, gp=None, margin=None, markup=None, materials_cost=None, operations_cost=None,
			submitted_on=None, submitted_at=None, days_to_quote=None, valid_till=None, notes="", flags=[],
			currency=frappe.get_cached_value("Company", opp.company, "default_currency") if opp.get("company") else None,
			company=opp.get("company"), docstatus=None,
		)
	qstatus = _quotation_status(q, today)
	cost = flt(est.total_estimated_cost)
	est_price = flt(est.total_quotation_amount)
	price = est_price
	if q is None and not cost and not est_price:  # an estimation with no products yet carries no numbers
		cost = price = None
	flags = []
	if q is not None and q.docstatus != 2:
		price = flt(q.base_net_total)
		if abs(price - flt(est_price)) > 0.5:
			flags.append(_("Quoting price differs from the estimate ({0})").format(frappe.format_value(est_price, {"fieldtype": "Float", "precision": 2})))
		if qflags.get(q.name, 0):
			flags.append(_("{0} Quotation line(s) have no estimated cost").format(qflags[q.name]))
	submitted_at = None
	if q is not None and q.docstatus in (1, 2):
		submitted_at = q.get("armo_submitted_on") or (q.modified if q.docstatus == 1 else None)
	opp_created = opp.creation if opp else None
	days = None
	if submitted_at and opp_created:
		days = max(0, (getdate(submitted_at) - getdate(opp_created)).days)
	gp = price - cost if (cost is not None and price is not None and (cost or price)) else None
	return frappe._dict(
		opportunity=est.opportunity, opportunity_date=_datestr(opp_created), customer_name=est.customer_name or est.party_name,
		party_type=est.opportunity_from, sales_owner=name_of(est.opportunity_owner or (opp and opp.opportunity_owner)),
		sales_owner_user=est.opportunity_owner or (opp and opp.opportunity_owner), estimator=name_of(est.owner),
		estimator_user=est.owner, estimation=est.name, revision=est.revision, estimation_status=est.status,
		quotation=est.quotation if q is not None else None, quotation_status=qstatus,
		stage=_stage(est, q, qstatus, today), cost=cost, price=price, gp=gp,
		margin=round(gp / price * 100, 2) if gp is not None and price > 0 else None, markup=round(gp / cost * 100, 2) if gp is not None and cost > 0 else None,
		materials_cost=flt(est.total_material_cost) if cost is not None else None, operations_cost=flt(est.total_operation_cost) if cost is not None else None,
		submitted_on=_datestr(submitted_at), submitted_at=str(submitted_at)[:19] if submitted_at else None, days_to_quote=days,
		valid_till=_datestr(q.valid_till) if q is not None else None, notes="; ".join(flags), flags=flags,
		currency=est.currency, company=est.company, docstatus=q.docstatus if q is not None else None,
	)


def _in_range(value, frm, to):
	if not value:
		return False
	d = getdate(value)
	return (not frm or d >= frm) and (not to or d <= to)


def build_rows(f, today=None):
	today = getdate(today or nowdate())
	frm, to, label = resolve_range(f.get("date_preset"), f.get("from_date"), f.get("to_date"), today)
	ranged = bool(frm or to)

	filters = []
	if f.get("company"):
		filters.append([EST, "company", "=", f.company])
	if f.get("opportunity"):
		filters.append([EST, "opportunity", "=", f.opportunity])
	if f.get("party_type"):
		filters.append([EST, "opportunity_from", "=", f.party_type])
	if f.get("estimator"):
		filters.append([EST, "owner", "=", f.estimator])
	if f.get("sales_owner"):
		filters.append([EST, "opportunity_owner", "=", f.sales_owner])
	if f.estimation_status:
		filters.append([EST, "status", "in", f.estimation_status])
	elif f.latest_only:
		filters.append([EST, "status", "!=", "Revised"])
	if f.date_basis == "estimation" and ranged:
		if frm:
			filters.append([EST, "creation", ">=", f"{frm} 00:00:00"])
		if to:
			filters.append([EST, "creation", "<=", f"{to} 23:59:59.999999"])
	ests = frappe.get_list(
		EST, filters=filters, order_by="creation desc", limit_page_length=MAX_ROWS + 1,
		fields=["name", "opportunity", "company", "status", "revision", "party_name", "customer_name", "opportunity_from", "owner",
			"creation", "quotation", "total_estimated_cost", "total_quotation_amount", "total_material_cost", "total_operation_cost",
			"currency", "opportunity_owner"],
	)
	truncated = len(ests) > MAX_ROWS
	ests = ests[:MAX_ROWS]

	opps = _fetch("Opportunity", {e.opportunity for e in ests}, ["name", "creation", "status", "opportunity_owner", "company"])
	qnames = {e.quotation for e in ests if e.quotation}
	quotes = _fetch("Quotation", qnames, ["name", "docstatus", "status", "valid_till", "base_net_total", "modified", "armo_submitted_on"])
	qflags = {}
	for chunk in _chunks(quotes):
		for parent, n in frappe.db.sql(
			"select parent, count(*) from `tabQuotation Item` where parent in %(p)s and ifnull(armo_line_id, '') = '' group by parent",
			{"p": tuple(chunk)},
		):
			qflags[parent] = n

	user_names = {}
	rows = [_row(e, opps.get(e.opportunity), quotes.get(e.quotation) if e.quotation else None, qflags, today, user_names) for e in ests]

	# open Opportunities that nobody has estimated yet
	if (f.include_awaiting and f.date_basis == "opportunity" and not f.estimation_status and not f.estimator and not f.get("opportunity")
			and frappe.has_permission("Opportunity", "read")):
		have = {r[0] for r in frappe.db.sql("select distinct opportunity from `tabArmoplast Estimation` where ifnull(opportunity, '') != ''")}
		ofilters = [["Opportunity", "status", "in", ["Open", "Replied"]]]
		if f.get("company"):
			ofilters.append(["Opportunity", "company", "=", f.company])
		if f.get("party_type"):
			ofilters.append(["Opportunity", "opportunity_from", "=", f.party_type])
		if f.get("sales_owner"):
			ofilters.append(["Opportunity", "opportunity_owner", "=", f.sales_owner])
		if frm:
			ofilters.append(["Opportunity", "creation", ">=", f"{frm} 00:00:00"])
		if to:
			ofilters.append(["Opportunity", "creation", "<=", f"{to} 23:59:59.999999"])
		for o in frappe.get_list("Opportunity", filters=ofilters, order_by="creation desc", limit_page_length=2000,
				fields=["name", "creation", "opportunity_owner", "opportunity_from", "party_name", "customer_name", "company"]):
			if o.name not in have:
				rows.append(_row(None, o, None, qflags, today, user_names))

	def keep(r):
		if f.date_basis == "opportunity" and ranged and not _in_range(r.opportunity_date, frm, to):
			return False
		if f.date_basis == "quotation" and ranged and not _in_range(r.submitted_on, frm, to):
			return False
		if f.sales_owner and r.sales_owner_user != f.sales_owner:
			return False
		if f.stage and r.stage not in f.stage:
			return False
		if f.quotation_status and r.quotation_status not in f.quotation_status:
			return False
		if f.customer and f.customer.lower() not in f"{r.customer_name or ''}".lower():
			return False
		for key, lo, hi in (("margin", f.margin_min, f.margin_max), ("price", f.price_min, f.price_max), ("days_to_quote", f.days_min, f.days_max)):
			v = r.get(key)
			if (lo is not None or hi is not None) and v is None:
				return False
			if lo is not None and v < lo or hi is not None and v > hi:
				return False
		if f.search:
			hay = " ".join(str(r.get(k) or "") for k in ("opportunity", "customer_name", "estimation", "quotation", "sales_owner", "estimator", "stage", "notes")).lower()
			if f.search not in hay:
				return False
		return True

	rows = [r for r in rows if keep(r)]
	return rows, (frm, to, label), truncated


# --------------------------------------------------------------------------- cards
def _sum(rows, key):
	return sum(flt(r.get(key)) for r in rows if r.get(key) is not None)


def build_cards(rows):
	by = lambda *stages: [r for r in rows if r.stage in stages]
	priced = [r for r in rows if r.price and r.cost is not None]  # rows with an actual price; empty drafts carry no margin
	price_total, cost_total = _sum(priced, "price"), _sum(priced, "cost")
	gp_total = price_total - cost_total
	won, lost, expired = by(WON), by(LOST), by(EXPIRED)
	decided = len(won) + len(lost) + len(expired)
	decided_value = _sum(won, "price") + _sum(lost, "price") + _sum(expired, "price")
	days = [r.days_to_quote for r in rows if r.days_to_quote is not None]
	opps = {r.opportunity for r in rows}
	not_won = by(LOST, EXPIRED, CANCELLED)
	card = lambda key, label, count=None, amount=None, sub=None, stages=None, kind="money", tone="": {
		"key": key, "label": label, "count": count, "amount": None if amount is None else round(amount, 2),
		"sub": sub, "stages": stages, "kind": kind, "tone": tone}
	return [
		card("all", _("Opportunities"), len(opps), _sum(rows, "price"), _("{0} rows · total quoting price").format(len(rows)), None, tone="ink"),
		card("awaiting", _("Awaiting Estimate"), len(by(AWAITING)), None, _("open, no estimate yet"), [AWAITING], tone="grey"),
		card("estimating", _("Estimating"), len(by(ESTIMATING)), _sum(by(ESTIMATING), "price"), _("estimate in progress"), [ESTIMATING], tone="orange"),
		card("qdraft", _("Quotation Draft"), len(by(Q_DRAFT, GENERATED)), _sum(by(Q_DRAFT, GENERATED), "price"), _("generated, not yet sent"), [Q_DRAFT, GENERATED], tone="purple"),
		card("quoted", _("Quoted"), len(by(QUOTED)), _sum(by(QUOTED), "price"), _("submitted, awaiting customer"), [QUOTED], tone="blue"),
		card("won", _("Won"), len(won), _sum(won, "price"),
			_("win rate {0}% by count · {1}% by value").format(round(len(won) / decided * 100, 1) if decided else 0,
				round(_sum(won, "price") / decided_value * 100, 1) if decided_value else 0), [WON], tone="green"),
		card("notwon", _("Lost / Expired / Cancelled"), len(not_won), _sum(not_won, "price"),
			_("{0} lost · {1} expired · {2} cancelled").format(len(lost), len(expired), len(by(CANCELLED))), [LOST, EXPIRED, CANCELLED], tone="red"),
		card("margin", _("Expected Margin"), len(priced), gp_total, _("{0}% of {1} quoting price").format(round(gp_total / price_total * 100, 1) if price_total else 0,
			frappe.format_value(price_total, {"fieldtype": "Float", "precision": 2})), None, tone="ink"),
		card("cost", _("Estimated Cost"), len(priced), cost_total,
			_("materials {0} · operations {1}").format(frappe.format_value(_sum(priced, "materials_cost"), {"fieldtype": "Float", "precision": 0}),
				frappe.format_value(_sum(priced, "operations_cost"), {"fieldtype": "Float", "precision": 0})), None, tone="ink"),
		card("speed", _("Avg Days to Quote"), len(days), round(sum(days) / len(days), 1) if days else None,
			_("fastest {0} · slowest {1} days").format(min(days), max(days)) if days else _("no submitted quotations"), None, kind="days", tone="ink"),
	]


def sort_rows(rows, sort_by, sort_order):
	key = sort_by if sort_by in COLUMN_MAP else "opportunity_date"
	desc = (sort_order or "desc").lower() == "desc"
	present = [r for r in rows if r.get(key) is not None]
	missing = [r for r in rows if r.get(key) is None]
	present.sort(key=lambda r: (str(r.get(key)).lower() if isinstance(r.get(key), str) else r.get(key)), reverse=desc)
	return present + missing


# --------------------------------------------------------------------------- endpoints
def _require():
	frappe.has_permission(EST, "read", throw=True)


def pdf_available():
	return bool(shutil.which("wkhtmltopdf"))


@frappe.whitelist()
def get_report_meta():
	_require()
	from armoplast.estimation.settings import get_settings

	company = frappe.defaults.get_user_default("Company") or frappe.defaults.get_global_default("company")
	return {
		"presets": [{"value": v, "label": _(l)} for v, l in PRESETS], "date_bases": [{"value": v, "label": _(l)} for v, l in DATE_BASES],
		"stages": [{"value": s, "color": STAGE_COLOR[s]} for s in STAGES], "estimation_statuses": ESTIMATION_STATUSES,
		"quotation_statuses": QUOTATION_STATUSES,
		"columns": [{"key": k, "label": _(l), "type": t, "visible": bool(v)} for k, l, t, _w, v in COLUMNS],
		"pdf_available": pdf_available(), "company": company, "margin_warning": flt(get_settings().min_margin_warning),
		"max_rows": MAX_ROWS,
	}


@frappe.whitelist()
def get_report(filters=None):
	_require()
	f = parse_filters(filters)
	rows, rng, truncated = build_rows(f)
	rows = sort_rows(rows, f.get("sort_by"), f.get("sort_order"))
	currencies = sorted({r.currency for r in rows if r.currency})
	frm, to, label = rng
	return {
		"rows": rows, "cards": build_cards(rows), "currency": currencies[0] if currencies else frappe.defaults.get_global_default("currency"),
		"currencies": currencies, "truncated": truncated,
		"range": {"from": str(frm) if frm else None, "to": str(to) if to else None, "label": label},
		"applied": [{"label": a, "value": b} for a, b in describe_filters(f, rng)], "generated_at": str(now_datetime())[:19],
	}


def _export_context(filters, columns, sort_by, sort_order):
	_require()
	f = parse_filters(filters)
	if sort_by:
		f["sort_by"], f["sort_order"] = sort_by, sort_order
	rows, rng, truncated = build_rows(f)
	rows = sort_rows(rows, f.get("sort_by"), f.get("sort_order"))
	cols = json.loads(columns) if isinstance(columns, str) and columns else (columns or [])
	cols = [c for c in cols if c in COLUMN_MAP] or [c[0] for c in COLUMNS if c[4]]
	currencies = sorted({r.currency for r in rows if r.currency})
	return frappe._dict(
		f=f, rows=rows, rng=rng, truncated=truncated, cols=[COLUMN_MAP[c] for c in cols], cards=build_cards(rows),
		currency=currencies[0] if currencies else (frappe.defaults.get_global_default("currency") or ""), currencies=currencies,
		applied=describe_filters(f, rng), user=get_fullname(frappe.session.user), when=str(now_datetime())[:16],
	)


def _fmt_card(c, currency):
	if c["kind"] == "days":
		return "" if c["amount"] is None else f"{c['amount']:g} {_('days')}"
	return "" if c["amount"] is None else f"{currency} {c['amount']:,.2f}"


@frappe.whitelist(methods=["POST"])
def export_excel(filters=None, columns=None, sort_by=None, sort_order=None):
	from openpyxl import Workbook
	from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
	from openpyxl.utils import get_column_letter

	ctx = _export_context(filters, columns, sort_by, sort_order)
	wb = Workbook()
	ws = wb.active
	ws.title = "Pipeline Report"
	ink, soft, white = "1F1F1F", "F2F2F2", "FFFFFF"
	head_font, thin = Font(bold=True, color=white, size=10), Side(style="thin", color="DDDDDD")
	fills = {"green": "D9F2E3", "red": "F9DAD6", "blue": "DCE8FA", "orange": "FCE9CC", "purple": "E8DDF5", "grey": "E7E7E7"}

	ws["A1"] = _("Estimation Pipeline Report")
	ws["A1"].font = Font(bold=True, size=16)
	ws["A2"] = " | ".join(f"{a}: {b}" for a, b in ctx.applied)
	ws["A2"].font = Font(size=9, color="555555")
	ws["A3"] = _("Generated {0} by {1} · amounts in {2} · cost is estimated, not realised").format(ctx.when, ctx.user, ctx.currency)
	ws["A3"].font = Font(size=9, color="555555")
	if len(ctx.currencies) > 1:
		ws["A4"] = _("Warning: rows span several currencies ({0}); totals mix them. Filter by Company.").format(", ".join(ctx.currencies))
		ws["A4"].font = Font(bold=True, color="B42318", size=9)
	if ctx.truncated:
		ws["A5"] = _("Only the first {0} rows are included — narrow the filters.").format(MAX_ROWS)
		ws["A5"].font = Font(bold=True, color="B42318", size=9)

	r = 7
	ws.cell(r, 1, _("Summary")).font = Font(bold=True, size=11)
	r += 1
	for i, h in enumerate([_("Metric"), _("Count"), _("Amount"), _("Detail")], start=1):
		cell = ws.cell(r, i, h)
		cell.font, cell.fill = head_font, PatternFill("solid", fgColor=ink)
	for c in ctx.cards:
		r += 1
		ws.cell(r, 1, c["label"]).font = Font(bold=True)
		ws.cell(r, 2, c["count"])
		a = ws.cell(r, 3, c["amount"])
		a.number_format = "0.0" if c["kind"] == "days" else "#,##0.00"
		ws.cell(r, 4, c["sub"])
	r += 2

	hdr_row = r
	for i, (key, label, typ, _w, _v) in enumerate(ctx.cols, start=1):
		cell = ws.cell(hdr_row, i, _(label))
		cell.font, cell.fill = head_font, PatternFill("solid", fgColor=ink)
		cell.alignment = Alignment(horizontal="center" if typ not in ("money", "percent") else "right", vertical="center", wrap_text=True)
	ws.row_dimensions[hdr_row].height = 30
	for rr, row in enumerate(ctx.rows, start=hdr_row + 1):
		for i, (key, label, typ, _w, _v) in enumerate(ctx.cols, start=1):
			v = row.get(key)
			if typ == "date" and v:
				v = getdate(v)
			cell = ws.cell(rr, i, v)
			cell.border = Border(bottom=thin)
			if typ == "money":
				cell.number_format = "#,##0.00"
			elif typ == "percent":
				cell.number_format = '0.00"%"'
				if v is not None and v < 0:
					cell.font = Font(color="B42318", bold=True)
			elif typ == "date":
				cell.number_format = "dd-mmm-yyyy"
				cell.alignment = Alignment(horizontal="center")
			elif typ == "int":
				cell.alignment = Alignment(horizontal="center")
			if key == "stage":
				cell.fill = PatternFill("solid", fgColor=fills.get(STAGE_COLOR.get(v), soft))
				cell.alignment = Alignment(horizontal="center")
	last = hdr_row + len(ctx.rows)
	idx = {c[0]: i for i, c in enumerate(ctx.cols, start=1)}
	if ctx.rows:
		tr = last + 1
		ws.cell(tr, 1, _("Total (visible rows)")).font = Font(bold=True)
		for key in ("cost", "price", "gp", "materials_cost", "operations_cost"):
			if key in idx:
				L = get_column_letter(idx[key])
				c = ws.cell(tr, idx[key], f"=SUBTOTAL(109,{L}{hdr_row + 1}:{L}{last})")
				c.number_format, c.font = "#,##0.00", Font(bold=True)
		if "margin" in idx and "price" in idx and "cost" in idx:
			P, C = get_column_letter(idx["price"]), get_column_letter(idx["cost"])
			c = ws.cell(tr, idx["margin"], f"=IF({P}{tr}=0,0,({P}{tr}-{C}{tr})/{P}{tr}*100)")
			c.number_format, c.font = '0.00"%"', Font(bold=True)
		if "days_to_quote" in idx:
			L = get_column_letter(idx["days_to_quote"])
			c = ws.cell(tr, idx["days_to_quote"], f"=IFERROR(SUBTOTAL(101,{L}{hdr_row + 1}:{L}{last}),\"\")")
			c.number_format, c.font = "0.0", Font(bold=True)
		for i in range(1, len(ctx.cols) + 1):
			ws.cell(tr, i).fill = PatternFill("solid", fgColor=soft)
		ws.auto_filter.ref = f"A{hdr_row}:{get_column_letter(len(ctx.cols))}{last}"
	ws.freeze_panes = ws.cell(hdr_row + 1, 2)
	for i, (key, label, typ, w, _v) in enumerate(ctx.cols, start=1):
		ws.column_dimensions[get_column_letter(i)].width = max(11, min(38, w * 1.9 if typ not in ("money",) else 15))
	ws.column_dimensions["A"].width = max(ws.column_dimensions["A"].width or 0, 24)
	ws.sheet_view.showGridLines = False
	ws.page_setup.orientation = "landscape"
	ws.page_setup.fitToWidth = 1
	ws.page_setup.fitToHeight = 0
	from openpyxl.worksheet.properties import PageSetupProperties

	ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
	ws.print_title_rows = f"{hdr_row}:{hdr_row}"

	ws2 = wb.create_sheet("Filters")
	ws2["A1"], ws2["B1"] = _("Filter"), _("Value")
	for c in (ws2["A1"], ws2["B1"]):
		c.font, c.fill = head_font, PatternFill("solid", fgColor=ink)
	for n, (a, b) in enumerate(ctx.applied, start=2):
		ws2.cell(n, 1, a)
		ws2.cell(n, 2, b)
	ws2.column_dimensions["A"].width, ws2.column_dimensions["B"].width = 24, 90

	buf = io.BytesIO()
	wb.save(buf)
	frappe.response["filename"] = f"estimation-pipeline-{nowdate()}.xlsx"
	frappe.response["filecontent"] = buf.getvalue()
	frappe.response["type"] = "download"


def _fmt_cell(row, key, typ, currency):
	v = row.get(key)
	if v is None or v == "":
		return "—" if typ in ("money", "percent", "int", "date") else ""
	if typ == "money":
		return f"{flt(v):,.2f}"
	if typ == "percent":
		return f"{flt(v):.2f}%"
	if typ == "date":
		return getdate(v).strftime("%d %b %Y")
	return str(v)


PDF_TEMPLATE = """
<!doctype html><html><head><meta charset="utf-8"><style>
 body{font-family:Helvetica,Arial,sans-serif;color:#1f1f1f;font-size:8px;margin:0}
 h1{font-size:17px;margin:0 0 2px} .muted{color:#666} .small{font-size:7px}
 .warn{color:#b42318;font-weight:bold;margin:3px 0}
 table.cards{width:100%;border-collapse:separate;border-spacing:4px;margin:6px 0 8px}
 table.cards td{border:1px solid #bbb;border-radius:4px;padding:5px 7px;vertical-align:top;width:20%}
 .cl{font-size:6.5px;text-transform:uppercase;letter-spacing:.05em;color:#666}
 .cv{font-size:11px;font-weight:bold;margin:1px 0} .cc{font-size:8px} .cs{font-size:6.5px;color:#666}
 table.data{width:100%;border-collapse:collapse}
 table.data thead{display:table-header-group} table.data tr{page-break-inside:avoid}
 table.data th{background:#1f1f1f;color:#fff;padding:4px 3px;font-size:7px;text-align:left;border:1px solid #1f1f1f}
 table.data td{padding:3px;border-bottom:1px solid #ddd;vertical-align:top;word-wrap:break-word}
 .num{text-align:right;white-space:nowrap} .ctr{text-align:center;white-space:nowrap}
 .neg{color:#b42318;font-weight:bold} .tot td{border-top:2px solid #1f1f1f;font-weight:bold;background:#f2f2f2}
 .st{display:inline-block;padding:1px 5px;border-radius:8px;font-size:6.5px;font-weight:bold;white-space:nowrap}
 .st-green{background:#d9f2e3}.st-red{background:#f9dad6}.st-blue{background:#dce8fa}.st-orange{background:#fce9cc}.st-purple{background:#e8ddf5}.st-grey{background:#e7e7e7}
</style></head><body>
<h1>{{ title|e }}</h1>
<div class="muted small">{% for a, b in applied %}<b>{{ a|e }}:</b> {{ b|e }}{% if not loop.last %} &nbsp;|&nbsp; {% endif %}{% endfor %}</div>
<div class="muted small">{{ _("Generated {0} by {1}").format(when, user)|e }} · {{ _("amounts in {0}").format(currency)|e }} · {{ _("cost is estimated, not realised") }}</div>
{% if mixed %}<div class="warn">{{ _("Rows span several currencies ({0}); totals mix them.").format(currencies)|e }}</div>{% endif %}
{% if truncated %}<div class="warn">{{ _("Only the first {0} rows are included.").format(max_rows) }}</div>{% endif %}
<table class="cards">
{% for chunk in card_rows %}<tr>{% for c in chunk %}<td>
 <div class="cl">{{ c.label|e }}</div>
 <div class="cv">{% if c.amount_text %}{{ c.amount_text|e }}{% else %}{{ c.count }}{% endif %}</div>
 <div class="cc">{% if c.amount_text and c.count is not none and c.kind != "days" %}{{ c.count }} {{ _("items") }}{% endif %}</div>
 <div class="cs">{{ (c.sub or "")|e }}</div></td>{% endfor %}</tr>{% endfor %}
</table>
<table class="data"><thead><tr>
{% for col in cols %}<th style="width:{{ col.width }}%" class="{{ 'num' if col.type in ('money','percent') else ('ctr' if col.type in ('date','int') else '') }}">{{ col.label|e }}</th>{% endfor %}
</tr></thead><tbody>
{% for row in rows %}<tr>{% for cell in row %}{{ cell }}{% endfor %}</tr>{% endfor %}
{% if rows %}<tr class="tot">{% for cell in totals %}<td class="{{ cell.cls }}">{{ cell.text|e }}</td>{% endfor %}</tr>{% endif %}
</tbody></table>
{% if not rows %}<p class="muted">{{ _("No rows match the selected filters.") }}</p>{% endif %}
</body></html>
"""


def _pdf_html(ctx):
	"""Standalone, print-ready HTML (also used as the browser 'Save as PDF' fallback)."""
	cols = ctx.cols
	total_w = sum(c[3] for c in cols) or 1
	col_meta = [frappe._dict(label=_(c[1]), type=c[2], width=round(c[3] / total_w * 100, 2)) for c in cols]
	html_rows = []
	for row in ctx.rows:
		cells = []
		for key, label, typ, _w, _v in cols:
			text = frappe.utils.escape_html(_fmt_cell(row, key, typ, ctx.currency))
			cls = "num" if typ in ("money", "percent") else "ctr" if typ in ("date", "int") else ""
			if typ == "percent" and row.get(key) is not None and row.get(key) < 0:
				cls += " neg"
			if typ == "stage":
				text = f'<span class="st st-{STAGE_COLOR.get(row.get(key), "grey")}">{text}</span>'
			cells.append(f'<td class="{cls}">{text}</td>')
		html_rows.append(cells)
	idx = {c[0]: i for i, c in enumerate(cols)}
	priced = [r for r in ctx.rows if r.price is not None and r.cost is not None]
	sums = {k: sum(flt(r.get(k)) for r in ctx.rows if r.get(k) is not None) for k in ("cost", "price", "gp", "materials_cost", "operations_cost")}
	days = [r.days_to_quote for r in ctx.rows if r.days_to_quote is not None]
	totals = []
	for i, (key, label, typ, _w, _v) in enumerate(cols):
		text = _("Total") if i == 0 else ""
		if key in sums:
			text = f"{sums[key]:,.2f}"
		elif key == "margin":
			p = sum(r.price for r in priced)
			text = f"{(p - sum(r.cost for r in priced)) / p * 100:.2f}%" if p else ""
		elif key == "days_to_quote" and days:
			text = f"{sum(days) / len(days):.1f}"
		totals.append(frappe._dict(text=text, cls="num" if typ in ("money", "percent") else "ctr" if typ in ("date", "int") else ""))
	cards = []
	for c in ctx.cards:
		cards.append(frappe._dict(c, amount_text=_fmt_card(c, ctx.currency)))
	per_row = 5
	return frappe.render_template(PDF_TEMPLATE, {
		"title": _("Estimation Pipeline Report"), "applied": ctx.applied, "when": ctx.when, "user": ctx.user, "currency": ctx.currency,
		"mixed": len(ctx.currencies) > 1, "currencies": ", ".join(ctx.currencies), "truncated": ctx.truncated, "max_rows": MAX_ROWS,
		"card_rows": [cards[i:i + per_row] for i in range(0, len(cards), per_row)], "cols": col_meta,
		"rows": html_rows, "totals": totals,
	})


@frappe.whitelist(methods=["POST"])
def export_pdf(filters=None, columns=None, sort_by=None, sort_order=None):
	from frappe.utils.pdf import get_pdf

	if not pdf_available():
		frappe.throw(_("PDF generation needs wkhtmltopdf on the server. Use the print view (Save as PDF) instead."), title=_("PDF engine missing"))
	ctx = _export_context(filters, columns, sort_by, sort_order)
	pdf = get_pdf(_pdf_html(ctx), {"orientation": "Landscape", "page-size": "A4", "margin-top": "10mm", "margin-bottom": "12mm",
		"margin-left": "8mm", "margin-right": "8mm", "footer-right": "Page [page] of [topage]", "footer-font-size": "7",
		"footer-left": f"{ctx.user} · {ctx.when}"})
	frappe.response["filename"] = f"estimation-pipeline-{nowdate()}.pdf"
	frappe.response["filecontent"] = pdf
	frappe.response["type"] = "download"


@frappe.whitelist(methods=["POST"])
def get_print_html(filters=None, columns=None, sort_by=None, sort_order=None):
	"""Print-ready HTML for the browser's 'Save as PDF' (used when the server has no PDF engine)."""
	return _pdf_html(_export_context(filters, columns, sort_by, sort_order))


# --------------------------------------------------------------------------- submitted-on stamp
def stamp_submitted_on(doc, method=None):
	"""Quotation on_submit hook: record exactly when the Quotation was submitted."""
	if doc.meta.has_field("armo_submitted_on"):
		doc.db_set("armo_submitted_on", now_datetime(), update_modified=False)
