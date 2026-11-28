// What MyHRMS adds to the app shell: one quick link, two routes.
//
// This file exists so that Home.vue and router/index.js spread an array they do
// not own instead of growing an entry per feature. Nothing here is imported at
// boot except the two arrays themselves; the route components stay lazy.
// See ../../VENDORING.md.
import { markRaw } from "vue"

import LeaveIcon from "@/components/icons/LeaveIcon.vue"

// Home.vue: `...extraQuickLinks(__)`. The translate function is injected into
// the component, so it is passed in rather than imported.
export const extraQuickLinks = (__) => [
	{
		icon: markRaw(LeaveIcon),
		title: __("Request Short Leave"),
		route: "ShortLeaveRequestFormView",
	},
]

// router/index.js: `...extraRoutes`
export const extraRoutes = [
	{
		name: "ShortLeaveRequestFormView",
		path: "/short-leave-requests/new",
		component: () => import("@/views/leave/ShortLeaveRequestForm.vue"),
	},
	{
		name: "ShortLeaveRequestDetailView",
		path: "/short-leave-requests/:id",
		props: true,
		component: () => import("@/views/leave/ShortLeaveRequestForm.vue"),
	},
]
