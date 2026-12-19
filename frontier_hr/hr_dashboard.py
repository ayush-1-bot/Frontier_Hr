"""HR's requests overview on the Shift & Attendance dashboard.

    Attendance Requests          | Leave Applications
      Pending Approved Rejected  |   Pending Approved Rejected
      requests to review         |   applications to review
    Upcoming Birthdays           | Short Leave Requests
      birthday list              |   Pending Approved Rejected
                                 |   short leaves to review
    Absent Today (full width)
    Timesheet Hours (full width)

The "to review" lists are Custom HTML Blocks, not Quick Lists, so HR can
Approve or Reject a pending request from the page itself (review()).

Shift & Attendance is hrms's (standard) workspace, so it is not edited in
place: the blocks go into the site's Custom Workspace customization, the same
layer an HR user's own "Edit" of the page writes to, which survives hrms
updates. Built by a patch (patches/build_hr_dashboard), so once HR moves or
removes a block it stays that way.
"""

import json
from datetime import date

import frappe
from frappe import _
from frappe.model.workflow import apply_workflow, get_workflow_name
from frappe.utils import add_days, flt, formatdate, getdate, today

WORKSPACE = "Shift & Attendance"
HR_ROLES = {"HR Manager", "HR User", "System Manager"}
ABSENT_BLOCK = "Absent Today"

AR, LA, SL = "Attendance Request", "Leave Application", "Short Leave Request"
AR_MONTH = [AR, "creation", "Timespan", "this month"]
LA_MONTH = [LA, "creation", "Timespan", "this month"]
SL_MONTH = [SL, "creation", "Timespan", "this month"]

# (name, label, colour, filters) of the count tiles inside each section's card.
# Earlier versions placed these as Number Cards; build() still drops those by
# name and label. No company filter: counts cover every company the user may read.
CARDS = {
	AR: (
		("Pending Attendance Requests", "Pending Requests", "#ECAD4B", [[AR, "workflow_state", "=", "Pending"]]),
		("Approved Attendance Requests (This Month)", "Approved Requests", "#29CD42", [[AR, "workflow_state", "=", "Approved"], AR_MONTH]),
		("Rejected Attendance Requests (This Month)", "Rejected Requests", "#CB2929", [[AR, "workflow_state", "=", "Rejected"], AR_MONTH]),
	),
	# Leave Application has its own status (no workflow): Open is waiting
	# for the approver; Approved and Rejected are both submitted.
	LA: (
		("Pending Leave Applications", "Pending Leaves", "#ECAD4B", [[LA, "status", "=", "Open"], [LA, "docstatus", "=", "0"]]),
		("Approved Leave Applications (This Month)", "Approved Leaves", "#29CD42", [[LA, "status", "=", "Approved"], [LA, "docstatus", "=", "1"], LA_MONTH]),
		("Rejected Leave Applications (This Month)", "Rejected Leaves", "#CB2929", [[LA, "status", "=", "Rejected"], LA_MONTH]),
	),
	# Short Leave Request Approval workflow (patches/add_short_leave_workflow).
	SL: (
		("Pending Short Leave Requests", "Pending Short Leaves", "#ECAD4B", [[SL, "workflow_state", "=", "Pending"]]),
		("Approved Short Leave Requests (This Month)", "Approved Short Leaves", "#29CD42", [[SL, "workflow_state", "=", "Approved"], SL_MONTH]),
		("Rejected Short Leave Requests (This Month)", "Rejected Short Leaves", "#CB2929", [[SL, "workflow_state", "=", "Rejected"], SL_MONTH]),
	),
}
# Pending-request lists with Approve / Reject buttons: (block name, filters).
# The filters are the Pending card's.
REVIEW = {
	AR: ("Attendance Requests to Review", CARDS[AR][0][3]),
	LA: ("Leave Applications to Review", CARDS[LA][0][3]),
	SL: ("Short Leave Requests to Review", CARDS[SL][0][3]),
}
# Blocks earlier versions of build() placed, dropped on rebuild (and deleted,
# where they were Custom HTML Blocks of this app).
LEGACY_BLOCKS = {"Recent Short Leave Requests", "Leave Calendar", "Attendance Request Calendar"}
BIRTHDAY_BLOCK = "Upcoming Birthdays"
BIRTHDAY_DAYS = 30
HEADERS = {AR: "Attendance Requests", LA: "Leave Applications", SL: "Short Leave Requests"}


def _check_hr():
	if not HR_ROLES.intersection(frappe.get_roles()):
		frappe.throw(_("Only HR can view this."), frappe.PermissionError)


def _d(day, fmt="d MMM yyyy"):
	return formatdate(day, fmt)


def _span(start, end):
	"""27 Nov 2026 · 23–24 Nov 2026 · 28 Nov – 2 Dec 2026 · across years in full."""
	start, end = getdate(start), getdate(end)
	if start == end:
		return _d(start)
	if start.year != end.year:
		return f"{_d(start)} – {_d(end)}"
	if start.month != end.month:
		return f"{_d(start, 'd MMM')} – {_d(end)}"
	return f"{start.day}–{_d(end)}"


def _hm(t):
	# Time fields come back as timedelta, "9:00:00" with no leading zero.
	return ":".join(str(t).split(":")[:2])


