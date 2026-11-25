# Security

host-headroom runs only read commands (process listings, disk and memory readings,
`git status`-style queries) and writes only to `~/.cache/host-headroom/` and the
`--html` file you name. It never kills, deletes or edits anything.

To report a vulnerability, please use GitHub's private security advisories on this
repository (Security tab, "Report a vulnerability"). Please do not open a public
issue for it. Expect an acknowledgment within a few days.
