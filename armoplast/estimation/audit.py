"""Server-side audit trail (Armoplast Estimation Log).

Users cannot create log entries themselves (the DocType grants no create permission);
this writer is the single, narrowly scoped place that inserts them on the system's behalf.
"""

import json

import frappe


def log_event(event, estimation=None, details=None, line_id=None, reference_doctype=None, reference_name=None):
	entry = frappe.get_doc(
		{
			"doctype": "Armoplast Estimation Log",
			"estimation": estimation if estimation and frappe.db.exists("Armoplast Estimation", estimation) else None,
			"event": event,
			"line_id": line_id,
			"user": frappe.session.user,
			"reference_doctype": reference_doctype,
			"reference_name": reference_name,
			"details": json.dumps(details or {}, default=str, indent=1),
		}
	)
	entry.flags.ignore_permissions = True  # audit writer only – see module docstring
	entry.insert()
	return entry.name
