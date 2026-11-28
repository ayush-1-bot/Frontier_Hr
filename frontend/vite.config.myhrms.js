// The MyHRMS build. It is the vendored Frappe HR config with our output path,
// base URL, PWA identity and page title laid over the top, so ./vite.config.js,
// ./package.json and ./index.html stay byte-identical to upstream and never
// conflict on a subtree merge. See ./VENDORING.md.
import { VitePWA } from "vite-plugin-pwa"

import base from "./vite.config.js"

const NAME = "MyHRMS"
const ROUTE = "/myhrms"

export default {
	...base,
	base: "/assets/frontier_hr/myhrms/",
	build: { ...base.build, outDir: "../frontier_hr/public/myhrms" },
	plugins: [
		// VitePWA() returns several plugins, so the vendored ones are dropped by
		// name and ours added in their place.
		...base.plugins.flat().filter((p) => !p?.name?.startsWith("vite-plugin-pwa")),
		VitePWA({
			registerType: "autoUpdate",
			strategies: "injectManifest",
			injectRegister: null,
			devOptions: { enabled: true },
			manifest: {
				display: "standalone",
				name: NAME,
				short_name: NAME,
				start_url: ROUTE,
				scope: ROUTE,
				id: ROUTE,
				description: "Everyday HR & Payroll operations at your fingertips",
				theme_color: "#ffffff",
				// ponytail: still the Frappe HR artwork; swap the paths once we
				// have our own icons under frontier_hr/public/manifest/.
				icons: [192, 512].flatMap((size) =>
					["any", "maskable"].map((purpose) => ({
						src: `/assets/hrms/manifest/manifest-icon-${size}.maskable.png`,
						sizes: `${size}x${size}`,
						type: "image/png",
						purpose,
					}))
				),
			},
		}),
		{
			name: "myhrms-brand-index-html",
			transformIndexHtml: (html) =>
				html
					.replace(/<title>[^<]*<\/title>/, `<title>${NAME}</title>`)
					.replace(
						/(name="apple-mobile-web-app-title" content=")[^"]*"/,
						`$1${NAME}"`
					),
		},
	],
}
