"""Rebuild HR's dashboard with Timesheet Hours as its last block, below Absent
Today. See frontier_hr/hr_dashboard.py.
"""

from frontier_hr.hr_dashboard import build


def execute():
	build()
