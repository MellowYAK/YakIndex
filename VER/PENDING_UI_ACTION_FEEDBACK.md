# UI action feedback requirement
Recorded 2026-12-13; implemented in a10 candidate, acceptance pending.
Every action must visibly acknowledge input, distinguish submitting, queued, running, complete, partial, failed, cancelled and unknown; disable repeat submissions and use durable job identity; show actual changes and watcher state; preserve status across navigation; never fabricate percentages. Use existing canonical job/activity and i18n; animations respect reduced motion. Test actual delayed submission, duplicate prevention, durable status, auto-index and existing controls before release.
