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

## Merging a new hrms release

```bash
cd apps/hrms
git subtree split --prefix=frontend -b hrms-frontend <new tag>

cd ../frontier_hr
git subtree pull --prefix=frontend ../hrms hrms-frontend --squash
bench build --app frontier_hr
```

Then write the new hrms version into `VENDORED_FROM`.
`frontier_hr.install.warn_on_hrms_drift` reads it at the end of every migrate
and prints a warning while it does not match the installed hrms, because this
app calls 36 `hrms.api.*` endpoints and hrms moves a few of those signatures
every year -- `get_shifts`, `get_leave_balance_map` and
`get_expense_claim_summary` all lost their `employee` argument in one release.
A copy left behind therefore fails in an employee's hand, with no build error
and no migrate error.

Conflicts can only appear where upstream touched one of the lines below.
Everything else merges on its own. Do this on **every** hrms update: the app
calls `hrms.api.*`, so a copy left behind drifts away from the hrms it talks to
and fails quietly.

## How a feature is added

Nothing new goes into an upstream file. Each one that MyHRMS extends spreads an
array or object from `src/myhrms/`, and the feature is added there:

| upstream file | socket | module |
| ---- | ---- | ---- |
| `src/views/Home.vue` | `...extraQuickLinks(__)` | `src/myhrms/app.js` |
| `src/router/index.js` | `...extraRoutes` | `src/myhrms/app.js` |
| `src/components/RequestPanel.vue` | `...extraMyRequestItems()` | `src/myhrms/requests.js` |
| `src/components/RequestList.vue` | `...extraRequestFields` | `src/myhrms/requests.js` |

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
| `src/views/Home.vue` | 2 | `...extraQuickLinks(__)` |
| `src/components/FormField.vue` | 13 | a branch for the Time fieldtype |
| `src/views/Login.vue`, `src/components/BaseLayout.vue`, `src/components/InstallPrompt.vue` | 4 | the name shown to the user |

Everything else is new and ours: `src/myhrms/`, `vite.config.myhrms.js`,
`src/views/leave/ShortLeaveRequestForm.vue`,
`src/components/ShortLeaveRequestItem.vue`, `src/data/shortLeave.js`.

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
