# Releases

Crossby, Comitia, WADE and Magoo use the same release-PR process. Each package
keeps its own version, compatibility requirements and package checks.

## Which checks run

Code PRs run the full matrix. Merging to `main` starts release preparation
without repeating the matrix. Use **CI → Run workflow** for a full manual run.

On a Release Please PR, `scripts/ci_reuse.py` checks the changelog, manifest
and exact version replacements in `pyproject.toml`, `__init__.py` and `uv.lock`.
Only these five files can change. The script verifies the merged base PR's
successful CI run, the parents of the merge commit recorded in the CI run
name and its complete Git tree against the squash commit. A matching base
allows the Python matrix to run release and packaging tests. Lint, types
and the release contract still run.

The publisher verifies the release PR's successful CI against the tagged
tree before reusing it. Missing or inconsistent evidence falls back to
full checks. Manual publication always runs the full gate. Tag validation,
builds, clean installs and public hash checks run on every release.

## Approving a release

Normal PR merges update one pending release PR. They do not independently bump
the version on `main` or publish a package. Release Please collects unreleased
Conventional Commits and updates `pyproject.toml`, the package `__version__`,
`uv.lock`, its release manifest and `CHANGELOG.md` together.

Review that PR and its changelog, wait for CI and review findings to be clear,
then merge it. This is the approval to ship. The remaining steps are automatic:

1. `Prepare Release` tags the reviewed merge commit and creates draft notes.
2. The tag starts `Publish to PyPI`, using the repository's registered publisher
   workflow (`publish.yml` for Crossby).
3. The build job checks matching source versions, changelog, tag identity and
   ancestry on `main`, then verifies prior CI or runs the full quality gate.
   Automatically prepared drafts target the full reviewed commit SHA.
   The job rejects manual drafts that name only a moving branch. It builds
   a wheel and source archive once, checks their contents and clean-installs
   both.
4. A separate upload job publishes those exact files with PyPI Trusted
   Publishing. Only this job receives OIDC publishing permission.
5. A verification job checks the public artifact hashes and clean-installs the
   public package. Only after it passes are the draft GitHub notes published.

No terminal release command or second **Publish Release** click is needed for
the normal path. The release PR can be reviewed and merged by a maintainer or
an authorized agent. The automation never enables auto-merge itself.

## Versions and compatibility

- `fix:` produces a patch release; `feat:` produces a minor release.
- A `!` or `BREAKING CHANGE:` footer produces a major release, including for
  packages below 1.0. The same policy applies across the four repositories.
- Documentation, tests and maintenance changes can accumulate until the next
  release-worthy change. Use a `fix:` commit for a maintenance correction that
  needs a package release; an override alone does not make hidden changelog
  entries release-worthy.
- Crossby consumers keep independent version ranges. A new Crossby API can
  require a dependency-update PR in its consumers; it does not force identical
  package versions or simultaneous releases.

To refresh the pending release PR or deliberately choose a new stable version:

```bash
gh workflow run auto-version.yml --ref main
gh workflow run auto-version.yml --ref main -f release_as=X.Y.Z
```

Use a real `MAJOR.MINOR.PATCH` value above the published version. Review the
resulting release PR. The override chooses the version for that refresh; if
another merge refreshes the PR, request the override again before merging the
release. Do not edit the manifest as an ordinary version-bump
shortcut. Keep the explicit package and lockfile updaters in
`release-please-config.json`: `release-contract` exercises the actual engine
bundled in the pinned action and verifies that dependency resolutions survive
the update. The explicit override uses the matching CLI because the pinned
action does not forward that input in manifest mode. The contract also exercises
this CLI path. Update both engine pins alongside any release-action upgrade.

## One-time GitHub App configuration

Use a dedicated GitHub App installed only on the repositories it manages. It
needs repository **Contents**, **Issues** and **Pull requests** read/write, with
the default Metadata read access. It needs no webhook server, Actions write
permission or branch-protection bypass. Its token creates release PRs and tags;
ordinary required CI and review checks still apply to the merge.

Configure these Actions secrets separately in each repository:

- `RELEASE_APP_ID`: the numeric App ID.
- `RELEASE_APP_PRIVATE_KEY`: the downloaded private key, stored as an encrypted
  Actions secret. Do not commit it or paste it into issue/PR discussions.

For example, after selecting the intended repository and a local key file:

```bash
gh secret set RELEASE_APP_ID --repo OWNER/REPO --body "$release_app_id"
gh secret set RELEASE_APP_PRIVATE_KEY --repo OWNER/REPO < "$release_key_path"
```

The App token lets its PRs and tag pushes start workflows automatically.
`GITHUB_TOKEN` does not trigger ordinary downstream push workflows. Avoid
`pull_request_target`; GitHub's default policy blocks it in public repos.
See [workflow triggers](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow)
and [the default event policy](https://docs.github.com/en/actions/reference/security/securely-using-pull_request_target).

Keep PyPI's Trusted Publisher bound to the existing repository, publisher
filename and `pypi` environment. Renaming a workflow without updating that
registration breaks OIDC. The environment permits version-tag refs. Published
version tags must remain protected from updates and deletion.

## Cost controls

The four public repositories use standard Ubuntu runners. No larger runner,
paid GitHub plan or hosted release service is required. Release preparation
keeps one pending refresh, superseded PR CI is canceled, distribution artifacts
are retained for one day, and publishing does not retain dependency caches.
Keep paid runner and Copilot AI-review usage separate from this automation.

## Recovery

For a workflow outage or upload failure, inspect the failed step and rerun the
failed jobs for the same tag. The GitHub release remains a draft until public
verification succeeds. After a successful PyPI upload, rerunning the final
notes job does not rebuild or upload the package.

Verification allows up to five minutes of backoff for each of PyPI's metadata
and package-index checks to catch up. The public install refreshes its index without
parsing resolver error messages. Persistent install failures, incorrect hashes
and failing CLI checks still stop the release.

To restart publishing explicitly, dispatch the workflow **at the tag**, rather
than at `main` with only a tag input:

```bash
gh workflow run publish.yml --ref vX.Y.Z -f tag=vX.Y.Z
```

This preserves the tag-only environment and OIDC identity. Source and tag
versions must agree, and the tag must identify a reviewed commit on `main`.
Existing PyPI files must have the expected hashes. A partial upload can resume;
different bytes for an existing filename stop the workflow. If one-day build
artifacts have expired, rerun the build and check the comparison before
continuing. Do not bypass a hash conflict or replace an uploaded distribution.

If App authentication fails, check its installation, approved permissions and
the two repository secrets, then refresh `Prepare Release`. If only GitHub
notes failed after a verified upload, rerun that job. Fix a materially wrong
published package with a new release version. Never force-push a published tag.

## Migrating older checkouts

`scripts/auto_version.py` and `scripts/release.sh` are legacy entry points and
refuse to change or publish managed releases. `scripts/install-hooks.sh` no
longer installs a version-bump hook.
An old copied `pre-push` hook is not automatically removed: inspect your Git
hook directory and remove that copy explicitly if it invokes the old script.
Preserve unrelated hooks. Use the release PR or version override above instead.

The initial manifest is bootstrapped from the last published version. Existing
changelog history and published tags remain intact.