@frappe.whitelist()
def get_pending(doctype):
	"""Pending requests of one doctype, oldest first, with a one-line summary each."""
	_check_hr()
	if doctype not in REVIEW:
		frappe.throw(_("Not a reviewable request type."))
	fields = {
		AR: ["from_date", "to_date", "reason", "explanation"],
		LA: ["leave_type", "from_date", "to_date", "total_leave_days", "description"],
		SL: ["date", "from_time", "to_time", "hours", "reason"],
	}[doctype]
	rows = frappe.get_list(
		doctype,
		filters=REVIEW[doctype][1],
		fields=["name", "employee", "employee_name", *fields],
		order_by="creation asc",
		limit=100,
	)
	# Nothing pending: show the latest approved instead of an empty list.
	# The Approved card's filters without its this-month limit.
	approved = []
	if not rows:
		approved = frappe.get_list(
			doctype,
			filters=CARDS[doctype][1][3][:-1],
			fields=["name", "employee", "employee_name", *fields],
			order_by="modified desc",
			limit=10,
		)
	for r in rows + approved:
		if doctype == AR:
			r.when, r.detail = _span(r.from_date, r.to_date), " · ".join(filter(None, [r.reason, r.explanation]))
		elif doctype == LA:
			r.when = f"{_span(r.from_date, r.to_date)} ({flt(r.total_leave_days):g} {_('day') if flt(r.total_leave_days) <= 1 else _('days')})"
			r.detail = " · ".join(filter(None, [r.leave_type, r.description]))
		else:
			r.when = f"{_d(r.date)}, {_hm(r.from_time)}–{_hm(r.to_time)} ({flt(r.hours):g} h)"
			r.detail = r.reason
	# The section's cards as (label, colour, count), for blocks that show them.
	counts = [(label, color, frappe.db.count(doctype, f)) for _n, label, color, f in CARDS[doctype]]
	return {"rows": rows, "approved": approved, "counts": counts}


@frappe.whitelist(methods=["POST"])
def review(doctype, name, action):
	"""Approve or Reject one pending request.

	Attendance and Short Leave Requests go through their workflow, so its
	roles and self-approval rule apply. Leave Application has no workflow:
	it is approved or rejected by setting status and submitting, as on its
	form. Submit and workflow both check the user's own permissions.
	"""
	_check_hr()
	if doctype not in REVIEW or action not in ("Approve", "Reject"):
		frappe.throw(_("Invalid request."))
	if frappe.get_meta(doctype).has_field("workflow_state") and get_workflow_name(doctype):
		apply_workflow(frappe.get_doc(doctype, name), action)
		return
	doc = frappe.get_doc(doctype, name)
	if doc.docstatus != 0:
		frappe.throw(_("{0} is no longer pending.").format(name))
	doc.status = "Approved" if action == "Approve" else "Rejected"
	doc.submit()


@frappe.whitelist()
def get_birthdays(days=BIRTHDAY_DAYS):
	"""Active employees whose birthday falls in the next `days` days, soonest first."""
	_check_hr()
	day = getdate(today())
	out = []
	for e in frappe.get_list(
		"Employee",
		filters={"status": "Active", "date_of_birth": ("is", "set")},
		fields=["name", "employee_name", "department", "branch", "date_of_birth", "image"],
	):
		dob = getdate(e.date_of_birth)
		nxt = _birthday_in(dob, day.year)
		if nxt < day:
			nxt = _birthday_in(dob, day.year + 1)
		if (nxt - day).days <= int(days):
			e.update(on=nxt, in_days=(nxt - day).days, turns=nxt.year - dob.year)
			del e["date_of_birth"]
			out.append(e)
	return sorted(out, key=lambda e: (e.in_days, e.employee_name or ""))


@frappe.whitelist()
def get_timesheet_hours(from_date, to_date, status="", department="", project="", activity_type=""):
	"""Timesheet hours per employee for time logged between two dates.

	Counted from the log lines (Timesheet Detail.from_time), not the sheet's
	start date, so a sheet spanning the period edge is split correctly.
	Cancelled sheets never count. Also returns the departments, projects and
	activity types seen in the period, for the filter dropdowns.
	"""
	_check_hr()
	from_date, to_date = getdate(from_date), getdate(to_date)
	if from_date > to_date:
		frappe.throw(_("From date must be before To date."))

	base = ["ts.docstatus < 2", "DATE(td.from_time) BETWEEN %(from_date)s AND %(to_date)s"]
	values = {"from_date": from_date, "to_date": to_date}
	where = list(base)
	if status in ("Draft", "Submitted"):
		where.append("ts.docstatus = %(docstatus)s")
		values["docstatus"] = 0 if status == "Draft" else 1
	for field, column, value in (
		("department", "ts.department", department),
		("project", "td.project", project),
		("activity_type", "td.activity_type", activity_type),
	):
		if value:
			where.append(f"{column} = %({field})s")
			values[field] = value

	rows = frappe.db.sql(
		f"""
		SELECT ts.employee, MAX(ts.employee_name) AS employee_name, MAX(ts.department) AS department,
			SUM(td.hours) AS hours,
			SUM(CASE WHEN td.is_billable = 1 THEN td.hours ELSE 0 END) AS billable,
			COUNT(DISTINCT ts.name) AS timesheets,
			COUNT(DISTINCT DATE(td.from_time)) AS days
		FROM `tabTimesheet Detail` td
		JOIN `tabTimesheet` ts ON ts.name = td.parent
		WHERE ts.employee IS NOT NULL AND ts.employee != '' AND {" AND ".join(where)}
		GROUP BY ts.employee
		ORDER BY hours DESC
		""",
		values,
		as_dict=True,
	)
	options = frappe.db.sql(
		f"""
		SELECT DISTINCT ts.department, td.project, td.activity_type
		FROM `tabTimesheet Detail` td
		JOIN `tabTimesheet` ts ON ts.name = td.parent
		WHERE {" AND ".join(base)}
		""",
		{"from_date": from_date, "to_date": to_date},
		as_dict=True,
	)

	def distinct(field):
		return sorted({o[field] for o in options if o[field]})

	return {
		"rows": rows,
		"departments": distinct("department"),
		"projects": distinct("project"),
		"activity_types": distinct("activity_type"),
	}


