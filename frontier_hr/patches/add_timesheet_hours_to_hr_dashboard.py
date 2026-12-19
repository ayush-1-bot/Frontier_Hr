"""Rebuild HR's dashboard with the Timesheet Hours block (employee-wise, with
filters) above Absent Today. See frontier_hr/hr_dashboard.py.
"""

from frontier_hr.hr_dashboard import build


def execute():
	build()
