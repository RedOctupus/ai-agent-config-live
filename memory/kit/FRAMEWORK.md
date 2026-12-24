# 项目框架

> 「已定」只收录仓库 README / agent-skills 规则里机主已经写明的约定，以及目录里已经存在的形态。不是一次新的【框架讨论】。未写进那些文件的运行时/库一律放「待商量」。

------

## 1. 技术选型

| 技术栈（解决什么） | 已定（用户已同意） | 待商量 |
| --- | --- | --- |
| 备份载体 | Git + GitHub 私仓 `RedOctupus/ai-agent-config-live` |  |
| 技能文档格式 | 各技能目录内 `SKILL.md`（及可选 scripts/templates） |  |
| Cursor 技能落点 | 仓库 `materials/agent-skills/cursor/` ← 本机 `~/.cursor/skills`（只推） | 本仓是否再建 `.cursor/skills/` 项目技能（当前没有） |
| Claude 技能落点 | 仓库 `materials/agent-skills/claude/` |  |
| 可移植技能 | `materials/agent-skills/portable/` |  |
| Hermes 技能落点 | 仓库 `materials/skills/<category>/` |  |
| 同步/恢复 | `scaffold/scripts/` 下 sync-skills / sync-memory / restore / auto-sync | 是否在笔记本改用 PowerShell 等价脚本（现有为 sh） |
| 本仓目录分层 | `scaffold/` 脚手架；`memory/` 记忆；`materials/` 本地物料 |  |
| 应用运行时 | 无（本仓不是服务） | 不要默认加 Docker / DB / Web 框架 |
| Kit 可选源码地图接口 | Kit 仍是 Skill；用户明确启用时，AOCI 作为**目标工作区的项目级 stdio MCP**，与单人/多人骨架正交。此为用户批准的 Kit 接口，不是全仓默认安装 | AOCI rc18 只在隔离试验使用；任何正式项目的版本、许可、宿主与安装路径仍逐项确认 |

```text
不用什么：不把本仓做成可部署应用；不备份 Cursor 内置技能
关键取舍（用户已认可）：远端是备份不是本机权威；冲突偏台式机；三层目录分开存放
```

## 2. 能力模块

| 模块 | 职责 | 依赖谁 |
| --- | --- | --- |
| `scaffold/scripts/` | 同步、灾难恢复、kit 体量门闸 | git / 本机路径 |
| `memory/kit/` | 本仓 project-memory-kit 交接 | kit 模板（其它项目默认仍是 docs/memory/） |
| `memory/hermes/` | Hermes 长期记忆导出 | `~/.hermes/memories/` |
| `materials/hermes/` | 脱敏后的 Hermes 配置与 env 模板 | 本机 `~/.hermes/` |
| `materials/cursor-user-rules/` | 机主 Cursor 账号 User Rules 的可复用快照，供其他 Agent 借鉴 | 账号云端 User Rules；不回写、不注入本仓 |
| `materials/skills/` | Hermes 技能全量备份 + `manifest.md` | Hermes skills 目录 |
| `materials/agent-skills/` | 按运行时分类的个人技能备份 | Cursor / Claude / 可移植约定 |
| `project-memory-kit` 工作区门闸 | 单人 clone 即工作区；多人读人类确认的集成分支，用 `scripts/kit-workspace.py` 只读准入/显式创建 worktree；AOCI 状态只在负责 MEMORY 槽位 | Git 状态与 Kit 入口；不代理 AOCI 命令状态机 |
| `experiments/aoci-memory-kit/` | 隔离 SSSS 快照、三宿主与两分支→集成试验，原 SSSS 不作写入对象 | 忽略的 fixture/二进制；不向现有项目配置 MCP |
| `business-context-first-agent-design` | 业务域 → 生命周期 → 角色任务 → 上下文 → Agent 业务结果 → 原子能力 → Agent 协作契约 → 能力模块 → 角色视图 → 跨域回流的设计门闸 | `project-memory-kit` 路由 + 可选 `BUSINESS-CONTEXT.md` 模板 |
| `materials/tools/` | 本机 CLI/Agent 工具清单 | 人工维护 catalog |
| `materials/tools/aoci/` + `scaffold/scripts/install-memory-tools.py` | 已验证的官方 Windows AMD64 包与标准库安装器；三宿主 Kit、本机 AOCI、目标工作区 MCP 分开显式安装/配置，旧资产备份 | 本轮用户授权；仓内 ZIP/manifest/notices，不新增 Python 依赖 |
| `materials/plans/` | 历史计划 | 无运行时依赖 |
| `materials/_local/` | 本机临时物料（不入库） | `.gitignore` |

## 3. 分层约定

```text
允许：只增备份文件、记忆文档、清单；改技能正文时同步对应备份夹

禁止：
- Agent 未经明示把远端技能安装到本机
- 把密钥写入仓内任何文件
- 把 memory/hermes/ 与 memory/kit/ 混成一份
```

## 2026-10-07 用户批准的 Cursor 控制器资产

新增 `materials/agent-skills/codex/cursor-cli-controller/` 单源码目录和 `materials/tools/cursor-controller/` 介绍/manifest。薄 Skill 负责调用端决策；Python 标准库/SQLite 负责本地任务与独立审计；官方 MCP SDK 2.3.0 只在安装后的私有环境运行；Windows 宿主 Job 下使用当前用户最低权限的一次性隐藏 Scheduler worker。

这是用户明确批准的可安装工具资产，不把备份仓改成常驻服务，不增加仓库全局运行依赖，也不改 Kit/AOCI 双权威副本。安装与注册使用 `scaffold/scripts/install-cursor-controller.py`，默认预览；角色/接口契约见该 Skill references。

## 4. 骨架一句话（与 MEMORY 第 2 节「项目框架」同一句）

```text
无应用运行时；三层目录 + Markdown 技能树 + shell/Python 管理脚本 + GitHub 私仓。
```

## 移动端测评包

[便携入口](../../materials/agent-skills/portable/evaluate-mobile-schemes/README.md)用 Python 标准库核对清单，分开管理工具与执行技能。新建的工作区自带 SOP 选择器，不依赖配置仓的 Git 标签或原机技能。
