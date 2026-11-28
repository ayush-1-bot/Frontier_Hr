# This directory is vendored

The source here is the **Frappe HR** mobile frontend from
[frappe/hrms](https://github.com/frappe/hrms), copied in with `git subtree` and
rebranded as MyHRMS. It is not written by Frontier Softech, apart from the
short leave screens and the handful of lines listed below.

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
git subtree pull --prefix=frontend ../hrms hrms-frontend
bench build --app frontier_hr
```

Conflicts can only appear where upstream touched one of the lines below.
Everything else merges on its own. Do this on **every** hrms update: the app
calls `hrms.api.*`, so a copy left behind drifts away from the hrms it talks to
and fails quietly.

## What we changed, and why

Rebranding, five files:

| file | change |
| ---- | ------ |
| `vite.config.js` | manifest name, `start_url`/`scope`/`id` of `/myhrms`, `outDir` |
| `package.json` | `--base` and the html copy point at frontier_hr |
| `index.html` | title |
| `src/router/index.js` | history base `/myhrms` |
| `src/main.js` | service worker URL, dev boot endpoint, push notification key |
| `src/views/Login.vue`, `src/components/BaseLayout.vue`, `src/components/InstallPrompt.vue` | the name shown to the user |

Short leave, three new files and four edits:

| file | change |
| ---- | ------ |
| `src/views/leave/ShortLeaveRequestForm.vue` | new |
| `src/components/ShortLeaveRequestItem.vue` | new |
| `src/data/shortLeave.js` | new |
| `src/views/Home.vue` | one more entry in `quickLinks` |
| `src/router/leaves.js` | two routes |
| `src/components/RequestPanel.vue`, `RequestList.vue`, `src/data/config/requestSummaryFields.js` | short leave in My Requests |
| `src/components/FormField.vue` | a `Time` branch |

`FormField.vue` is not ours by choice: hrms left `<!-- Time -->` with nothing
under it, so a Time field draws its label and no input. It has to be a native
`<input type="time">`, because frappe-ui's `Input` checks its `type` prop
against a whitelist with no "time" in it, renders nothing and only warns on the
console. Drop that change if a later hrms implements the fieldtype.
