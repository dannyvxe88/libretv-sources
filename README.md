# libretv-sources

Auto-updated LibreTV source subscription for personal/family use.

- Subscription URL (LibreTV-SourceList v2):
  `https://raw.githubusercontent.com/dannyvxe88/libretv-sources/main/libretv-sources.json`
- `libretv-sources.json`: CMS VOD sources + public IPTV M3U live sources (with EPG where available).
- `scripts/update_sources.py`: weekly scan; merges candidate lists, screens out adult-only and dead/unrelated APIs, adds new working sources.
- `reports/last-run.json`: last run diagnostics (counts, failures, rejected candidates, play checks).
- GitHub Actions runs weekly (Sunday 19:00 UTC / Monday 02:00 Asia/Bangkok), plus on push and manual dispatch.

Notes:
- Only public, community-listed CMS APIs are used; no credentials or private data belong here.
- Baseline sources are kept even if a runner-side check fails (runner location can differ from home); the weekly Mac mini health check reports real failures from the home network.
- Live lists are curated URLs; they update upstream.