def _birthday_in(dob, year):
	# 29 Feb in a non-leap year is celebrated on 1 Mar.
	try:
		return dob.replace(year=year)
	except ValueError:
		return date(year, 3, 1)


@frappe.whitelist()
def get_absent_today():
	"""Active employees with not a single check-in today.

	All companies the user may read: the site's default company is not
	where most employees are. Employees exempt from punching
	(vip_attendance) are left out. Anyone on
	approved leave today is still listed, but flagged, so HR can tell a
	missing punch from a planned absence.
	"""
	_check_hr()

	day = getdate(today())
	filters = {"status": "Active"}
	if frappe.get_meta("Employee").has_field("custom_exempt_from_attendance"):
		filters["custom_exempt_from_attendance"] = 0

	employees = frappe.get_list(
		"Employee",
		filters=filters,
		fields=["name", "employee_name", "department", "branch", "designation", "default_shift"],
		order_by="employee_name asc",
	)
	punched = set(
		frappe.get_all(
			"Employee Checkin",
			filters={"time": ["between", [day, add_days(day, 1)]]},
			pluck="employee",
			distinct=True,
		)
	)
	on_leave = dict(
		frappe.get_all(
			"Leave Application",
			filters={"docstatus": 1, "status": "Approved", "from_date": ("<=", day), "to_date": (">=", day)},
			fields=["employee", "leave_type"],
			as_list=True,
		)
	)

	absent = [e for e in employees if e.name not in punched]
	for e in absent:
		e.leave_type = on_leave.get(e.name)
	return {"date": day, "total": len(employees), "absent": absent}


ABSENT_HTML = """
<div class="absent-today">
	<div class="flex justify-between align-center" style="margin-bottom:8px">
		<div class="h5" style="margin:0"><b>Absent Today</b> <span class="text-muted at-date"></span></div>
		<div><span class="h4 at-count" style="margin:0"></span> <span class="text-muted at-total"></span></div>
	</div>
	<div class="flex" style="gap:8px;flex-wrap:wrap;margin-bottom:8px">
		<input class="form-control input-xs at-search" style="flex:2 1 180px" placeholder="Search employee name or ID">
		<select class="form-control input-xs at-department" style="flex:1 1 140px"></select>
		<select class="form-control input-xs at-branch" style="flex:1 1 120px"></select>
		<select class="form-control input-xs at-designation" style="flex:1 1 140px"></select>
		<select class="form-control input-xs at-shift" style="flex:1 1 120px"></select>
		<select class="form-control input-xs at-status" style="flex:1 1 120px"></select>
	</div>
	<div class="at-body"><div class="text-muted">Loading…</div></div>
</div>
"""

# Filters run in the browser over the one list fetched: it is one row per
# employee, and filtering then needs no round trip per keystroke.
ABSENT_SCRIPT = r"""
const $ = (sel) => root_element.querySelector(sel);
const esc = frappe.utils.escape_html;
const FILTERS = [
	["department", __("All Departments")],
	["branch", __("All Branches")],
	["designation", __("All Designations")],
	["default_shift", __("All Shifts"), "shift"],
];
let data = null;

function fill_select(el, values, all_label) {
	el.innerHTML = `<option value="">${esc(all_label)}</option>` +
		values.map((v) => `<option value="${esc(v)}">${esc(v)}</option>`).join("");
}

function render() {
	const q = $(".at-search").value.trim().toLowerCase();
	const status = $(".at-status").value;
	const rows = data.absent.filter((e) =>
		(!q || (e.employee_name || "").toLowerCase().includes(q) || e.name.toLowerCase().includes(q)) &&
		FILTERS.every(([field, , cls]) => {
			const v = $(`.at-${cls || field}`).value;
			return !v || (e[field] || "") === v;
		}) &&
		(!status || (status === "leave") === !!e.leave_type)
	);
	$(".at-count").textContent = rows.length;
	$(".at-total").textContent = `/ ${data.total} ${__("employees")}`;
	if (!rows.length) {
		$(".at-body").innerHTML = `<div class="text-muted">${
			data.absent.length ? __("No one matches these filters.") : __("Everyone has punched in today.")
		}</div>`;
		return;
	}
	$(".at-body").innerHTML = `<div style="max-height:360px;overflow:auto">
		<table class="table table-sm table-bordered" style="margin:0">
		<thead><tr><th>${__("Employee")}</th><th>${__("Department")}</th><th>${__("Branch")}</th>
			<th>${__("Designation")}</th><th>${__("Shift")}</th><th>${__("Status")}</th></tr></thead>
		<tbody>${rows.map((e) => `<tr>
			<td><a href="/app/employee/${encodeURIComponent(e.name)}">${esc(e.employee_name || e.name)}</a>
				<div class="text-muted small">${esc(e.name)}</div></td>
			<td>${esc(e.department || "")}</td>
			<td>${esc(e.branch || "")}</td>
			<td>${esc(e.designation || "")}</td>
			<td>${esc(e.default_shift || "")}</td>
			<td>${e.leave_type
				? `<span class="indicator-pill blue">${esc(__("On Leave"))}: ${esc(e.leave_type)}</span>`
				: `<span class="indicator-pill red">${esc(__("No Punch"))}</span>`}</td>
		</tr>`).join("")}</tbody></table></div>`;
}

frappe.call({
	method: "frontier_hr.hr_dashboard.get_absent_today",
	callback(r) {
		data = r.message;
		$(".at-date").textContent = "· " + frappe.datetime.str_to_user(data.date);
		for (const [field, all_label, cls] of FILTERS) {
			const values = [...new Set(data.absent.map((e) => e[field]).filter(Boolean))].sort();
			fill_select($(`.at-${cls || field}`), values, all_label);
		}
		$(".at-status").innerHTML = `<option value="">${esc(__("All Statuses"))}</option>
			<option value="punch">${esc(__("No Punch"))}</option>
			<option value="leave">${esc(__("On Leave"))}</option>`;
		root_element.querySelectorAll("select").forEach((el) => el.addEventListener("change", render));
		$(".at-search").addEventListener("input", render);
		render();
	},
	error() {
		$(".at-body").innerHTML = "";
	},
});
"""


