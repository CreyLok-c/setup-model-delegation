# ZCode

## 模型与角色

使用模型目录工具 `ListModels` 获取可用模型、`[current]` 和各模型的推理档位。若工具延迟加载，使用当前会话的工具搜索加载。目录里的 `providerId/modelId` 是本机已安装 Pstack 用于生成模型预设的格式。如果当前客户端导出的子代理 frontmatter 使用不同的精确引用，可在模型行添加 `"binding"`，值使用导出的 `model` 字段。目录缺失时以 **设置 → 模型** 和 **设置 → 子智能体** 的实际选项为准。官方子代理文档也展示了工具与推理档位配置。 [ZCode 子代理](https://zcode.z.ai/cn/docs/subagents)

用户级写入 `~/.zcode/agents/*.md` 和 `~/.zcode/AGENTS.md`。项目级写入 `<项目>/.zcode/agents/*.md` 和 `<项目>/AGENTS.md`。本技能使用独立名称，检查 **设置 → 子智能体** 及工作区是否有同名覆盖。`thoughtLevel` 只为目录确认的档位生成。

配置工具为架构角色开启 `Read`。勘察角色开启 `Read` 与 `Bash`，用只读搜索命令 `rg --files`、`rg -n` 或 `git ls-files`。ZCode 的 `Bash` 有写入能力，此处只读由角色规则和当前授权约束。在必须隔离写入的场景，先核对实际客户端有没有可用的只读搜索工具或只读沙箱。实现角色开启 `Read`、`Edit`、`Write` 与 `Bash`，遵守正常权限检查。

## 检验

开启新会话或执行 `/reload` 后，查看 **设置 → 子智能体** 和会话暴露的角色。用 `Agent` 的 `subagent_type` 派发 `delegation-scout`、`delegation-builder` 或 `delegation-architect`。若当前计划模式仅允许内置 `Explore`，遵循该权限并说明自定义角色要在允许使用它的模式下验证。准备用量验证时优先查看宿主事件中的模型字段，或用户已授权可见的账单与请求元数据。 [ZCode 技能](https://zcode.z.ai/cn/docs/skill)
