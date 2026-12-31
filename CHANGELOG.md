# Changelog

Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Decimal version numbers `X.Y.Z` (Y and Z go from 0 to 9), not SemVer.

## [0.1.0] - 2026-12-31
### Added
- Pages shown in an isolated frame, without any network access, and updated on screen as soon as they change.
- Versions of each page: preview, and one button to go back, even from a broken page.
- Milestones and KPI values kept apart from the pages, with a log of every change.
- MCP server: guide, pages, versions, data, last error. A change is refused if the page changed since it was read.
- Docker image and example stack, everything to keep being in `/data`.
