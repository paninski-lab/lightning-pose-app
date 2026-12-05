# Release notes

One file per release, `<version>.md` (for example `2.4.4.0.md`). `scripts/publish_github_release.sh` uses it as the GitHub release description.

It's a short summary for users, not a copy of the CHANGELOG:

- First line: the Lightning Pose version it's built for, and how to update.
- **What's new**: the major changes, numbered, biggest or most useful first, in plain language. Group small fixes at the end.
- A link to the release's CHANGELOG section, which keeps every change and the test that covers it.

Write it in the release PR, from the CHANGELOG section, so it's reviewed with the version bump. [2.4.4.0.md](2.4.4.0.md) is the model.
