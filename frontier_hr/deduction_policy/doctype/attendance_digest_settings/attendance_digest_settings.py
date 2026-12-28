# Copyright (c) 2026, Frontier Softech
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint

# Past the 28th a monthly schedule would skip February, so the day is capped
# rather than silently moved.
MAX_MONTH_DAY = 28


class AttendanceDigestSettings(Document):
	def validate(self):
		self.validate_send_time()
		self.validate_monthly_day()
		self.validate_recipients()

	def validate_send_time(self):
		if not 0 <= cint(self.send_hour) <= 23:
			frappe.throw(_("Send Hour must be between 0 and 23, not {0}.").format(self.send_hour))
		if not 0 <= cint(self.send_minute) <= 59:
			frappe.throw(_("Send Minute must be between 0 and 59, not {0}.").format(self.send_minute))

	def validate_monthly_day(self):
		if not cint(self.monthly_enabled):
			return
		day = cint(self.monthly_day)
		if not 1 <= day <= MAX_MONTH_DAY:
			frappe.throw(
				_(
					"Day of Month must be between 1 and {0}, not {1}. A later day would be skipped in February."
				).format(MAX_MONTH_DAY, self.monthly_day)
			)

	def validate_recipients(self):
		"""A monthly schedule with nobody on it would run every month and send
		nothing, which looks the same as a broken job."""
		if not cint(self.monthly_enabled):
			return
		if not self.monthly_recipients:
			frappe.throw(_("Add at least one Monthly Recipient, or turn Send Monthly off."))

		# The same person may be listed once per branch; see _roll_up_recipients.
		seen = set()
		for row in self.monthly_recipients:
			key = (row.employee, row.branch or None)
			if key in seen:
				frappe.throw(
					_("Row {0}: {1} is listed twice for {2}.").format(
						row.idx, row.employee, row.branch or _("the whole company")
					)
				)
			seen.add(key)
