"""Armoplast workspace "Order Flow" strip: live, permission-aware stage counts.

The strip is a Custom HTML Block (no module field, so it can't ship as a
standard JSON record) — `ensure_flow_block` upserts it on every migrate.
"""

import frappe
from frappe import _

BLOCK_NAME = "Armoplast Order Flow"

# key, label, doctype, filters, hint, value field (optional)
STAGES = [
	("opportunity", "Opportunities", "Opportunity", {"status": ["in", ["Open", "Replied"]]}, "open enquiries", None),
	("estimation", "Estimations", "Armoplast Estimation", {"status": ["in", ["Draft", "Ready"]]}, "in progress", None),
	("quotation", "Quotations", "Quotation", {"docstatus": 1, "status": ["in", ["Open", "Replied"]]}, "awaiting customer", "base_grand_total"),
	("sales_order", "Sales Orders", "Sales Order", {"docstatus": 1, "status": ["in", ["To Deliver and Bill", "To Deliver"]]}, "to deliver", "base_grand_total"),
	("purchase", "Purchases", "Purchase Order", {"docstatus": 1, "status": ["in", ["To Receive and Bill", "To Receive"]]}, "to receive", "base_grand_total"),
	("work_order", "Work Orders", "Work Order", {"docstatus": 1, "status": ["in", ["Not Started", "In Process"]]}, "in production", None),
	("delivery", "Delivery Notes", "Delivery Note", {"docstatus": 0}, "drafts to submit", None),
	("invoice", "Sales Invoices", "Sales Invoice", {"docstatus": 1, "outstanding_amount": [">", 0]}, "unpaid", "outstanding_amount"),
]


@frappe.whitelist()
def get_flow_counts(company=None):
	company = company or frappe.defaults.get_user_default("Company")
	out = []
	for key, label, doctype, filters, hint, value_field in STAGES:
		row = {"key": key, "label": _(label), "doctype": doctype, "hint": _(hint), "filters": filters,
			"count": None, "value": None}
		if not frappe.has_permission(doctype, "read"):
			out.append(row)
			continue
		flt = dict(filters)
		if company and frappe.get_meta(doctype).has_field("company"):
			flt["company"] = company
		fields = ["count(name) as n"]
		if value_field:
			fields.append(f"sum({value_field}) as v")
		res = frappe.get_list(doctype, filters=flt, fields=fields, as_list=True)
		row["count"] = int(res[0][0] or 0) if res else 0
		if value_field and res:
			row["value"] = float(res[0][1] or 0)
		out.append(row)
	currency = frappe.get_cached_value("Company", company, "default_currency") if company else None
	return {"company": company, "currency": currency, "stages": out}


HTML = """
<div class="ap-flow">
  <div class="ap-flow-head">
    <div>
      <div class="ap-flow-title">Order Flow</div>
      <div class="ap-flow-sub">Opportunity &rarr; Estimation &rarr; Quotation &rarr; Sales Order &rarr; Purchase / Production &rarr; Delivery &rarr; Invoice</div>
    </div>
    <div class="ap-flow-actions">
      <button class="btn btn-xs btn-default ap-refresh">Refresh</button>
      <button class="btn btn-xs btn-primary ap-new-opp">+ Opportunity</button>
      <button class="btn btn-xs btn-default ap-estimate">Smart Estimation</button>
    </div>
  </div>
  <div class="ap-flow-track"><div class="ap-flow-loading">Loading…</div></div>
</div>
"""

