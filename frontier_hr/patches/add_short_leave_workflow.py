"""Give Short Leave Request a real Pending / Approved / Rejected status.

Like Attendance Request, approving one was submitting it and there was no
reject, so HR's dashboard could not count rejections. See
frontier_hr/approval_workflow.py.

A Rejected request stays a draft. The balance only counts submitted requests,
so it costs the employee nothing; validate_overlap skips it so the same hours
can be asked for again.
"""

from frontier_hr.approval_workflow import create_approval_workflow


def execute():
	create_approval_workflow("Short Leave Request", "Short Leave Request Approval")
