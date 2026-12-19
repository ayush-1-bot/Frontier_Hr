"""An employee's previous Attendance Requests, for HR reviewing a new one.

Status comes from the Attendance Request Approval workflow
(patches/add_attendance_request_workflow). A request from before the workflow,
or from a site that has turned it off, falls back to docstatus.
"""

import frappe
from frappe import _
from frappe.utils import date_diff, flt

HR_ROLES = {"HR Manager", "HR User", "System Manager"}

STATUS_BY_DOCSTATUS = {0: "Pending", 1: "Approved", 2: "Cancelled"}


@frappe.whitelist()
def get_previous_requests(employee, exclude=None, limit=5):
	"""The employee's last `limit` Attendance Requests, newest first."""
	if not HR_ROLES.intersection(frappe.get_roles()):
		frappe.throw(_("Only HR can view previous Attendance Requests."), frappe.PermissionError)

	has_state = frappe.get_meta("Attendance Request").has_field("workflow_state")
	fields = ["name", "creation", "from_date", "to_date", "half_day", "docstatus", "reason", "explanation"]
	if has_state:
		fields.append("workflow_state")

	filters = {"employee": employee}
	if exclude:
		filters["name"] = ("!=", exclude)

	rows = frappe.get_list(
		"Attendance Request",
		filters=filters,
		fields=fields,
		order_by="creation desc",
		limit_page_length=min(int(limit), 20),
	)
	for row in rows:
		# With the workflow a request goes to HR the moment it is saved, so
		# creation is the day it was requested.
		row.request_date = row.creation.date()
		row.status = row.get("workflow_state") or STATUS_BY_DOCSTATUS[row.docstatus]
		# Calendar days asked for; holidays inside the range are counted.
		row.days = flt(date_diff(row.to_date, row.from_date) + 1 - (0.5 if row.half_day else 0), 1)
	return rows
