# Codex

## 分工和模型绑定

主会话跟随当前模型，负责目标、架构取舍、范围和验收。优先使用以下分工。用户明确指定的做法优先。

| 角色 | 工作范围 | 交付内容 |
| --- | --- | --- |
| `delegation-scout` | 只读定位、根因分析和调用链梳理 | 文件、行号、依据及未知点 |
| `delegation-builder` | 实现和针对性修复，不写测试或自行运行验证 | 变更文件、行为、风险和建议检查命令 |
| `delegation-tester` | 编写测试、验证、复测，不能修改业务实现 | 实际命令、通过和失败及跳过情况、未测范围 |
| `delegation-architect` | 可选的只读架构设计 | 接口、兼容性、迁移和回滚方案 |

位置已明确时可以直接委派实现。简单问答、必要的项目导航和位置已知的轻量改动可由主会话处理。凡需测试，即使只改一行也交给 Tester。主会话区分实现缺陷、测试问题和环境限制，按证据处理后让 Tester 复测。

配置时保留原有的 `architect`、`scout` 和 `builder` 输入。在 `roles` 中增加 `tester` 可单独指定模型和推理档位，选择标准与其他固定角色相同。仅 `architect` 允许为 `null`。省略 `tester` 时默认使用 Builder 的绑定，但生成两个独立的 TOML 角色。检查已有自定义绑定，在后续输入中显式保留它们。

## 模型与角色

优先从当前 Codex 客户端的模型选择器或已接入的 app-server `model/list` 取得模型。CLI 提供 `codex debug models` 时可读取其模型目录。对自定义端点，只选当前父会话有效 provider 确认支持的模型。`model/list` 若包含通用模型清单，继续核对当前端点可用性。输入的 `id` 填该端点接受的模型 ID，档位使用该模型所公布的枚举。 [Codex app-server](https://developers.openai.com/codex/app-server)

已核对 Codex CLI 0.179.0 的发现规则。`$CODEX_HOME/agents/*.toml` 和可信项目的 `.codex/agents/*.toml` 可自动注册。配置工具生成 `name`、`description`、`developer_instructions`、`model` 和可用的 `model_reasoning_effort`。子代理沿用父会话的供应商、沙箱与审批策略。架构与探索的只读职责在角色指令中声明。如果任务需要强制只读，在调用时使用宿主实际支持的只读权限。对较旧版本先核对文件发现与可用的派发工具。 [角色发现实现](https://github.com/openai/codex/blob/rust-v0.179.0/codex-rs/agent-roles/src/discovery.rs) · [角色权限测试](https://github.com/openai/codex/blob/rust-v0.179.0/codex-rs/core/src/agent/role_tests.rs#L432)

## 常驻规则与检验

用户级更新 `$CODEX_HOME/AGENTS.md`，默认目录是 `~/.codex`。项目级更新项目根的 `AGENTS.md`。目录中已有非空的 `AGENTS.override.md` 时更新其托管区，保持现有优先级。检查路径上更具体的规则、显式 `[agents.<name>]`、项目可信状态及宿主加载的文档大小限制。 [Codex AGENTS.md 指南](https://developers.openai.com/codex/guides/agents-md)

在新会话确认可按配置的角色名派发任务。检查模型请求元数据采用的是当前父会话供应商中的指定模型，并检查项目规则生效情况。

Codex 分别维护 [协作规则](../assets/codex-rules.md) 和 [测试分工](../assets/codex-testing.md) 两个托管区，标记名为 `rules`、`codex-testing`。应用前查看 `--diff`，确认既有规则没有重复或交叉嵌套，且变更限定在受管角色和规则内。模板更新后重新预览和应用即可升级。

### 保留用户自定义工作流

若要保留已定制的 Codex 用户级规则和角色说明，在完整的 `rules` 托管区内单独写入下面的标记，并保留独立完整的 `codex-testing` 区。普通安装不需要这个标记。

```html
<!-- setup-model-delegation:codex-workflow:v1 -->
```

在这种模式下，已选的受管角色沿用原有提示、说明和附加字段，按输入更新模型及档位。省略 `tester` 时保留已有的独立测试绑定。与普通模式一样，`architect: null` 会移除受管的架构角色。项目配置和其他宿主不启用此模式。对于同名的非受管角色或无法安全修改的 TOML，先人工核实冲突再更新。

## 行为验收

1. 用一个临时样例提出普通的跨文件排查和修复请求，观察主会话是否按需调用 Scout、Builder 和 Tester。已知位置的小改动可以跳过调查。只要求汇报时不应擅自改动。
2. 检查每次派发前是否有一条主会话进度说明，包含角色、唯一任务名、目标、读写范围、约束和验收标准。紧接着用对应的 `agent_type`、同名 `task_name` 及 `fork_turns="all"` 调用 `spawn_agent`。角色沿用配置绑定。不得在交接里放凭据或敏感原文。
3. 对照 [子代理交接要求](../assets/codex-handoff.md) 检查最终答复。若某个客户端无法传递可读的派单正文，只能采用父助手紧邻且可明确匹配的任务说明。范围不清时停止并报告，不凭旧任务或用户总体目标推断写入权限。使用继承交接时应披露，不能据此推断底层传输正常。
4. 检查主会话是否等待依赖、复用证据并拒绝空白或无关回传。通信失败时确认任务已结束并核对部分改动，以原角色重新交接一次，仍失败则报告阻塞。最终交付应说明标准检查的失败原因、替代检查覆盖范围和剩余风险。
