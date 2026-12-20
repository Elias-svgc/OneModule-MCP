## Summary

<!-- Briefly describe what this PR changes and why. Link any related issue (e.g. Fixes #123). -->

## Type of Change

- [ ] Bug fix (non-breaking change fixing an issue)
- [ ] New feature / MCP mod / Skill support
- [ ] Security hardening
- [ ] Documentation / SEO / CI

## Verification Checklist

- [ ] `python comprobar_proyecto.py` passes with **0 problems** and no personal paths (`C:\Users\...`).
- [ ] `python pc_agent_mcp.py --check` reports `Result: OK`.
- [ ] `python -m unittest discover -s tests -v` passes completely.
- [ ] `node zeroscript-extension/test-parser.js`, `test-chatgpt.js`, and `test-handoff.js` pass.
- [ ] All `.bat` and `.cmd` files preserve `CRLF` line endings and handle paths containing spaces.
- [ ] If user-facing behavior changed, both `README.md` (English) and `README.es.md` (Spanish) plus `CHANGELOG.md` were updated.
- [ ] Contribution complies with **GPL-3.0-or-later** and preserves [LICENSE](LICENSE) and [NOTICE.md](NOTICE.md).
