# Claude Code

如技能菜单里未出现 `setup-model-delegation`，将完整技能目录复制到 `~/.claude/skills/`、`$CLAUDE_CONFIG_DIR/skills/` 或项目的 `.claude/skills/`，然后用 `/setup-model-delegation` 调用。 [Claude Code 技能](https://code.claude.com/docs/en/skills)

## 模型与角色

从当前会话 `/model` 的可用选项或已验证的当前供应商配置获取精确模型 ID。标准 `haiku`、`sonnet`、`opus` 等别名应按本机实际映射核对。第三方网关可能重定义别名。只提供实际可用的子代理模型，并检查有效的调用参数、托管策略和自定义角色是否会覆盖绑定。 [Claude Code 子代理](https://code.claude.com/docs/en/sub-agents)

用户级配置写 `~/.claude/agents/*.md`，或 `CLAUDE_CONFIG_DIR` 对应的目录。项目级写 `.claude/agents/*.md`。角色 frontmatter 使用 `name`、`description`、`model` 和 `tools`。配置工具为只读角色使用文件读取和搜索工具，为实现角色增加编辑、写入和自测所需的 `Bash`。角色配置沿用父会话的审批策略。

## 常驻规则

用户级在 Claude 配置目录、项目级在项目根目录更新 `AGENTS.md`。通过同一作用域内受控 `CLAUDE.md` 的 `@` 导入引用该文件。配置工具识别已存在的常见导入写法。项目里仅有 `.claude/CLAUDE.md` 时更新其中的导入段。对自定义导入链先检查实际位置，避免重复加载。

客户端已经会直接加载同一个 `AGENTS.md` 时，预览与应用都加 `--claude-native-agents`。确保该客户端版本和 **Project instructions** 模式确实会在现有 `CLAUDE.md` 下继续加载目标规则。已生成的导入段会在此模式下撤掉。托管策略限制本地指令或覆盖角色时，以实际生效结果为准。 [Claude Code 指令加载](https://code.claude.com/docs/en/memory)

## 检验

新会话通过 `/agents` 核对角色，通过 `/memory` 核对规则入口，再委派一个只读小任务。优先采用客户端提供的运行记录核对模型与角色权限。
