# OpenCode

## 模型与角色

交互会话可用 `/models` 查看模型。CLI 的 `opencode models` 可列出接入的 provider 和模型，必要时仅检查目标 provider。确认已配置授权且模型具备该角色需要的工具调用能力。`id` 使用 `provider/model`。要固定变体时，把经过当前版本确认完整引用的 `provider/model#variant` 放进模型行 `binding` 字段。 [OpenCode CLI](https://opencode.ai/docs/cli/) · [OpenCode Agents](https://opencode.ai/docs/agents/)

用户级写入 `$XDG_CONFIG_HOME/opencode/agents/*.md`，默认是 `~/.config/opencode/agents/`。项目级写入 `.opencode/agents/*.md`。若运行环境更改了角色目录，先核对实际配置，然后对工具显式指定 `--host-home`。角色使用 `mode: subagent`，架构与探索以 `permission` 限制写入和执行，构建角色继承客户端权限并禁止再次派发子任务。先检查 OpenCode 合并后的配置有没有同名 JSON 或 Markdown 角色。 [OpenCode 权限](https://opencode.ai/docs/permissions/)

## 常驻规则与检验

用户级规则的常规入口是 `~/.config/opencode/AGENTS.md`，项目级使用项目根的 `AGENTS.md`。如果当前依靠 `CLAUDE.md` 的兼容入口，先确认新增 `AGENTS.md` 是否会使原文件失效。被遮蔽的规则应继续通过已确认的 `instructions` 入口加载，或先保留预览结果。自定义配置或 `XDG_CONFIG_HOME` 下的规则在目标版本中核实后再应用。已有其他生效的 Markdown 规则路径时，显式传 `--rules <作用域内的绝对路径>`。如果已验证旧规则通过 `instructions` 继续加载，也可用 `--rules` 指定拟创建的 `AGENTS.md`。 [OpenCode Rules](https://opencode.ai/docs/rules/)

在新会话核对角色可通过 `@delegation-scout` 等方式调用。用只读任务核对模型和授权，再跑本地小改动。记录实际请求模型与配置值是否一致。