# Line icons (24px grid, stroke) inlined as SVG: desk's icon sprite lives in
# the main document and cannot be referenced from inside a block's shadow DOM.
ICONS = {
	"attendance": '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><polyline points="16 11 18 13 22 9"/>',
	"leave": '<rect x="3" y="4" width="18" height="18" rx="2"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/>',
	"short_leave": '<circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/>',
	"timesheet": '<path d="M8 2v4"/><path d="M16 2v4"/><rect x="3" y="4" width="18" height="18" rx="2"/><path d="M3 10h18"/><circle cx="15" cy="16" r="3"/><path d="M15 15v1.2l.8.5"/>',
	"birthday": '<rect x="3" y="8" width="18" height="4" rx="1"/><path d="M12 8v13"/><path d="M19 12v7a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2v-7"/><path d="M7.5 8a2.5 2.5 0 0 1 0-5C10 3 12 8 12 8s2-5 4.5-5a2.5 2.5 0 0 1 0 5"/>',
}

# Shared look of this app's list blocks. Desk's CSS variables reach into the
# block's shadow DOM, so light and dark themes both follow the desk. Cards
# have a fixed height so the two cards of a row line up.
BLOCK_STYLE = """
.hb-card { display: flex; flex-direction: column; height: 540px; border: 1px solid var(--border-color);
	border-radius: 12px; background: var(--card-bg); box-shadow: var(--shadow-xs); overflow: hidden; }
.hb-head { display: flex; align-items: center; gap: 12px; padding: 16px 18px 12px; }
.hb-icon { flex-shrink: 0; width: 36px; height: 36px; border-radius: 10px; display: grid; place-items: center;
	color: var(--accent); background: color-mix(in srgb, var(--accent) 12%, transparent); }
.hb-icon svg, .hb-ic { fill: none; stroke: currentColor; stroke-width: 2; stroke-linecap: round; stroke-linejoin: round; }
.hb-icon svg { width: 18px; height: 18px; }
.hb-ic { width: 12px; height: 12px; vertical-align: -1px; margin-right: 4px; color: var(--text-muted); }
.hb-heading { flex: 1; min-width: 0; }
.hb-title { font-weight: 600; font-size: 14px; color: var(--heading-color); }
.hb-sub { font-size: 12px; color: var(--text-muted); margin-top: 1px; }
.hb-badge { flex-shrink: 0; font-size: 12px; font-weight: 600; padding: 3px 10px; border-radius: 999px; white-space: nowrap; }
.hb-badge.orange { background: var(--bg-orange); color: var(--text-on-orange); }
.hb-badge.blue { background: var(--bg-blue); color: var(--text-on-blue); }
.hb-badge.green { background: var(--bg-green); color: var(--text-on-green); }
.hb-tiles { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; padding: 0 18px 12px; }
.hb-tile { border-radius: 10px; padding: 8px 12px; border: 1px solid var(--border-color); }
.hb-tile .l { font-size: 12px; color: var(--text-muted); display: flex; align-items: center; gap: 6px; }
.hb-tile .l::before { content: ""; width: 8px; height: 8px; border-radius: 50%; background: var(--c); }
.hb-tile .n { font-size: 20px; font-weight: 700; color: var(--heading-color); line-height: 1.4; }
.hb-tile .s { font-size: 11px; color: var(--text-muted); }
.hb-body { flex: 1; min-height: 0; display: flex; flex-direction: column; border-top: 1px solid var(--border-color); }
.hb-note { font-size: 12px; color: var(--text-muted); padding: 10px 18px 0; display: flex; align-items: center; gap: 6px; }
.hb-note .dot { width: 6px; height: 6px; border-radius: 50%; background: var(--green-500, #2bb24c); }
.hb-list { flex: 1; overflow: auto; padding: 4px 10px; }
.hb-row { display: flex; align-items: center; gap: 12px; padding: 10px 8px; border-radius: 8px; }
.hb-row:hover { background: var(--subtle-fg); }
.hb-row + .hb-row { border-top: 1px solid var(--subtle-fg); }
.hb-row.today { background: color-mix(in srgb, var(--green-500, #2bb24c) 8%, transparent); }
.hb-main { flex: 1; min-width: 0; }
.hb-name { display: block; font-weight: 600; font-size: 13px; color: var(--text-color); text-decoration: none;
	white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.hb-name:hover { color: var(--text-color); text-decoration: underline; }
.hb-meta { font-size: 12px; color: var(--text-color); margin-top: 2px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.hb-detail { font-size: 12px; color: var(--text-muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.hb-empty { flex: 1; display: grid; place-content: center; justify-items: center; gap: 8px; color: var(--text-muted); font-size: 13px; }
.hb-empty .hb-icon { --accent: var(--green-500, #2bb24c); }
.hb-select { flex-shrink: 0; width: 112px; height: 30px; font-size: 12px; font-weight: 500; border-radius: 8px;
	padding: 0 26px 0 10px; cursor: pointer; appearance: none; border: 1px solid var(--border-color);
	background: var(--control-bg) url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='10' height='6'%3E%3Cpath d='M1 1l4 4 4-4' stroke='%23888' fill='none' stroke-width='1.5'/%3E%3C/svg%3E") no-repeat right 10px center; }
.hb-select:hover { border-color: var(--gray-500, #999); }
.hb-status { flex-shrink: 0; font-size: 11px; font-weight: 600; padding: 3px 10px; border-radius: 999px;
	background: var(--bg-green); color: var(--text-on-green); }
.hb-cal { flex-shrink: 0; width: 44px; text-align: center; border-radius: 8px; overflow: hidden;
	border: 1px solid var(--border-color); background: var(--card-bg); }
.hb-cal .m { font-size: 10px; font-weight: 600; letter-spacing: .6px; text-transform: uppercase;
	background: var(--subtle-fg); color: var(--text-muted); padding: 2px 0; }
.hb-row.today .hb-cal .m { background: var(--green-500, #2bb24c); color: #fff; }
.hb-cal .d { font-size: 16px; font-weight: 700; color: var(--heading-color); line-height: 1.7; }
.hb-when { flex-shrink: 0; text-align: right; font-size: 12px; }
.hb-when .in { font-weight: 600; color: var(--text-color); }
.hb-when .age { color: var(--text-muted); }
.hb-foot { border-top: 1px solid var(--border-color); padding: 10px 18px; text-align: right; }
.hb-foot a { font-size: 12px; font-weight: 500; color: var(--text-muted); text-decoration: none; }
.hb-foot a:hover { color: var(--text-color); }
"""

