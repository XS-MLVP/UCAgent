
# UCAgent release versions

PRs into `main` need exactly one version label. The `release:major` label
bootstrapped the SemVer series at `v2.0.0` after the date-based releases. The
label on each merged PR selects the bump from the latest SemVer tag:

| Label | Use it for | Next tag from `v2.0.0` |
| --- | --- | --- |
| `release:patch` | Compatible fixes and maintenance | `v2.0.1` |
| `release:minor` | Compatible functionality | `v2.1.0` |
| `release:major` | Incompatible changes | `v3.0.0` |

Define these three GitHub labels and require the `release-label` check if the
branch protection should enforce the policy before merging. On a push to
`main`, **Version policy** checks that the SHA is a merged PR's result and is on
main's first-parent history. Direct pushes create no tag. The tag job serializes
selection, bootstraps `v2.0.0` independently of historical date-based tags, then
bumps the latest tag in the SemVer series. It verifies the version resolved by
`setuptools-scm` before pushing the annotated tag. Existing date-based tags keep
their names and remain the release-notes baseline for the first SemVer release.
Because the old date tags sort above `v2.x` in Python's version ordering,
applications requiring `UCAgent>=2.0.0,<3.0.0` use the upper bound so old date versions
cannot accidentally satisfy the `v2.0.0` minimum.
Before the first SemVer tag is reachable, **Unit Tests** installs the checkout as
the `2.0.0` candidate so the new plugin requirements can be tested before merge.
The release tag job still verifies the version from Git without that override.

Use the workflow's manual dispatch on `main` to retry an already merged PR,
optionally by its full SHA. An existing tag for that SHA is reused. If a newer
version already tagged a later commit, the job will not assign a new version to
the older commit. The workflow needs permission to create `v*` tags.

**Version policy** calls the existing Docker build after handling a `main`
push. A merged PR builds from its tag, while a direct push builds a development
image from the pushed commit. A successful retry also builds from the tag.
This call lets the Docker build run after a tag created with `GITHUB_TOKEN`.

## Publish packages, handbooks, and documentation

After pushing a SemVer tag, **Version policy** sends its tag and commit to
**Release UCAgent** (`.github/workflows/release.yml`) by `repository_dispatch`.
One successful tagged release includes the User Guide PDF and Developer Guide
PDF, built by `build-pandoc.yml` from that exact tagged commit. The release workflow
builds them for both automatic package releases and manual documentation refreshes.
An automatic version-tagged release also builds a wheel and sdist from that commit
and checks that both versions match the tag. Before upload,
it compares the source runtime with a direct wheel and a wheel rebuilt from the sdist:
bundled runtime resources (including dotfiles), rendered templates and guides, Skills
on/off, default and explicit configuration, Global-to-Super submission, backend
inheritance, subprocess import paths, and Master browsing/child launch paths. It also
installs and probes the exact wheel to be uploaded from outside the checkout. These
checks do not call a model or run a simulator; a failed check blocks publication to
PyPI. After PyPI succeeds, a single release job publishes `UCAgent X.Y.Z` on
GitHub with generated change notes, installation instructions, the same wheel and
sdist, and both handbook PDFs. A failed PDF build or package publication prevents
the release job from running, so a release is not created without its required
assets. The Python and PDF branches no longer race to create the same version.

For a full release retry, run **Release UCAgent** from `main` with the existing
tag as `release_name` and `publish_pypi` enabled. It fills in missing Python assets
from PyPI and handbook PDFs from the tagged commit. Existing release notes and
uploaded assets are retained. To refresh documentation only, run the workflow with
`publish_pypi` disabled (the manual default): it builds the website and both PDFs
from the selected tag. The website is deployed to `gh-pages`. The PDFs replace
existing attachments without changing the release title, notes, or other assets;
if that tag has no GitHub Release, the workflow creates one. The website build
uses `main` so refreshing an older tag does not roll back `gh-pages`. The
release-notes draft workflow uses the latest tagged commit as its endpoint.

The PyPI [Trusted Publisher](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/)
uses project `UCAgent`, owner `XS-MLVP`, repository `UCAgent`, workflow filename
`release.yml`, and GitHub Actions environment `pypi`. Before the first package
release, register a Pending Trusted Publisher and configure the GitHub environment
to allow deployments from `main`. The upload job uses OIDC without a PyPI token secret.

## Inspect the version decision

To preview a decision locally, save the associated-PR API response and run the
read-only selector in a checkout with the `origin/main` ref and tags:

```bash
python .github/scripts/version_policy.py next <merge-sha> /path/to/associated-prs.json
```

The label and tag policy follows the version workflows in
[Toffee](https://github.com/XS-MLVP/toffee/blob/main/.github/workflows/version.yml),
[Picker](https://github.com/XS-MLVP/picker/blob/master/.github/workflows/version.yml), and
[XComm](https://github.com/XS-MLVP/xcomm/blob/master/.github/workflows/version.yml).
