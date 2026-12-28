# Vendored: YouTube Automation Agent (upstream)

This directory is a read-only vendor copy of the upstream project:

- Repository: https://github.com/darkzOGx/youtube-automation-agent
- Branch: master
- Commit: 81e0d54 (as cloned 2026-12-28)
- License: MIT (see LICENSE)
- Purpose: reference/product resource for the Reel Factory work. It is a
  separate Node.js application and is not merged into ytbot's Python pipeline.

It was cloned and copied here so the upstream product can be run and compared
against ytbot without overwriting ytbot. Keep its own dependencies isolated:
its runtime is Node.js 22.13+ and its own node_modules.

Run its built-in no-key sample from this directory:

    npm run sample

That renders a short storyboard MP4 under data/videos/. It does not publish,
does not require API keys, and does not touch ytbot data.

Upstream changes should be re-cloned and re-diffed deliberately; do not edit
this copy as if it were ytbot source.