# Card frame shared by both kinds of block. ICON, ACCENT and VIEW_URL come
# from the head sync_blocks() prepends to each script.
CARD_HTML = """
<div class="hb-card">
	<div class="hb-head">
		<div class="hb-icon"></div>
		<div class="hb-heading"><div class="hb-title"></div><div class="hb-sub"></div></div>
		<span class="hb-badge"></span>
	</div>
	<div class="hb-tiles-wrap"></div>
	<div class="hb-body"><div class="hb-empty">Loading…</div></div>
	<div class="hb-foot"><a></a></div>
</div>
"""

CARD_SCRIPT = r"""
const $ = (sel) => root_element.querySelector(sel);
const esc = frappe.utils.escape_html;
const svg = (paths, cls = "") => `<svg class="${cls}" viewBox="0 0 24 24">${paths}</svg>`;
const CAL = '<rect x="3" y="4" width="18" height="18" rx="2"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/>';
const CHECK = '<polyline points="20 6 9 17 4 12"/>';
$(".hb-card").style.setProperty("--accent", ACCENT);
$(".hb-icon").innerHTML = svg(ICON);
$(".hb-foot a").href = VIEW_URL;
$(".hb-foot a").textContent = __("View all") + " →";
const empty = (text) => `<div class="hb-empty"><div class="hb-icon">${svg(CHECK)}</div>${esc(text)}</div>`;
"""

REVIEW_SCRIPT = r"""
$(".hb-title").textContent = __(TITLE);
$(".hb-badge").classList.add("orange");

function row(r, pending) {
	const who = r.employee_name || r.employee;
	return `<div class="hb-row">
		${frappe.avatar(null, "avatar-medium", who)}
		<div class="hb-main">
			<a class="hb-name" href="/app/${frappe.router.slug(DOCTYPE)}/${encodeURIComponent(r.name)}" title="${esc(r.name)}">${esc(who)}</a>
			<div class="hb-meta">${svg(CAL, "hb-ic")}${esc(r.when)}</div>
			${r.detail ? `<div class="hb-detail" title="${esc(r.detail)}">${esc(r.detail)}</div>` : ""}
		</div>
		${pending
			? `<select class="form-control hb-select" data-name="${esc(r.name)}">
				<option value="">${__("Review")}</option>
				<option value="Approve">${__("Approve")}</option>
				<option value="Reject">${__("Reject")}</option>
			</select>`
			: `<span class="hb-status">${__("Approved")}</span>`}
	</div>`;
}

function load() {
	frappe.call({
		method: "frontier_hr.hr_dashboard.get_pending",
		args: { doctype: DOCTYPE },
		callback({ message: { rows, approved, counts } }) {
			$(".hb-badge").textContent = `${rows.length} ${__("Pending")}`;
			$(".hb-sub").textContent = rows.length ? __("Awaiting your decision, oldest first") : __("Nothing awaiting your decision");
			// Card labels end in the section name ("Pending Short Leaves"); the
			// title already says it, so a tile shows the first word only.
			$(".hb-tiles-wrap").innerHTML = `<div class="hb-tiles">${counts.map(([label, color, n], i) => `
				<div class="hb-tile" style="--c:${color}">
					<div class="l">${esc(__(label.split(" ")[0]))}</div>
					<div class="n">${n}</div>
					<div class="s">${i ? __("This month") : __("Awaiting review")}</div>
				</div>`).join("")}</div>`;
			if (!rows.length && !approved.length) {
				$(".hb-body").innerHTML = empty(__("All caught up"));
				return;
			}
			$(".hb-body").innerHTML =
				(rows.length ? "" : `<div class="hb-note"><span class="dot"></span>${__("All caught up. Recently approved")}</div>`) +
				`<div class="hb-list">${(rows.length ? rows : approved).map((r) => row(r, rows.length)).join("")}</div>`;
		},
	});
}

// Approve or Reject from the row's dropdown, after a confirm: a dropdown is
// easy to change by mistake. Cancel puts it back.
function act(select) {
	const { name } = select.dataset;
	const action = select.value;
	if (!action) return;
	const run = () => {
		select.disabled = true;
		frappe.call({
			method: "frontier_hr.hr_dashboard.review",
			args: { doctype: DOCTYPE, name, action },
			freeze: true,
			callback() {
				frappe.show_alert({ message: `${name}: ${__(action === "Approve" ? "Approved" : "Rejected")}`, indicator: action === "Approve" ? "green" : "red" });
				load();
			},
			error: load,
		});
	};
	frappe.confirm(__("{0} {1}?", [__(action), name]), run, () => (select.value = ""));
}

root_element.addEventListener("change", (e) => {
	if (e.target.matches("select[data-name]")) act(e.target);
});
load();
"""

