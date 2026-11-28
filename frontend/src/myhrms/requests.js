// What MyHRMS adds to the request feed: a resource, a list item, a field list.
//
// Imported by RequestPanel.vue and RequestList.vue, which spread these instead
// of naming each doctype. Both render only once a session and an employee
// exist, which is what `@/data/shortLeave` needs. See ../../VENDORING.md.
import { markRaw } from "vue"

import ShortLeaveRequestItem from "@/components/ShortLeaveRequestItem.vue"
import { myShortLeaveRequests } from "@/data/shortLeave"

// Own requests only: the API answers for the caller alone unless they are HR,
// so there is no team feed to add.
const MY_SOURCES = [[myShortLeaveRequests, ShortLeaveRequestItem]]

// RequestPanel.vue, mixed into `myRequests`. Each row arrives with its own list
// item already attached, the way `updateRequestDetails` attaches one, so that
// shared function stays exactly as upstream wrote it.
export function extraMyRequestItems() {
	return MY_SOURCES.flatMap(([resource, component]) =>
		(resource?.data || []).map((row) => ({ ...row, component: markRaw(component) }))
	)
}

// RequestList.vue: `...extraRequestFields` in `fieldsMap`
export const extraRequestFields = {
	"Short Leave Request": [
		{ fieldname: "name", label: "ID", fieldtype: "Data" },
		{ fieldname: "date", label: "Date", fieldtype: "Date" },
		{ fieldname: "from_time", label: "From Time", fieldtype: "Data" },
		{ fieldname: "to_time", label: "To Time", fieldtype: "Data" },
		{ fieldname: "hours", label: "Hours", fieldtype: "Data" },
		{ fieldname: "units_consumed", label: "Short Leaves Used", fieldtype: "Data" },
		{ fieldname: "reason", label: "Reason", fieldtype: "Small Text" },
	],
}
