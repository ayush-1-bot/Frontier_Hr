<template>
	<ion-page>
		<ion-header class="ion-no-border">
			<div class="w-full sm:w-96">
				<div class="flex flex-row bg-white shadow-sm py-4 px-3 items-center border-b">
					<Button variant="ghost" class="!px-1 me-1 hover:bg-white" @click="router.back()">
						<FeatherIcon name="chevron-left" class="h-5 w-5" />
					</Button>
					<h2 class="text-xl font-semibold text-gray-900">{{ __("Check-in History") }}</h2>
				</div>
			</div>
		</ion-header>

		<ion-content>
			<ion-refresher slot="fixed" @ionRefresh="refresh($event)">
				<ion-refresher-content></ion-refresher-content>
			</ion-refresher>

			<div class="flex flex-col items-center mb-7 p-4 w-full sm:w-96">
				<div class="w-full bg-white rounded p-3 mb-4 flex flex-col gap-2">
					<div class="flex flex-row items-center gap-2">
						<label class="text-xs font-medium text-gray-500 w-10 shrink-0">{{ __("From") }}</label>
						<input
							type="date"
							class="grow text-sm rounded border-gray-300 text-gray-800 focus:border-gray-500 focus:ring-0"
							:max="toDate || today"
							v-model="fromDate"
						/>
					</div>
					<div class="flex flex-row items-center gap-2">
						<label class="text-xs font-medium text-gray-500 w-10 shrink-0">{{ __("To") }}</label>
						<input
							type="date"
							class="grow text-sm rounded border-gray-300 text-gray-800 focus:border-gray-500 focus:ring-0"
							:min="fromDate || undefined"
							:max="today"
							v-model="toDate"
						/>
					</div>
					<div class="flex flex-row justify-end gap-1">
						<Button v-if="!isThisMonth" variant="ghost" class="!px-2" @click="setThisMonth">
							<span class="text-xs text-gray-600">{{ __("This Month") }}</span>
						</Button>
						<Button v-if="fromDate || toDate" variant="ghost" class="!px-2" @click="clearDates">
							<span class="text-xs text-gray-600">{{ __("Show All") }}</span>
						</Button>
					</div>
				</div>

				<div class="w-full" v-if="days.length">
					<div v-for="day in days" :key="day.date" class="mb-4">
						<div class="flex flex-row items-baseline justify-between mb-1.5 px-1">
							<div class="text-sm font-semibold text-gray-800">{{ day.heading }}</div>
							<div class="text-xs font-normal text-gray-500">
								{{ __("{0} punches", [day.logs.length]) }}
							</div>
						</div>

						<div class="flex flex-col bg-white rounded">
							<div
								class="flex flex-row items-center gap-3 p-3.5 border-b last:border-b-0"
								v-for="log in day.logs"
								:key="log.name"
							>
								<FeatherIcon
									:name="log.log_type === 'OUT' ? 'arrow-left-circle' : 'arrow-right-circle'"
									class="h-5 w-5 shrink-0"
									:class="log.log_type === 'OUT' ? 'text-amber-600' : 'text-green-600'"
								/>
								<div class="flex flex-col items-start gap-1 grow">
									<div class="text-base font-normal text-gray-800">
										{{ dayjs(log.time).format("hh:mm a") }}
									</div>
									<div class="text-xs font-normal text-gray-500">
										{{ log.log_type === "OUT" ? __("Check Out") : __("Check In") }}
										<span v-if="log.shift"> &middot; {{ log.shift }}</span>
									</div>
								</div>
							</div>
						</div>
					</div>

					<Button
						v-if="checkins.hasNextPage"
						class="w-full py-5 mt-1"
						:loading="checkins.list.loading"
						@click="checkins.next()"
					>
						{{ __("Load More") }}
					</Button>
				</div>

				<div v-else-if="checkins.list.loading" class="mt-10">
					<LoadingIndicator class="w-6 h-6 text-gray-800" />
				</div>

				<div v-else class="text-base text-gray-500 mt-10">
					{{ fromDate || toDate ? __("No check-ins in this range") : __("No check-ins yet") }}
				</div>
			</div>
		</ion-content>
	</ion-page>