BIRTHDAY_SCRIPT = r"""
$(".hb-title").textContent = __("Upcoming Birthdays");
$(".hb-sub").textContent = __("Active employees, next {0} days", [DAYS]);
$(".hb-badge").classList.add("blue");

frappe.call({
	method: "frontier_hr.hr_dashboard.get_birthdays",
	args: { days: DAYS },
	callback({ message: rows }) {
		const today = rows.filter((r) => !r.in_days).length;
		if (today) $(".hb-badge").classList.replace("blue", "green");
		$(".hb-badge").textContent = today ? `${today} ${__("Today")}` : `${rows.length} ${__("Upcoming")}`;
		if (!rows.length) {
			$(".hb-body").innerHTML = empty(__("No birthdays in the next {0} days", [DAYS]));
			return;
		}
		$(".hb-body").innerHTML = `<div class="hb-list">${rows.map((r) => {
			const d = moment(r.on);
			const who = r.employee_name || r.name;
			const when = !r.in_days ? __("Today") : r.in_days === 1 ? __("Tomorrow") : __("In {0} days", [r.in_days]);
			return `<div class="hb-row ${r.in_days ? "" : "today"}">
				<div class="hb-cal"><div class="m">${d.format("MMM")}</div><div class="d">${d.format("D")}</div></div>
				${frappe.avatar(null, "avatar-medium", who, r.image)}
				<div class="hb-main">
					<a class="hb-name" href="/app/employee/${encodeURIComponent(r.name)}">${esc(who)}</a>
					<div class="hb-detail">${esc([r.department, r.branch].filter(Boolean).join(" · ") || r.name)}</div>
				</div>
				<div class="hb-when"><div class="in">${when}</div><div class="age">${__("Turns {0}", [r.turns])}</div></div>
			</div>`;
		}).join("")}</div>`;
	},
	error() {
		$(".hb-body").innerHTML = "";
	},
});
"""


# Same card frame as the list blocks above it.
ABSENT_STYLE = """
.absent-today { border: 1px solid var(--border-color); border-radius: 12px; background: var(--card-bg);
	box-shadow: var(--shadow-xs); padding: 16px 18px; }
.absent-today table th { font-size: 12px; font-weight: 600; color: var(--text-muted); background: var(--subtle-fg); }
.absent-today table td { font-size: 13px; vertical-align: middle; }
"""

TIMESHEET_BLOCK = "Timesheet Hours"

TIMESHEET_HTML = """
<div class="hb-card ts-card">
	<div class="hb-head">
		<div class="hb-icon"></div>
		<div class="hb-heading"><div class="hb-title"></div><div class="hb-sub"></div></div>
		<span class="hb-badge blue"></span>
	</div>
	<div class="ts-filters">
		<select class="form-control ts-period"></select>
		<input type="date" class="form-control ts-from">
		<input type="date" class="form-control ts-to">
		<select class="form-control ts-department"></select>
		<select class="form-control ts-project"></select>
		<select class="form-control ts-activity"></select>
		<select class="form-control ts-status"></select>
		<input class="form-control ts-search" placeholder="Search employee">
	</div>
	<div class="ts-kpis"></div>
	<div class="hb-body"><div class="hb-empty">Loading…</div></div>
	<div class="hb-foot"><a></a></div>
</div>
"""

TIMESHEET_STYLE = """
.ts-card { height: 600px; }
.ts-filters { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; padding: 0 18px 12px; }
.ts-filters .form-control { height: 30px; font-size: 12px; border-radius: 8px; }
.ts-kpis { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; padding: 0 18px 12px; }
.ts-kpis .hb-tile .n { font-size: 18px; }
.ts-table { width: 100%; border-collapse: collapse; font-size: 13px; }
.ts-table th { position: sticky; top: 0; z-index: 1; background: var(--subtle-fg); color: var(--text-muted);
	font-size: 12px; font-weight: 600; text-align: left; padding: 8px 12px; white-space: nowrap; }
.ts-table th.num, .ts-table td.num { text-align: right; }
.ts-table td { padding: 8px 12px; border-top: 1px solid var(--subtle-fg); vertical-align: middle; }
.ts-table tbody tr:hover { background: var(--subtle-fg); }
.ts-table tfoot td { font-weight: 700; border-top: 1px solid var(--border-color); background: var(--card-bg);
	position: sticky; bottom: 0; }
.ts-who { display: flex; align-items: center; gap: 10px; min-width: 0; }
.ts-bar { display: flex; align-items: center; gap: 8px; justify-content: flex-end; }
.ts-bar .track { width: 120px; height: 6px; border-radius: 3px; background: var(--subtle-fg); overflow: hidden; }
.ts-bar .fill { height: 100%; border-radius: 3px; background: var(--accent); }
.ts-scroll { flex: 1; overflow: auto; }
"""

