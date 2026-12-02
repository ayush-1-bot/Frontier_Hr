#!/usr/bin/env bash
#
# Merge a new Frappe HR release into the vendored frontend under ./frontend.
#
#   ./frontend/sync-upstream.sh v16.62.0
#
# The directory this lives in is a copy of the hrms frontend, pulled in with
# git subtree and served as MyHRMS. It does not move when hrms is updated, so
# it has to be merged by hand -- see VENDORING.md for why, and for the list of
# upstream files we have added lines to.
#
# This script runs the four commands in that file in order and stops at the
# first thing that needs a person. It never pushes and never resolves a
# conflict for you.

set -euo pipefail

SPLIT_BRANCH="hrms-frontend"
SCREENS="home, leaves, attendance, short leave, expense claim, salary slip"

FRONTEND_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="$(dirname "$FRONTEND_DIR")"
BENCH_DIR="$(cd "$APP_DIR/../.." && pwd)"
HRMS_DIR="$BENCH_DIR/apps/hrms"
VENDORED_FROM="$FRONTEND_DIR/VENDORED_FROM"

say() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
die() { printf '\n\033[31mstopped: %s\033[0m\n' "$*" >&2; exit 1; }

REF="${1:-}"
[ -n "$REF" ] || die "no hrms release given.

  usage: ./frontend/sync-upstream.sh <hrms tag or branch>
  e.g.   ./frontend/sync-upstream.sh v16.62.0

  Tags are listed at https://github.com/frappe/hrms/releases"

[ -d "$HRMS_DIR/.git" ] || die "no hrms checkout at $HRMS_DIR"

# A subtree pull rewrites files across ./frontend. Uncommitted work there would
# be mixed into the merge with no way to tell the two apart afterwards.
say "Checking the working tree is clean"
if [ -n "$(git -C "$APP_DIR" status --porcelain --untracked-files=no)" ]; then
	git -C "$APP_DIR" status --short --untracked-files=no
	die "commit or stash the above first."
fi

say "Fetching hrms"
git -C "$HRMS_DIR" fetch --tags --quiet origin || echo "  (fetch failed, carrying on with what is already here)"
git -C "$HRMS_DIR" rev-parse --verify --quiet "$REF^{commit}" >/dev/null \
	|| die "hrms has no '$REF'. Check the tag name, or run 'git -C apps/hrms fetch --tags'."

# The version the drift warning compares against is the one hrms reports at
# runtime, so take it from the release itself rather than from the tag name.
NEW_VERSION="$(git -C "$HRMS_DIR" show "$REF:hrms/__init__.py" | sed -n 's/^__version__ *= *["'"'"']\([^"'"'"']*\)["'"'"'].*/\1/p' | head -1)"
[ -n "$NEW_VERSION" ] || die "could not read __version__ out of hrms at $REF"
OLD_VERSION="$(grep -v '^[[:space:]]*#' "$VENDORED_FROM" | grep -m1 . || echo "unknown")"
echo "  $OLD_VERSION  ->  $NEW_VERSION"

say "Splitting the hrms frontend out of $REF (slow, it walks the history)"
SPLIT_SHA="$(git -C "$HRMS_DIR" subtree split -q --prefix=frontend "$REF" | tail -1)"
git -C "$HRMS_DIR" branch -f "$SPLIT_BRANCH" "$SPLIT_SHA"

say "Merging it into ./frontend"
if ! git -C "$APP_DIR" subtree pull --prefix=frontend "$HRMS_DIR" "$SPLIT_BRANCH" --squash \
	-m "Merge hrms $NEW_VERSION into frontend"; then
	CONFLICTS="$(git -C "$APP_DIR" diff --name-only --diff-filter=U || true)"
	[ -n "$CONFLICTS" ] || die "the merge failed without leaving conflicts. Read the error above."
	printf '\n\033[33mConflicts in:\033[0m\n%s\n' "$CONFLICTS"
	die "resolve those, then:

    git -C $APP_DIR add <the files>
    git -C $APP_DIR commit
    cd $BENCH_DIR && bench build --app frontier_hr
    echo '$NEW_VERSION' into frontend/VENDORED_FROM, keeping its comments

  VENDORING.md lists the lines we add to upstream files and how to resolve
  each one. A conflict in FormField.vue means hrms implemented the Time
  fieldtype themselves: take theirs and drop ours."
fi

say "Building"
# The merge is already committed by this point. Say so, or a failed build looks
# like the whole thing was a no-op and the next run starts from a merged tree.
if ! (cd "$BENCH_DIR" && bench build --app frontier_hr); then
	die "the merge is committed, but the build failed.

  Nothing was written to VENDORED_FROM, so the migrate warning will keep
  pointing at $OLD_VERSION until a build succeeds. Fix the build, then:

    cd $BENCH_DIR && bench build --app frontier_hr
    echo '$NEW_VERSION' into frontend/VENDORED_FROM, keeping its comments

  A build that fails right after a merge is usually a dependency the new
  release added: run 'yarn install' in frontend/ and build again."
fi

# Keep the explanation at the top of the file, replace only the version line.
say "Recording hrms $NEW_VERSION in VENDORED_FROM"
awk -v v="$NEW_VERSION" '
	!done && !/^[[:space:]]*#/ && NF { print v; done = 1; next }
	{ print }
' "$VENDORED_FROM" > "$VENDORED_FROM.tmp" && mv "$VENDORED_FROM.tmp" "$VENDORED_FROM"
git -C "$APP_DIR" add "$VENDORED_FROM"
# Re-running against the release already vendored leaves nothing staged, and a
# commit with nothing to commit would fail the script after the work is done.
if git -C "$APP_DIR" diff --cached --quiet; then
	echo "  already $NEW_VERSION, nothing to record"
	OUTCOME="Already on hrms $NEW_VERSION. Rebuilt."
else
	git -C "$APP_DIR" commit --quiet -m "chore: MyHRMS is now vendored from hrms $NEW_VERSION"
	OUTCOME="Merged hrms $NEW_VERSION, built, and committed."
fi

cat <<EOF

$OUTCOME Nothing was pushed.

The merge only proves the files still fit together. MyHRMS calls 36
hrms.api.* endpoints, and hrms moves a few of those signatures every year
without any conflict to show for it -- the screen just stops loading. So
open /myhrms and walk through:

  $SCREENS

EOF
