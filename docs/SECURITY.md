# Security checks and updates

Everything below runs on GitHub Actions; nothing needs to be installed locally.

## Weekly schedule (Monday)

| Time (UTC) | What | Where |
|---|---|---|
| ~01:00 | Dependabot looks for updates to Python packages, the `python` base image and the GitHub Actions used here, and opens pull requests. | `.github/dependabot.yml` |
| 03:00 | CI rebuilds and publishes `ghcr.io/bse666/hometv:latest` with a freshly pulled base image, so Debian security fixes (ffmpeg, OpenSSL, ...) reach the image even when the code did not change. | `.github/workflows/ci.yml` |
| 04:00 | Security scan: `pip-audit` on the Python dependencies, Grype on the published image, CodeQL on the code. | `.github/workflows/security.yml` |

Results appear in the repository under **Security > Code scanning**. A failed run is reported by GitHub's usual workflow mail. All three workflows can also be started by hand under **Actions > Run workflow**.

## Automatic rollout

When CI passes on a Dependabot pull request, `.github/workflows/dependabot-automerge.yml` squash-merges it and starts CI on `main`, which publishes a new `latest` image. Major version jumps (for example `v4` to `v5` of an action) are left open for a human to review. The Python minor version of the base image (3.13) is kept on purpose; moving to a new Python release is a deliberate change.

A running container picks up the new image on its next pull, for example via the TrueNAS app update button, `docker compose pull && docker compose up -d`, or a tool such as Watchtower.

## Repository settings worth enabling

Under **Settings > Code security**: *Dependabot alerts* and *Dependabot security updates*. These open pull requests for known vulnerabilities right away instead of waiting for Monday, and they are merged by the same auto-merge workflow.

## Reporting a problem

Open a [private security advisory](https://github.com/bse666/hometv/security/advisories/new) instead of a public issue. CodeQL also runs on every push to `main` that touches `src/`, so the Security tab shows the state of the default branch and closes alerts once a fix is merged.

What the running service protects against (DNS rebinding, cross-site requests, oversized or explosive input) is described in the README under *Security*; the code is in `src/hometv/security.py`.