TIMESHEET_SCRIPT = r"""
$(".hb-title").textContent = __("Timesheet Hours");
const F = (cls) => $(`.ts-${cls}`);
const fmt = (n) => (Math.round((n || 0) * 100) / 100).toLocaleString();
const ymd = (m) => m.format("YYYY-MM-DD");
const PERIODS = {
	today: [__("Today"), () => [moment(), moment()]],
	week: [__("This Week"), () => [moment().startOf("isoWeek"), moment().endOf("isoWeek")]],
	last_week: [__("Last Week"), () => [moment().subtract(1, "week").startOf("isoWeek"), moment().subtract(1, "week").endOf("isoWeek")]],
	month: [__("This Month"), () => [moment().startOf("month"), moment().endOf("month")]],
	last_month: [__("Last Month"), () => [moment().subtract(1, "month").startOf("month"), moment().subtract(1, "month").endOf("month")]],
	quarter: [__("This Quarter"), () => [moment().startOf("quarter"), moment().endOf("quarter")]],
	year: [__("This Year"), () => [moment().startOf("year"), moment().endOf("year")]],
	custom: [__("Custom Range"), null],
};
F("period").innerHTML = Object.entries(PERIODS).map(([k, [l]]) => `<option value="${k}">${esc(l)}</option>`).join("");
F("status").innerHTML = [["", __("All Statuses")], ["Submitted", __("Submitted")], ["Draft", __("Draft")]]
	.map(([v, l]) => `<option value="${v}">${esc(l)}</option>`).join("");

function set_period(key) {
	F("period").value = key;
	if (PERIODS[key][1]) {
		const [a, b] = PERIODS[key][1]();
		F("from").value = ymd(a);
		F("to").value = ymd(b);
	}
}

// Keep a dropdown's choice when its options are refilled for a new period.
function fill(el, values, all_label) {
	const keep = el.value;
	el.innerHTML = `<option value="">${esc(all_label)}</option>` +
		values.map((v) => `<option value="${esc(v)}">${esc(v)}</option>`).join("");
	el.value = values.includes(keep) ? keep : "";
}

let data = null;

function render() {
	const q = F("search").value.trim().toLowerCase();
	const rows = data.rows.filter((r) => !q || (r.employee_name || "").toLowerCase().includes(q) || r.employee.toLowerCase().includes(q));
	const total = rows.reduce((t, r) => t + r.hours, 0);
	const billable = rows.reduce((t, r) => t + r.billable, 0);
	const max = Math.max(...rows.map((r) => r.hours), 0);
	$(".hb-badge").textContent = `${fmt(total)} ${__("hrs")}`;
	$(".hb-sub").textContent = `${frappe.datetime.str_to_user(F("from").value)} – ${frappe.datetime.str_to_user(F("to").value)}`;
	$(".ts-kpis").innerHTML = [
		[__("Total Hours"), fmt(total), "#2563eb"],
		[__("Employees"), rows.length, "#7c3aed"],
		[__("Avg / Employee"), fmt(rows.length ? total / rows.length : 0), "#0d9488"],
		[__("Billable"), total ? `${Math.round((billable / total) * 100)}%` : "–", "#d97706"],
	].map(([l, n, c]) => `<div class="hb-tile" style="--c:${c}"><div class="l">${l}</div><div class="n">${n}</div></div>`).join("");
	if (!rows.length) {
		$(".hb-body").innerHTML = empty(data.rows.length ? __("No employee matches the search") : __("No timesheet hours in this period"));
		return;
	}
	$(".hb-body").innerHTML = `<div class="ts-scroll"><table class="ts-table">
		<thead><tr><th>${__("Employee")}</th><th>${__("Department")}</th><th class="num">${__("Days")}</th>
			<th class="num">${__("Timesheets")}</th><th class="num">${__("Billable Hrs")}</th><th class="num">${__("Total Hrs")}</th></tr></thead>
		<tbody>${rows.map((r) => {
			const who = r.employee_name || r.employee;
			const list = `/app/timesheet?employee=${encodeURIComponent(r.employee)}`;
			return `<tr>
				<td><div class="ts-who">${frappe.avatar(null, "avatar-small", who)}
					<div style="min-width:0"><a class="hb-name" href="${list}">${esc(who)}</a><div class="hb-detail">${esc(r.employee)}</div></div></div></td>
				<td class="hb-detail">${esc(r.department || "")}</td>
				<td class="num">${r.days}</td>
				<td class="num">${r.timesheets}</td>
				<td class="num">${fmt(r.billable)}</td>
				<td class="num"><div class="ts-bar"><div class="track"><div class="fill" style="width:${max ? (r.hours / max) * 100 : 0}%"></div></div><b>${fmt(r.hours)}</b></div></td>
			</tr>`;
		}).join("")}</tbody>
		<tfoot><tr><td colspan="2">${__("Total")} (${rows.length})</td>
			<td class="num"></td><td class="num">${rows.reduce((t, r) => t + r.timesheets, 0)}</td>
			<td class="num">${fmt(billable)}</td><td class="num">${fmt(total)}</td></tr></tfoot>
	</table></div>`;
}

function load() {
	if (!F("from").value || !F("to").value) return;
	frappe.call({
		method: "frontier_hr.hr_dashboard.get_timesheet_hours",
		args: {
			from_date: F("from").value,
			to_date: F("to").value,
			status: F("status").value,
			department: F("department").value,
			project: F("project").value,
			activity_type: F("activity").value,
		},
		callback({ message }) {
			data = message;
			fill(F("department"), data.departments, __("All Departments"));
			fill(F("project"), data.projects, __("All Projects"));
			fill(F("activity"), data.activity_types, __("All Activity Types"));
			render();
		},
	});
}

F("period").addEventListener("change", () => { set_period(F("period").value); load(); });
for (const cls of ["from", "to"]) F(cls).addEventListener("change", () => { F("period").value = "custom"; load(); });
for (const cls of ["department", "project", "activity", "status"]) F(cls).addEventListener("change", load);
F("search").addEventListener("input", () => data && render());
set_period("month");
load();
"""



