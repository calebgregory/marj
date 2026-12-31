#!/usr/bin/env bash
# Decide whether to release $PROJECT (marj, kint or peop), and tag the release. The release
# workflow (.github/workflows/release.yml) runs this, and its header says how a release is chosen.
# Writes `release`, and for a release `version`, `tag` and `previous-tag`, to $GITHUB_OUTPUT.
set -eo pipefail

release() {
  uv run --no-project scripts/release.py "$PROJECT" "$@"
}

# A release is due but can't go out in this run: fail it, saying why.
defer() {
  local message="$PROJECT release deferred: $1"
  echo "::warning::${message//$'\n'/; }"
  echo "$message" >> "$GITHUB_STEP_SUMMARY"
  echo "release=false" >> "$GITHUB_OUTPUT"
  exit 1
}

prefix=$(release tag-prefix)
latest=$(release latest)
if [ "$latest" = 0.0.0 ]; then
  published=true # nothing released yet, so nothing to finish
else
  published=$(gh release view "$prefix$latest" --repo "$GITHUB_REPOSITORY" --json isDraft --jq '.isDraft | not' 2>/dev/null || echo false)
fi
if [ "$published" != "true" ]; then
  echo "$prefix$latest is tagged but has no published Release: finishing it"
  echo "Finishing existing tag $prefix$latest. Main commits after that tag belong to a later release." >> "$GITHUB_STEP_SUMMARY"
  {
    echo "release=true"
    echo "version=$latest"
    echo "tag=$prefix$latest"
    echo "previous-tag=$prefix$(release latest --below "$latest")"
  } >> "$GITHUB_OUTPUT"
  exit 0
fi

git fetch origin main
sha=$(git rev-parse FETCH_HEAD)
status=0
version=$(release version --since "$prefix$latest" --until "$sha") || status=$?
if [ "$status" -eq 2 ]; then
  echo "$PROJECT has nothing to release at $sha"
  echo "release=false" >> "$GITHUB_OUTPUT"
  exit 0
fi
[ "$status" -eq 0 ] || exit "$status"

# kint and peop go first: a marj tagged here could need one that nobody can install yet.
problems=$(release check-dependencies --until "$sha") ||
  defer "$PROJECT can't be released at $sha: ${problems:-its dependencies could not be checked}. Rerun once that is fixed or released."

deadline=$((SECONDS + 900))
while true; do
  test_status=$(gh run list --repo "$GITHUB_REPOSITORY" --workflow test --branch main --event push --commit "$sha" --limit 1 --json status,conclusion --jq '.[0] | if . == null then "missing" elif .status == "completed" then .conclusion else .status end')
  case "$test_status" in
    queued|in_progress|waiting|pending|requested)
      if [ "$SECONDS" -ge "$deadline" ]; then
        test_status="timed out after 15 minutes ($test_status)"
        break
      fi
      echo "Waiting for test workflow on $sha: $test_status"
      sleep 30
      ;;
    *) break ;;
  esac
done
if [ "$test_status" != "success" ]; then
  defer "latest main commit $sha has test status '$test_status'. Rerun after its test workflow succeeds."
fi

# GitHub refuses to let this token create a ref at a commit whose workflow
# files differ from main's, by git push or through the API.
status=0
git diff --quiet "$sha" HEAD -- .github/workflows || status=$?
if [ "$status" -eq 1 ]; then
  defer "workflow files changed on main after $sha. Rerun once a newer commit passes the test workflow."
fi
[ "$status" -eq 0 ] || exit "$status"

current=$(git ls-remote origin refs/heads/main | cut -f1)
if [ "$current" != "$sha" ]; then
  defer "main advanced from $sha to $current during planning. Rerun to include the new changes."
fi

# Fails, rather than moving it, if the tag already exists.
git push origin "$sha:refs/tags/$prefix$version"
echo "Releasing main commit $sha as $prefix$version. Later merges belong to the next release." >> "$GITHUB_STEP_SUMMARY"
{
  echo "release=true"
  echo "version=$version"
  echo "tag=$prefix$version"
  echo "previous-tag=$prefix$latest"
} >> "$GITHUB_OUTPUT"
