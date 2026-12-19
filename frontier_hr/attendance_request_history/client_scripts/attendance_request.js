// Attendance Request — show HR the employee's last 5 requests at the top of
// the form. Additive to hrms core's attendance_request.js.
//
// Rendered as a dashboard section with its own css class: hrms calls
// frm.dashboard.reset() when it shows attendance warnings, and reset() only
// removes sections with the default "custom" class.
const HR_ROLES = ["HR Manager", "HR User", "System Manager"];
const STATUS_COLOR = { Pending: "orange", Approved: "green", Rejected: "red", Cancelled: "gray" };
const SECTION_CLASS = "frontier-previous-requests";

frappe.ui.form.on("Attendance Request", {
	refresh: (frm) => show_previous_requests(frm),
	employee: (frm) => show_previous_requests(frm),
});

function show_previous_requests(frm) {
	frm.dashboard.parent.find(`.${SECTION_CLASS}`).remove();
	if (!frm.doc.employee || !HR_ROLES.some((r) => frappe.user.has_role(r))) return;

	const employee = frm.doc.employee;
	frappe.call({
		method: "frontier_hr.attendance_request_history.api.get_previous_requests",
		args: { employee, exclude: frm.is_new() ? null : frm.doc.name },
		callback(r) {
			// The employee may have changed while this was in flight.
			if (frm.doc.employee !== employee) return;
			frm.dashboard.parent.find(`.${SECTION_CLASS}`).remove();
			frm.dashboard.add_section(render(r.message || []), __("Previous Requests"), SECTION_CLASS);
			frm.dashboard.show();
		},
	});
}

function render(rows) {
	if (!rows.length) {
		return `<p class="text-muted">${__("No previous attendance requests.")}</p>`;
	}
	const esc = frappe.utils.escape_html;
	const fmt = frappe.datetime.str_to_user;
	const body = rows
		.map((d) => {
			const att_date =
				d.from_date === d.to_date ? fmt(d.from_date) : `${fmt(d.from_date)} – ${fmt(d.to_date)}`;
			const reason = d.explanation
				? `${esc(__(d.reason || ""))}<div class="text-muted small">${esc(d.explanation)}</div>`
				: esc(__(d.reason || ""));
			return `<tr>
				<td><a href="/app/attendance-request/${encodeURIComponent(d.name)}">${fmt(d.request_date)}</a></td>
				<td>${att_date}</td>
				<td class="text-right">${d.days}</td>
				<td><span class="indicator-pill ${STATUS_COLOR[d.status] || "gray"}">${esc(__(d.status))}</span></td>
				<td>${reason}</td>
			</tr>`;
		})
		.join("");
	return `
		<table class="table table-bordered table-sm" style="margin-bottom:0">
			<thead><tr>
				<th>${__("Request Date")}</th>
				<th>${__("Attendance Date")}</th>
				<th class="text-right">${__("Days")}</th>
				<th>${__("Status")}</th>
				<th>${__("Reason")}</th>
			</tr></thead>
			<tbody>${body}</tbody>
		</table>`;
}
