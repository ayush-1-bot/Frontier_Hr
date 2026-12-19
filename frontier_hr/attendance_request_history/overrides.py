"""Keep a rejected request on record (Attendance Request, Short Leave Request).

A Rejected request stays a draft (see frontier_hr/approval_workflow.py),
and Frappe's workflow only enforces "who may edit in this state" in the browser.
Without this an employee could edit a rejected request through the API, or
delete it, and it would drop out of the history HR reviews new requests against.
"""

import frappe
from frappe import _

from frontier_hr.attendance_request_history.api import HR_ROLES

REJECTED = "Rejected"


def _is_hr():
	return bool(HR_ROLES.intersection(frappe.get_roles()))


def protect_rejected(doc, method=None):
	before = doc.get_doc_before_save()
	if before and before.get("workflow_state") == REJECTED and not _is_hr():
		frappe.throw(_("This request was rejected and can no longer be changed. Please raise a new one."))


def block_rejected_delete(doc, method=None):
	if doc.get("workflow_state") == REJECTED and not _is_hr():
		frappe.throw(_("A rejected request cannot be deleted."))
