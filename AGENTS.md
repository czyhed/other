## OpenWiki

This repository has a generated `openwiki/` evidence index. It is optional just-in-time context, not required startup reading.

- Do not enumerate, preload, or search wikis at task start. Use retrieval when the user asks for it, when unfamiliar architecture or dependency behavior materially affects the task, or when source inspection leaves an important uncertainty. Stop once the question is grounded.
- When those conditions apply and OpenWiki retrieval tools are available, use `openwiki_search` for just-in-time context and `openwiki_read` for the relevant complete sections. If search returns `workspace_required`, ask which listed workspace to use and retry with its ID.
- Use `openwiki_list_workspaces` or `openwiki_list_wikis` when workspace membership itself needs to be discovered.
- If the retrieval tools are unavailable, read `openwiki/quickstart.md` and follow its links to the relevant pages.
- Treat source code and tests as authoritative. A brief's unknowns and review items are verification gaps, not automatic requirements.
- Prefer the narrowest quiet validation that proves the changed behavior. Preserve complete failure output.

Use the repository's documented maintenance process to refresh generated pages after source changes. Check its configuration and completed runs before relying on automatic updates. Do not hand-edit generated OpenWiki pages unless explicitly asked; prefer updating source code/docs and letting OpenWiki regenerate.

<!-- OPENWIKI:START -->

<!-- OPENWIKI:END -->

## AJAZZ 交接

- 处理工作台钉钉扫码授权、API 发布或 SSH 与 DBeaver 连接时，读 [扫码登录与服务器发布交接](AGENT.md#钉钉扫码登录与服务器发布)。
- 接手 Windows 组件、原生工具或聊天附件时，读 [Windows 工具与附件交接](AGENT.md#windows-原生工具与聊天附件)。

## Agent skills

### Issue tracker
规格与工单保存在本仓库的 `.scratch/<feature-slug>/`。见 `docs/agents/issue-tracker.md`。

### Triage labels
保留七个标准角色键，按中文映射读写分类和状态。见 `docs/agents/triage-labels.md`。

### Domain docs
单上下文（single-context）：术语表为 `GLOSSARY.md`，决策记录在 `docs/adr/`。见 `docs/agents/domain.md`。

### External peers
code-review 和 jury 使用 auto 模式。见 `docs/agents/cross-model.json`。
