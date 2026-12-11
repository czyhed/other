# 接手任务：员工工作台保留原生「产物」

基线：`hermes-enterprise-source-v2-artifacts.tar.gz`。v2 已完成以下改动；如果从 v2 开始，不需要再写一版产物页。如果目标分支是 v1，只移植下面这项导航改动、对应回归测试和交付文档，不要覆盖整份上游侧栏文件。

## 需要保留的行为

- 员工版使用 `VITE_WORKBENCH_EDITION=employee` 构建，默认简洁模式。左侧主导航顺序为「新建会话、技能与工具、产物」；不恢复消息平台、定时任务。普通 Hermes 版保持原样。
- 点「产物」进入 `/artifacts`，保留原有「全部 / 图片 / 文件 / 链接」、计数、刷新及空状态。展示的是本机网关可见的近期会话消息中可识别的输出，不是工作区目录列表或企业云盘。「图片」是展示类别，不代表必须开放图像生成工具。

## 代码边界

| 位置（相对源码根目录） | 接手时怎么处理 |
|---|---|
| `apps/desktop/src/app/chat/sidebar/index.tsx`，`navItems` | v1 的问题有两层：员工白名单没有 `artifacts`，后面的 `shownInMode('simple')` 又会过滤其 `advanced` 标记。v2 用员工白名单直接选三项；只对普通版本套用原有模式过滤。两者都保留 `applySidebarNavPrefs`。不要把上游 `artifacts` 的 `tier` 全局移除。 |
| `apps/desktop/src/app/routes.ts`、`apps/desktop/src/app/artifacts/index.tsx`、同目录 `artifact-utils.ts` | 分别是路由、产物页面、消息产物提取。保留原版会话来源、分类、去重和文件打开逻辑。无需新增 FastAPI 接口、数据库表、云存储、工具或权限。 |
| `apps/desktop/src/app/chat/sidebar/chat-sidebar.integration.test.tsx` | 保留员工版简洁模式下产物项可见且能成为当前选中项、消息平台及定时任务不作为导航按钮出现的回归测试。 |
| `enterprise-workbench/export_source.py` | 导出基于 Git HEAD 加显式文件清单；新改动若未提交，必须把有关文件列入清单，新包取新文件名，不覆盖 v1。 |

## 验收

在仓库锁定的 Node / pnpm 环境中，从源码根目录执行：

```bash
pnpm --dir apps/desktop exec vitest run src/app/chat/sidebar/chat-sidebar.integration.test.tsx src/app/artifacts/index.test.ts src/app/artifacts/remote-open.test.tsx
bash enterprise-workbench/build-desktop.sh
bash enterprise-workbench/desktop/launch-macos.sh "$PWD/enterprise-workbench/desktop/config.local.json"
```

最后一条需要按 README 配置的企业服务。人工验收：用测试员工登录 → 默认简洁模式点击「产物」→ 干净账号看四个页签与空状态 → 在员工会话生成一个文本文件，让助手以 `MEDIA:` 后跟文件的绝对路径交付，并在回复中提供一个 HTTPS 链接 → 刷新，分别在「文件」「链接」找到对应项。用包含已交付图片的会话核对「图片」。换到另一测试员工，不应看到前一员工的产物。不要拿真实员工数据做演示。以上是接手后的 GUI 验收步骤，不是对真实企业登录流程已实测的声明。
