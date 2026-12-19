"""Rebuild HR's dashboard with the Short Leave Requests section.

build() drops its own earlier blocks and lays them out again, so this is the
same layout a new site gets from build_hr_dashboard.
"""

from frontier_hr.hr_dashboard import build


def execute():
	build()
