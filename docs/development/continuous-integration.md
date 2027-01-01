# Continuous Integration

The repository CI validates changes before they are merged.

## Triggers

- Pushes to main, feature/**, fix/**, and ci/**.
- Pull requests targeting main.
- Manual dispatch from GitHub Actions.

## Test matrix

The tests workflow runs the complete tests/ suite on Python 3.12 on both
ubuntu-latest and windows-latest. Windows coverage is important for the
plugin sandbox, process lifecycle, and Windows Job Object behavior.

A separate Linux CLI smoke job verifies the base installation, demo execution,
and report ZIP output without installing development extras.

Pytest emits a JUnit XML report for each operating system. Reports are uploaded
as workflow artifacts even when tests fail, when a report file was produced.
Artifacts are retained for 14 days.

## Development loop

1. Push a commit to a matching feature branch.
2. Wait for tests and lint workflows to complete.
3. Inspect failed jobs and logs; download the JUnit artifact when useful.
4. Fix the issue on the same feature branch and push again.
5. Merge only after required platform checks pass.

The test job has a 45-minute timeout. Superseded runs for the same branch are
cancelled. CI runs on GitHub-hosted virtual machines; it does not replace
manual validation on a developer's physical Windows machine when desktop- or
hardware-specific behavior is involved.

## Desktop and dependency workflows (M12)

`tests.yml` (Python on Ubuntu and Windows) and `lint.yml` (ASCII guard) existed
before M12. `desktop.yml` adds frontend tests and build, `cargo check` and
`cargo test` on the MSRV and stable, and a packaged sidecar smoke test, all on
Windows. `dependencies.yml` checks lock freshness and advisories and builds an
SBOM.
