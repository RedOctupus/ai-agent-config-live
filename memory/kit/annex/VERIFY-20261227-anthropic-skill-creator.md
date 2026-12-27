# Anthropic Skill Creator 安装核验

2026-12-27 · [固定版本](https://github.com/anthropics/skills/tree/719bc4d770751e89b8937629f83a2f87bcdef070/skills/skill-creator) · [备份目录](../../../materials/agent-skills/codex/anthropic-skill-creator/)

- 对照上游逐个核对 18 个文件的 Git 对象并恢复执行权限。只有 `SKILL.md` 改了注册名、触发描述和 Codex 运行说明。保留 Apache 2.0 许可证。
- Codex 重新扫描后，用户级 `anthropic-skill-creator` 和系统级 `skill-creator` 均已启用。两个版本的校验脚本均通过。
- Python 3.14 和 PyYAML 6.0.5 独立环境下，用两条模拟运行生成 JSON、Markdown 和静态 HTML。断言报告包含两份输出、原题和评分，确认新旧版本差值方向。打包后校验 18 个文件。模拟数据仅用于验证工具。
- 汇总脚本要求每个配置下有 `run-1/` 等子目录。把 `eval_metadata.json` 放到每个运行目录可让报告显示题目原文。详见技能入口。
- 未运行 Claude Code 触发测试和描述优化。本机检查 `claude --version` 时进程以 137 退出。虚拟环境、测试输出和本机设置均不随仓库备份。
