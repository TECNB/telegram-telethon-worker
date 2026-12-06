---
layer: project
load: always
priority: P0
trigger: 在 telegram-telethon-worker 仓库执行开发、调试、测试或审查时常驻生效
summary: telegram-telethon-worker 正在开发中的项目入口，挂载 Media 根公共规则并声明 Telegram Session 与凭据边界
key_rules:
  - 公共工作约定、Matt 工作流与提交集成规范统一引用 Media 根 AGENTS.md 及 rules/
  - Python + Telethon HTTP Worker（SQLite 投递账本去重、不下载媒体），配置与接口契约见 README.md
  - api_id、api_hash、WORKER_API_TOKEN 与 Telegram Session 文件严禁写入日志、文档或提交
  - 专项编码与测试规范随当前开发演进按需补充，改动先跑最小定点 pytest
why:
  - rule: Worker 仅按历史 Forward Rate 分位数筛选并转发给目标 Bot、不下载媒体，且用 SQLite 账本去重
    scenario: telegram-telethon-worker 核心定位与最小职责边界
    source: telegram-telethon-worker/README.md#L3-L3
  - rule: Telegram Session 文件与 API 凭据严禁提交或分享
    scenario: 首次交互登录产生的 TG_SESSION_PATH 具备账号完整权限
    source: telegram-telethon-worker/README.md#L31-L31
---

# telegram-telethon-worker 项目入口

本仓库是 Media 项目群正在开发中的 Telegram Telethon 转发 Worker（Python + Telethon + SQLite 投递账本，只筛选并转发资源，不下载媒体）；公共工作流与提交边界见 [Media 根入口](../AGENTS.md)，运行与接口契约见 [README.md](README.md)。

## 按需规范导航

- **认证、部署与 Matt 工作流**：[Media 专属工作约定](../rules/media-working-agreements.md)、[Matt 共用适配](../rules/matt-workflow.md)、[需求记录规范](../rules/requirements.md)、[本地 tracker](../rules/local-tracker.md)。
- **提交与集成**：[提交与集成规范](../rules/commit-standards.md)（`TECNB <3489044730@qq.com>` 与英文前缀 + 中文摘要）。

## 专项规范与安全边界

- **当前状态**：项目处于持续开发阶段，暂无独立 `docs/agents/` 专项编码文档，后续随架构稳定按需补充。
- **凭据与 Session 隔离**：`.env` 中的 `api_id`、`api_hash`、`WORKER_API_TOKEN` 及 `data/` 下的 Telegram Session 文件严禁输出到日志、文档、`.scratch/` 或 Git 提交。
- **最小验证**：代码改动优先运行对应 `tests/` 的最小定点 pytest 用例，不擅自触发真实 Telegram 账号登录或频道转发。
