# Releasing the SSH skill

Use numeric `MAJOR.MINOR.PATCH` versions and publish a matching `vMAJOR.MINOR.PATCH` Git tag. The skill metadata and Python package share the release version. The JSON result schema has its own version, which changes when its consumer contract requires it.

## Prepare the release

1. Pick the release version. From the repository root, set `version` to the number without the `v` prefix and run the version helper.

   ```sh
   version=0.0.3
   python3 scripts/bump-version.py "$version"
   ```

2. Move the user-visible notes from **Unreleased** to a dated section in [CHANGELOG.md](CHANGELOG.md). Add a link for the new tag, update the comparison link, and leave **Unreleased** ready for the next change.
3. Run the [contributor checks](CONTRIBUTING.md#running-checks) and build the distribution in your development environment.

   ```sh
   python3 scripts/bump-version.py --check "$version"
   python -m pip install build
   python -m build
   ```

4. Review the release diff and land it on `main`. Use that exact, tested commit for the tag. Existing release tags are immutable.

## Publish and verify

From the released commit on `main`, with the same `version` shell variable, create the annotated tag from the changelog entry and publish it.

```sh
tag="v$version"
git fetch origin main
test "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)" || exit 1
python3 scripts/bump-version.py --check "$version" || exit 1
notes=$(mktemp)
awk -v heading="## [$version] - " '
  /^## / { selected = index($0, heading) == 1; next }
  /^\[[^]]+\]: / { exit }
  selected && NF { print }
' CHANGELOG.md > "$notes"
test -s "$notes" || exit 1
commit=$(git rev-parse HEAD) || exit 1
printf '\nReviewed source commit: `%s`.\n' "$commit" >> "$notes"
git tag -a "$tag" -F "$notes" &&
  git push origin "refs/tags/$tag" &&
  gh release create "$tag" --verify-tag --title "$tag" --notes-file "$notes"
```

Verify the published release with `gh release view "$tag"`. From an empty temporary project, run the following command and confirm that the installed skill metadata reports the chosen version.

```sh
npx skills add "https://github.com/Kryst4lskyxx/ssh-for-agent/tree/$tag" --skill ssh-for-agent -a codex -y
```