STYLE = """
.ap-flow { border: 1px solid var(--border-color); border-radius: 12px; padding: 16px 18px;
  background: linear-gradient(135deg, var(--card-bg) 0%, var(--subtle-fg) 100%); }
.ap-flow-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; flex-wrap: wrap; margin-bottom: 14px; }
.ap-flow-title { font-size: 16px; font-weight: 600; color: var(--heading-color); }
.ap-flow-sub { font-size: 12px; color: var(--text-muted); margin-top: 2px; }
.ap-flow-actions { display: flex; gap: 6px; flex-wrap: wrap; }
.ap-flow-track { display: grid; grid-template-columns: repeat(8, minmax(0, 1fr)); gap: 10px; }
.ap-stage { position: relative; cursor: pointer; border-radius: 10px; padding: 10px; background: var(--card-bg);
  border: 1px solid var(--border-color); border-top: 3px solid var(--ap-c); display: flex; flex-direction: column; transition: transform .12s, box-shadow .12s; min-width: 0; }
.ap-stage:hover { transform: translateY(-2px); box-shadow: var(--shadow-md); }
.ap-stage:focus-visible { outline: 2px solid var(--ap-c); outline-offset: 2px; }
.ap-stage-step { font-size: 10px; letter-spacing: .06em; text-transform: uppercase; color: var(--text-muted); }
.ap-stage-label { font-size: 12px; font-weight: 600; color: var(--heading-color); line-height: 1.25; min-height: 2.5em; overflow-wrap: normal; }
.ap-stage-count { font-size: 26px; font-weight: 700; line-height: 1.15; margin-top: 6px; color: var(--ap-c); }
.ap-stage-hint { font-size: 11px; color: var(--text-muted); }
.ap-stage-value { font-size: 11px; color: var(--text-color); margin-top: 4px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.ap-stage.ap-none { opacity: .55; cursor: default; }
.ap-stage.ap-zero .ap-stage-count { color: var(--text-light); }
.ap-flow-loading { grid-column: 1 / -1; color: var(--text-muted); font-size: 12px; }
@media (max-width: 1200px) { .ap-flow-track { grid-template-columns: repeat(4, minmax(0, 1fr)); } }
@media (max-width: 640px)  { .ap-flow-track { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
"""

SCRIPT = """
const COLORS = {opportunity:'#2490EF', estimation:'#7575FF', quotation:'#ECAD4B', sales_order:'#29CD42',
  purchase:'#FF8D4D', work_order:'#5E64FF', delivery:'#14B8A6', invoice:'#E24C4C'};
const track = root_element.querySelector('.ap-flow-track');
const esc = (s) => frappe.utils.escape_html(String(s == null ? '' : s));

function open_list(stage) {
  const f = {};
  Object.entries(stage.filters || {}).forEach(([k, v]) => { f[k] = v; });
  frappe.route_options = f;
  frappe.set_route('List', stage.doctype);
}

function render(data) {
  track.innerHTML = '';
  (data.stages || []).forEach((s, i) => {
    const el = document.createElement('div');
    const none = s.count === null;
    el.className = 'ap-stage' + (none ? ' ap-none' : '') + (s.count === 0 ? ' ap-zero' : '');
    el.style.setProperty('--ap-c', COLORS[s.key] || 'var(--primary)');
    el.tabIndex = none ? -1 : 0;
    el.setAttribute('role', 'button');
    let value = '';
    if (s.value) value = `<div class="ap-stage-value">${esc(format_currency(s.value, data.currency, 0))}</div>`;
    el.innerHTML = `<div class="ap-stage-step">Step ${i + 1}</div>
      <div class="ap-stage-label" title="${esc(s.label)}">${esc(s.label)}</div>
      <div class="ap-stage-count">${none ? '—' : esc(s.count)}</div>
      <div class="ap-stage-hint">${none ? esc(__('no access')) : esc(s.hint)}</div>${value}`;
    if (!none) {
      el.addEventListener('click', () => open_list(s));
      el.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); open_list(s); } });
    }
    track.appendChild(el);
  });
}

function load() {
  frappe.call('armoplast.estimation.flow.get_flow_counts').then((r) => render(r.message || {}))
    .catch(() => { track.innerHTML = '<div class="ap-flow-loading">Could not load counts.</div>'; });
}

root_element.querySelector('.ap-refresh').addEventListener('click', load);
root_element.querySelector('.ap-new-opp').addEventListener('click', () => frappe.new_doc('Opportunity'));
root_element.querySelector('.ap-estimate').addEventListener('click', () => frappe.set_route('smart-estimation'));
load();
"""


def ensure_flow_block():
	if not frappe.db.exists("DocType", "Custom HTML Block"):
		return
	values = {"html": HTML.strip(), "style": STYLE.strip(), "script": SCRIPT.strip(), "private": 0}
	if frappe.db.exists("Custom HTML Block", BLOCK_NAME):
		doc = frappe.get_doc("Custom HTML Block", BLOCK_NAME)
		if all((doc.get(k) or "") == (v or "") for k, v in values.items() if k != "private") and not doc.private:
			return
		doc.update(values)
		doc.save(ignore_permissions=True)
	else:
		frappe.get_doc({"doctype": "Custom HTML Block", **values}).insert(
			ignore_permissions=True, set_name=BLOCK_NAME
		)
