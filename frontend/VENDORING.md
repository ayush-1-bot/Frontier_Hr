# This directory is vendored

The source here is the **Frappe HR** mobile frontend from
[frappe/hrms](https://github.com/frappe/hrms), copied in with `git subtree` and
served as MyHRMS. It is not written by Frontier Softech, apart from the short
leave screens and the handful of lines listed below.

It exists because the app at `/hrms` is a compiled Vue bundle with no extension
point: its Quick Links, its routes and its My Requests list are literal arrays
inside the bundle, and `hrms/www/hrms.html` is a standalone document that no
Frappe hook can inject into. A copy we own is the only way to add a screen
without editing hrms itself.

## Licence

hrms is **GPL-3.0**. This directory is a derivative of it and carries the same
licence, whatever the rest of frontier_hr is licensed under. Keep the files
here under GPL-3.0 and do not move hrms code out of this directory.

## The update cycle, start to end

```
            hrms updated
            bench update, or a Frappe Cloud deploy
                     |
     +---------------+---------------+
     |               |               |
  /hrms          frontend/       36 hrms.api.* calls
  updates        frozen copy,    may have moved:
  clean          still runs      one screen dies, silently
     |               |               |
     +---------------+---------------+
                     |
                     v
            bench migrate warns
            "built from 16.60.1, but 16.62.0 is installed"
                     |
                     v
            ./frontend/sync-upstream.sh v16.62.0
                     |
     +---------------+---------------+
     |               |               |
 dirty tree?     conflict?      build failed?
   STOPS           STOPS           STOPS
 commit or       resolve,        yarn install
 stash           add, commit     in frontend/
     |               |               |
     +---------------+---------------+
                     |  nothing in the way
                     v
            merge + build + VENDORED_FROM + commit
                     |
                     v
            walk /myhrms on a test site
            home, leaves, attendance, short leave,
            expense claim, salary slip
            (no script can do this part)
                     |
                     v
            payroll smoke test
            4 overridden controllers, 8 hooked doctypes
            a wrong number, not a blank screen
                     |
                     v
            push  ->  redeploy on Frappe Cloud
                      build output is git-ignored,
                      allow ~3 min extra build time
```

### 1. An hrms update lands

`bench update`, or a Frappe Cloud deploy that bumps hrms. Only `apps/hrms`
moves. This directory is a copy and stays where it was.

**Nothing breaks that day.** `/hrms` is upstream and updates cleanly. MyHRMS
keeps running the code it was built from, against the new backend. Most of it
goes on working.

The risk is narrow and quiet: MyHRMS calls 36 `hrms.api.*` endpoints, and hrms
moves a few of those signatures every year. `get_shifts`,
`get_leave_balance_map` and `get_expense_claim_summary` all lost their
`employee` argument in one release. When that happens to an endpoint we call,
that one screen stops loading. No build error, no migrate error, no message --
it fails in an employee's hand, not here.

### 2. The migrate tells you

`frontier_hr.install.warn_on_hrms_drift` runs at the end of every migrate and
compares `VENDORED_FROM` against the installed hrms:

```
MyHRMS was built from hrms 16.60.1, but hrms 16.62.0 is installed.
Merge the new release into apps/frontier_hr/frontend or /myhrms may break:
  see apps/frontier_hr/frontend/VENDORING.md
```

It warns, never throws. A migrate that has already run is not worth failing
over a frontend that is merely out of date.

### 3. Merge

```bash
./frontend/sync-upstream.sh v16.62.0
```

It refuses a dirty tree, reads the version out of the release rather than off
the tag name, splits the hrms frontend, merges it, builds, writes the version
into `VENDORED_FROM` and commits. It never pushes.

By hand it is these four, plus the `VENDORED_FROM` edit that is easy to
forget:

```bash
cd apps/hrms
git subtree split --prefix=frontend -b hrms-frontend <new tag>

cd ../frontier_hr
git subtree pull --prefix=frontend ../hrms hrms-frontend --squash
bench build --app frontier_hr
```

### 4. If it stops

The script stops at the two points that need a person, and says which.

**A conflict.** It stops before building, so nothing is half built. Conflicts
can only appear where upstream touched one of the lines in *What we changed*
below; everything else merges on its own. Resolve, `git add`, `git commit`,
build, then write the version into `VENDORED_FROM` by hand.

**A failed build.** The merge is already committed at that point, and the
script says so, because otherwise a failure here reads as a no-op and the next
run starts from a tree that is already merged. Usually a dependency the new
release added: `yarn install` in `frontend/`, build again.

### 5. Walk the screens

The merge proves the files still fit together. It proves nothing about the 36
endpoints, which can change shape with no conflict at all. Open `/myhrms` on a
test site and go through:

> home, leaves, attendance, short leave, expense claim, salary slip

A screen that stays empty is an endpoint that moved. Compare our call against
`hrms/api.py` at the new release and fix the call site under `src/`.

### 6. Check the payroll side as well

This directory is not the only thing coupled to hrms. `hooks.py` overrides
four hrms controllers -- Employee Checkin, Overtime Slip, Salary Slip, Salary
Structure Assignment -- and hooks `doc_events` on eight hrms doctypes. Those
call `super()` into hrms internals.

A release that renames a method there does not blank a screen; it changes a
number on a salary slip. Nothing warns about it. Run a salary slip and an
attendance cycle on a copy of real data before the update reaches production.

### 7. Push and deploy

Push as usual. On Frappe Cloud, redeploy so the new commit is picked up.

`frontier_hr/public/myhrms` and `frontier_hr/www/myhrms.html` are **build
output and git-ignored**: a fresh clone has no `/myhrms` page at all until
`bench build --app frontier_hr` has run. Frappe Cloud runs that during the
deploy, through the app-root `package.json`. Budget about three minutes of
extra build time for the frontend install.

## How a feature is added

Nothing new goes into an upstream file. Each one that MyHRMS extends spreads an
array or object from `src/myhrms/`, and the feature is added there:

| upstream file | socket | module |
| ---- | ---- | ---- |
| `src/views/Home.vue` | `...extraQuickLinks(__)` | `src/myhrms/app.js` |
| `src/router/index.js` | `...extraRoutes` | `src/myhrms/app.js` |
| `src/components/RequestPanel.vue` | `...extraMyRequestItems()` | `src/myhrms/requests.js` |
| `src/components/RequestList.vue` | `...extraRequestFields` | `src/myhrms/requests.js` |
| `src/components/ListView.vue` | `listOrderBy[doctype]` | `src/myhrms/lists.js` |

Each spread sits at the **top** of its array or object, and each import at the
top of its block. Upstream appends; we prepend; a release therefore lands with
upstream context on both sides of its own insertion and merges on its own. A
spread at the bottom shares an anchor with upstream's and does conflict, which
is how this started.

A second feature therefore changes **no** upstream file. Screens of our own go
under `src/views/` and `src/components/` with their own names, which cannot
collide.

The build is the same idea: `vite.config.myhrms.js` imports the vendored
`vite.config.js` and lays our output path, base URL, PWA identity and page
title over it, so `vite.config.js`, `package.json` and `index.html` stay
byte-identical to upstream. `yarn build` at the app root runs it, which is also
what `bench build --app frontier_hr` calls.

## What we changed, and why

| file | lines | change |
| ---- | ---- | ---- |
| `src/main.js` | 3 | service worker URL, dev boot endpoint, push notification key |
| `src/router/index.js` | 2 | history base `/myhrms`, `...extraRoutes` |
| `src/components/RequestPanel.vue` | 4 | our rows mixed into `myRequests`, each carrying its own list item so `updateRequestDetails` needs no change |
| `src/components/RequestList.vue` | 2 | `...extraRequestFields` in `fieldsMap` |
| `src/components/ListView.vue` | 8 | `listOrderBy` applied over `order_by`, so a punch history sorts by the punch |
| `src/views/Home.vue` | 2 | `...extraQuickLinks(__)` |
| `src/components/FormField.vue` | 13 | a branch for the Time fieldtype |
| `src/views/Login.vue`, `src/components/BaseLayout.vue`, `src/components/InstallPrompt.vue` | 4 | the name shown to the user |

`ListView.vue` sorts every list by `modified`. For a punch history that is
wrong: `modified` is when the row was written, so a biometric sync or a
back-dated correction jumps to the top, and an import that ran before the last
50 app check-ins sinks off the first page and reads to the employee as a punch
that never arrived. `listOrderBy` is applied **after** upstream's object
literal rather than inside it, so that line stays byte-identical and a release
that touches it merges on its own.

Everything else is new and ours: `src/myhrms/`, `vite.config.myhrms.js`,
`src/views/leave/ShortLeaveRequestForm.vue`,
`src/components/ShortLeaveRequestItem.vue`, `src/data/shortLeave.js`,
`src/views/attendance/CheckinHistory.vue`.

`CheckinHistory.vue` is a screen of ours because upstream's own check-in list
has one way in: the "View List" link inside `CheckInPanel`, which the panel
hides when Employee Checkin from the mobile app is switched off. A site that
punches on a biometric device switches it off, and its employees then have no
way to see their punches at all. Ours is reached from a quick link, groups the
punches under the day they happened, and reads them whatever wrote them.

`FormField.vue` is the one upstream file we add a field branch to. hrms left
`<!-- Time -->` with nothing under it, so a Time field drew its label and no
input: frappe-ui's `Input` checks its `type` prop against a whitelist with no
"time" in it, renders nothing and only warns on the console. We first drew the
two inputs in `ShortLeaveRequestForm.vue` to keep the vendored file pristine,
but a sibling of `FormView` is not inside it, so the inputs ignored its
`sm:w-96` and stretched across the window, and the "Time Off" section heading
stood empty above them. The branch at `<!-- Time -->` renders a native
`<input type="time">` in field order and is less code than the workaround was.

If upstream fills that placeholder in, the merge conflicts on that one hunk:
take theirs and delete ours.
