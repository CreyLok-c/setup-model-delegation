# Codex

## 模型与角色

优先从当前 Codex 客户端的模型选择器或已接入的 app-server `model/list` 取得模型。CLI 提供 `codex debug models` 时可读取其模型目录。对自定义端点，只选当前父会话有效 provider 确认支持的模型。`model/list` 若包含通用模型清单，继续核对当前端点可用性。输入的 `id` 填该端点接受的模型 ID，档位使用该模型所公布的枚举。 [Codex app-server](https://developers.openai.com/codex/app-server)

已核对 Codex CLI 0.179.0 的发现规则。`$CODEX_HOME/agents/*.toml` 和可信项目的 `.codex/agents/*.toml` 可自动注册。配置工具生成 `name`、`description`、`developer_instructions`、`model` 和可用的 `model_reasoning_effort`。子代理沿用父会话的供应商、沙箱与审批策略。架构与探索的只读职责在角色指令中声明。如果任务需要强制只读，在调用时使用宿主实际支持的只读权限。对较旧版本先核对文件发现与可用的派发工具。 [角色发现实现](https://github.com/openai/codex/blob/rust-v0.179.0/codex-rs/agent-roles/src/discovery.rs) · [角色权限测试](https://github.com/openai/codex/blob/rust-v0.179.0/codex-rs/core/src/agent/role_tests.rs#L432)

## 常驻规则与检验

用户级更新 `$CODEX_HOME/AGENTS.md`，默认目录是 `~/.codex`。项目级更新项目根的 `AGENTS.md`。目录中已有非空的 `AGENTS.override.md` 时更新其托管区，保持现有优先级。检查路径上更具体的规则、显式 `[agents.<name>]`、项目可信状态及宿主加载的文档大小限制。 [Codex AGENTS.md 指南](https://developers.openai.com/codex/guides/agents-md)

在新会话确认可按配置的角色名派发任务。检查模型请求元数据采用的是当前父会话供应商中的指定模型，并检查项目规则生效情况。