def _head(**consts):
	return "".join(f"const {k} = {json.dumps(v)};\n" for k, v in consts.items())


def _blocks():
	"""{block name: (html, script, style)} for every Custom HTML Block this app owns."""
	blocks = {
		ABSENT_BLOCK: (ABSENT_HTML, ABSENT_SCRIPT, ABSENT_STYLE),
		BIRTHDAY_BLOCK: (
			CARD_HTML,
			_head(ICON=ICONS["birthday"], ACCENT="#7c3aed", VIEW_URL="/app/employee?status=Active", DAYS=BIRTHDAY_DAYS)
			+ CARD_SCRIPT
			+ BIRTHDAY_SCRIPT,
			BLOCK_STYLE,
		),
	}
	blocks[TIMESHEET_BLOCK] = (
		TIMESHEET_HTML,
		_head(ICON=ICONS["timesheet"], ACCENT="#2563eb", VIEW_URL="/app/timesheet") + CARD_SCRIPT + TIMESHEET_SCRIPT,
		BLOCK_STYLE + TIMESHEET_STYLE,
	)
	look = {
		AR: ("attendance", "#2563eb", "?workflow_state=Pending"),
		LA: ("leave", "#0d9488", "?status=Open"),
		SL: ("short_leave", "#d97706", "?workflow_state=Pending"),
	}
	for doctype, (title, _f) in REVIEW.items():
		icon, accent, query = look[doctype]
		head = _head(
			DOCTYPE=doctype,
			TITLE=HEADERS[doctype],
			ICON=ICONS[icon],
			ACCENT=accent,
			VIEW_URL=f"/app/{frappe.scrub(doctype).replace('_', '-')}{query}",
		)
		blocks[title] = (CARD_HTML, head + CARD_SCRIPT + REVIEW_SCRIPT, BLOCK_STYLE)
	return blocks


def sync_blocks():
	"""Create this app's dashboard blocks, or bring their code up to date.

	after_migrate as well as build(): the blocks are this app's code, not HR's
	layout, so they should follow the app on every update.
	"""
	for name, (html, script, style) in _blocks().items():
		if frappe.db.exists("Custom HTML Block", name):
			doc = frappe.get_doc("Custom HTML Block", name)
			if (doc.html, doc.script, doc.style or "") != (html, script, style):
				doc.html, doc.script, doc.style = html, script, style
				doc.save(ignore_permissions=True)
			continue
		frappe.get_doc(
			{
				"doctype": "Custom HTML Block",
				"name": name,
				"html": html,
				"script": script,
				"style": style,
				"private": 0,
				"roles": [{"role": r} for r in sorted(HR_ROLES)],
			}
		).insert(ignore_permissions=True)


def build():
	if not frappe.db.exists("Workspace", WORKSPACE):
		return

	from frappe.desk.doctype.custom_workspace.custom_workspace import (
		get_customization,
		upsert_content_customization,
	)

	for name in LEGACY_BLOCKS:
		frappe.delete_doc_if_exists("Custom HTML Block", name)
	sync_blocks()

	# Build on what HR may already have customized, else on hrms's layout,
	# dropping any earlier copy of these blocks so the order below holds.
	frappe.cache.delete_value("customized_workspace_names")
	existing = get_customization(WORKSPACE)
	content = json.loads((existing and existing.content) or frappe.db.get_value("Workspace", WORKSPACE, "content"))
	ours = {name for cards in CARDS.values() for name, *_ in cards}
	ours |= {label for cards in CARDS.values() for _n, label, *_ in cards}
	ours |= set(_blocks()) | LEGACY_BLOCKS
	content = [
		b
		for b in content
		if not (
			ours.intersection(v for v in (b.get("data") or {}).values() if isinstance(v, str))
			or (b.get("type") == "header" and any(h in b["data"].get("text", "") for h in [*HEADERS.values(), BIRTHDAY_BLOCK]))
		)
	]

	def block(block_type, data):
		return {"id": frappe.generate_hash(length=10), "type": block_type, "data": data}

	def custom(name, col):
		return block("custom_block", {"custom_block_name": name, "col": col})

	# Every section is one self-titled card with its counts inside: the grid
	# has no nested columns, so headers and count cards placed around a list
	# would sit outside its box. The grid fills left to right, row by row.
	for doctype in (AR, LA):
		content.append(custom(REVIEW[doctype][0], 6))
	# Birthdays on the left, Short Leave on the right.
	content.append(custom(BIRTHDAY_BLOCK, 6))
	content.append(custom(REVIEW[SL][0], 6))
	content.append(custom(ABSENT_BLOCK, 12))
	content.append(custom(TIMESHEET_BLOCK, 12))

	upsert_content_customization(
		WORKSPACE,
		content,
		{
			"custom_block": [{"label": name, "custom_block_name": name} for name in _blocks()],
		},
	)
