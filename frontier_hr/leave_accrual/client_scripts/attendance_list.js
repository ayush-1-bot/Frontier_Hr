// Sync Counter for hand-picked days.
//
// The policy's own Sync Counter only offers days nothing has judged yet. After
// a rule changes -- a credit row added, Paid Leave Only switched -- the days
// that need looking at are the ones already marked counted, and nothing else on
// the desk can reach them. Tick the rows, Actions > Sync Leave Accrual Counter.
//
// Additive: hrms owns this list view, so its own onload is kept and called.
frappe.listview_settings["Attendance"] = frappe.listview_settings["Attendance"] || {};

frappe.listview_settings["Attendance"].onload = (function (original) {
	return function (listview) {
		if (original) {
			original.call(this, listview);
		}
		if (!frappe.user.has_role("HR Manager")) {
			return;
		}
		listview.page.add_actions_menu_item(
			__("Sync Leave Accrual Counter"),
			() => frontier_hr.resync_accrual(listview),
			false
		);
	};
})(frappe.listview_settings["Attendance"].onload);

window.frontier_hr = window.frontier_hr || {};

frontier_hr.resync_accrual = function (listview) {
	const names = listview.get_checked_items(true);
	if (!names.length) {
		frappe.msgprint(__("Select the attendance days to sync."));
		return;
	}
	frappe.confirm(
		__("Judge {0} attendance day(s) again against the current policy?", [names.length]),
		() => {
			frappe.call({
				method: "frontier_hr.leave_accrual.sync.resync_days",
				args: { names: names },
				freeze: true,
				freeze_message: __("Syncing the leave accrual counter..."),
				callback: (r) => {
					const result = r.message || {};
					if (result.queued) {
						frappe.msgprint(
							__("{0} days queued. You will be told when it finishes.", [
								result.queued,
							])
						);
						return;
					}
					const lines = [
						__("Counted: {0}", [result.counted || 0]),
						__("Counter moved by: {0}", [result.moved || 0]),
					];
					if (result.skipped) {
						lines.push(
							__("Skipped (not submitted, or no policy): {0}", [result.skipped])
						);
					}
					if (result.failed) {
						lines.push(__("Failed: {0}", [result.failed]));
					}
					frappe.msgprint({
						title: __("Sync Counter"),
						message: lines.join("<br>"),
						indicator: result.failed ? "orange" : "green",
					});
					listview.refresh();
				},
			});
		}
	);
};