</template>

<script setup>
// MyHRMS: the punch history, grouped by the day it happened.
//
// Upstream's EmployeeCheckinList is one flat run of rows, reachable only
// through the "View List" link inside CheckInPanel -- which the panel hides
// when Employee Checkin from the mobile app is switched off, leaving an
// employee who punches on a biometric device no way in at all. This screen is
// ours, routed from a quick link, and reads every check-in whatever wrote it:
// the app, a device, the Desk or an import. See ../../../VENDORING.md.
import { computed, inject, ref, watch } from "vue"
import { useRouter } from "vue-router"
import { IonPage, IonHeader, IonContent, IonRefresher, IonRefresherContent } from "@ionic/vue"
import { Button, FeatherIcon, LoadingIndicator, createListResource } from "frappe-ui"

const PAGE_SIZE = 100

const router = useRouter()
const employee = inject("$employee")
const dayjs = inject("$dayjs")
const __ = inject("$translate")

// The month being worked is what an employee opens this screen to check, so it
// is what the screen starts on. "Show All" drops the range; "This Month" puts
// it back. Today is the ceiling on both inputs -- a punch cannot be in the
// future, and a range that ends there would only ever return the same rows.
const today = dayjs().format("YYYY-MM-DD")
const monthStart = dayjs().startOf("month").format("YYYY-MM-DD")

const fromDate = ref(monthStart)
const toDate = ref(today)

const isThisMonth = computed(() => fromDate.value === monthStart && toDate.value === today)

// `time` is a Datetime, so a plain `<=` on the end date would stop at midnight
// and drop that day's punches. Frappe's `between` widens a bare date to the
// whole day at both ends, which is what a person picking "to 10 Dec" means.
const dateFilter = computed(() => {
	if (fromDate.value && toDate.value) return ["between", [fromDate.value, toDate.value]]
	if (fromDate.value) return [">=", fromDate.value]
	if (toDate.value) return ["<=", `${toDate.value} 23:59:59`]
	return null
})

const listFilters = computed(() =>
	dateFilter.value
		? { employee: employee.data.name, time: dateFilter.value }
		: { employee: employee.data.name }
)

const checkins = createListResource({
	doctype: "Employee Checkin",
	fields: ["name", "log_type", "time", "shift"],
	// The screen opens on this month, so the first fetch carries that range too.
	filters: listFilters.value,
	// By the punch, not by `modified`: a device sync or a back-dated fix is
	// written today and would otherwise sit above a punch from this morning.
	orderBy: "time desc",
	pageLength: PAGE_SIZE,
	auto: true,
})

// A short day heading, and the full date once the year is not this one.
const headingFor = (date) =>
	date.isSame(dayjs(), "year") ? date.format("ddd, D MMM") : date.format("ddd, D MMM YYYY")

const days = computed(() => {
	const grouped = []
	for (const log of checkins.data || []) {
		const date = dayjs(log.time)
		const key = date.format("YYYY-MM-DD")
		const last = grouped[grouped.length - 1]
		if (last?.date === key) last.logs.push(log)
		else grouped.push({ date: key, heading: headingFor(date), logs: [log] })
	}
	return grouped
})

// Back to the first page on every change: page 2 of the old range has nothing
// to do with page 1 of the new one, and `next()` would concatenate the two.
watch(listFilters, (filters) => {
	checkins.update({ start: 0, filters })
	checkins.reload()
})

const clearDates = () => {
	fromDate.value = ""
	toDate.value = ""
}

const setThisMonth = () => {
	fromDate.value = monthStart
	toDate.value = today
}

const refresh = (event) => {
	checkins.reload().finally(() => event.target.complete())
}
</script>
