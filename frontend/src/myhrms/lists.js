// What MyHRMS changes about a list's sort order.
//
// ListView.vue sorts by `modified`, which is when the row was written, not when
// the event happened. For a punch history those are different dates: a
// biometric sync or a back-dated correction is written today and jumps to the
// top, and an import that ran a week ago sinks below the first page of 50 and
// reads as missing. Sort those lists by the event instead.
//
// Read by ListView.vue, which keeps its own `order_by` line untouched; this one
// is applied over it. See ../../VENDORING.md.
export const listOrderBy = {
	"Employee Checkin": "time desc",
}
