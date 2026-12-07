// Sync Counter: scan first, show what would change, then apply on confirm.
// Granting leave is hard to unpick by hand, so the preview is not optional.

frappe.ui.form.on("Attendance Leave Accrual Policy", {
	refresh(frm) {
		if (frm.doc.__islocal) return;
		if (!frappe.user.has_role("HR Manager")) return;

		frm.add_custom_button(__("Sync Counter"), () => scan(frm));
	},
});

function scan(frm) {
	if (!frm.doc.sync_from_date) {
		frm.scroll_to_field("sync_from_date");
		frappe.throw(__("Set {0} first.", [__("Sync Counter From").bold()]));
	}
	if (!frm.doc.enabled) {
		frm.scroll_to_field("enabled");
		frappe.throw(__("This policy is disabled. Enable it before syncing."));
	}

	frm.call({
		doc: frm.doc,
		method: "preview_sync",
		freeze: true,
		freeze_message: __("Scanning attendance..."),
		callback: (r) => {
			if (r.message) show_preview(frm, r.message);
		},
	});
}

function show_preview(frm, data) {
	const rows = data.employees || [];

	if (!data.in_scope) {
		frappe.msgprint({
			title: __("Nothing to Sync"),
			indicator: "blue",
			message: data.unjudged
				? __(
						"{0} uncounted day(s) from {1} onward, but none of them fall under this policy's scope.",
						[data.unjudged, frappe.datetime.str_to_user(data.since)]
				  )
				: __("Every day from {0} onward has already been counted.", [
						frappe.datetime.str_to_user(data.since),
				  ]),
		});
		return;
	}

	const body = rows
		.map(
			(d) => `
			<tr>
				<td>${frappe.utils.escape_html(d.employee_name || "")}</td>
				<td class="text-right">${d.days}</td>
				<td class="text-right">${d.credit}</td>
			</tr>`
		)
		.join("");

	const notes = [];
	if (data.out_of_scope) {
		notes.push(
			__("{0} uncounted day(s) belong to another policy and are left alone.", [
				data.out_of_scope,
			])
		);
	}
	if (data.non_working_days) {
		notes.push(
			__(
				"Holidays and weekly offs are also credited, per this policy's Count Holidays / Count Weekly Offs settings. Those use the per-employee watermark, so only days after it are credited."
			)
		);
	}
	if (data.background) {
		notes.push(__("Too many days for one request — this will run as a background job."));
	}

	const dialog = new frappe.ui.Dialog({
		title: __("Sync Counter — from {0}", [frappe.datetime.str_to_user(data.since)]),
		size: "large",
		fields: [{ fieldtype: "HTML", fieldname: "preview" }],
		primary_action_label: data.background ? __("Run in Background") : __("Apply"),
		primary_action: () => {
			dialog.hide();
			apply(frm);
		},
	});

	dialog.fields_dict.preview.$wrapper.html(`
		<div class="margin-bottom">
			${__("{0} day(s) across {1} employee(s) will be counted.", [data.in_scope, rows.length])}
		</div>
		<table class="table table-bordered">
			<thead>
				<tr>
					<th>${__("Employee")}</th>
					<th class="text-right">${__("Days")}</th>
					<th class="text-right">${__("Credit")}</th>
				</tr>
			</thead>
			<tbody>${body}</tbody>
		</table>
		${notes.map((n) => `<div class="text-muted small">${n}</div>`).join("")}
	`);
	dialog.show();
}

function apply(frm) {
	frm.call({
		doc: frm.doc,
		method: "sync_counter",
		freeze: true,
		freeze_message: __("Syncing the counter..."),
		callback: (r) => {
			const res = r.message || {};
			frm.reload_doc();

			if (res.already_running) {
				frappe.msgprint({
					title: __("Already Running"),
					indicator: "orange",
					message: __(
						"A sync for this policy is already in progress. Wait for it to finish."
					),
				});
				return;
			}
			if (res.queued) {
				frappe.msgprint({
					title: __("Running in Background"),
					indicator: "blue",
					message: __(
						"{0} day(s) queued. Last Sync Summary on this policy will fill in when it finishes.",
						[res.in_scope]
					),
				});
				return;
			}
			frappe.msgprint({
				title: __("Sync Complete"),
				indicator: res.failed ? "orange" : "green",
				message: frappe.utils.escape_html(res.summary || "").replace(/\n/g, "<br>"),
			});
		},
	});
}

// The background job reports back here. Bound once at load so the message still
// arrives if the form has been left.
if (!frappe.frontier_hr_accrual_sync_bound) {
	frappe.frontier_hr_accrual_sync_bound = true;

	frappe.realtime.on("accrual_sync_done", (data) => {
		frappe.msgprint({
			title: __("Sync Counter Finished"),
			indicator: "green",
			message:
				`<a href="${data.link}">${frappe.utils.escape_html(data.policy)}</a><br>` +
				frappe.utils.escape_html(data.summary || "").replace(/\n/g, "<br>"),
		});
	});

	frappe.realtime.on("accrual_sync_failed", (data) => {
		frappe.msgprint({
			title: __("Sync Counter Failed"),
			indicator: "red",
			message: __("Could not sync {0}. Check the Error Log.", [
				frappe.utils.escape_html(data.policy),
			]),
		});
	});
}
