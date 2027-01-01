# setup-model-delegation

`setup-model-delegation` 是一个编码助手技能（Agent Skill）：它读取当前客户端实际可用的模型，为架构设计、只读调查和实现角色绑定模型，Codex 还会生成独立的测试角色，并把派发与验收规则写入宿主会加载的指令文件。**主会话始终保留用户当前选择的模型**；工具不会修改主会话，`current` 只用于核对和显示。主会话负责定目标、判断影响范围、确定验收条件和最终裁决。

技能入口见 [SKILL.md](SKILL.md)，配置工具见 [scripts/configure.py](scripts/configure.py)。

## 模型分工

**Codex 有独立的分工规则。** 主会话负责决策和验收，默认把调查交给 Scout，代码改动交给 Builder。测试用例、验证和复测全部交给独立的 `delegation-tester`。简单问答和位置已知的小改动可直接处理。下表中关于自测和按收益派单的说明适用于其他宿主。详见 [Codex 配置和验收](references/codex.md)。

| 角色 | 模型选择 | 职责与边界 |
| --- | --- | --- |
| 主会话 | 用户在当前会话选中的模型，保持自选 | 明确目标、判断影响范围、定验收条件、最终裁决；在现有权限内默认直接读、搜、改、测和执行命令，按收益决定是否委派；不绑定到下面任一角色 |
| `delegation-architect` | 有明确架构能力依据的模型，可为空 | 适合确有架构取舍、跨模块兼容、迁移或回滚的方案和验收条件，只读；当前主会话已使用同一架构模型，或 `architect` 设为 `null` 时由主会话负责 |
| `delegation-scout` | 低成本、支持读取和搜索的模型 | 适合独立的代码调查：定位文件、行号、调用关系和影响范围，只读，并列出仍待确认的事实 |
| `delegation-builder` | 低成本、能读写和自测的模型，可与 scout 共用 | 适合可独立交付的实现、补测试、自测和针对性返工，报告改动文件、命令、结果与卡点 |

其他宿主的主会话不按固定流程先派 scout 或 builder，而是在现有权限内默认直接推进，按收益决定是否委派：能独立交付且节省的时间、上下文、模型成本或带来的质量提升明显超过交接、等待与复核开销时主动委派，收益明确可直接派，收益未明则直接推进，随新信息重评，也可只委派部分工作。用户明确指定的做法优先遵循；动作类型、复杂度、文件数量或一次失败等都不单独构成触发条件，不设白名单或硬阈值。

### 派出后，主会话还做什么

按问题和交付物分工。派单写清由谁解决哪个问题、可改范围、必须保留的行为和验收方式。子代理不再派发。并行任务可以读同一份契约，但不能写同一范围。

例如，合并冲突时让 Scout 只读判断新版后端是否保留旧版自评和复测能力，并给出缺口和文件依据。主会话保留数据库迁移、前端冲突和最终合并决策。

| 主会话准备做的事 | 如何处理 |
| --- | --- |
| 在隔离库验证不依赖后端调查的迁移 | 继续。即使 Scout 立刻交付，迁移也必须验证。 |
| 对照接口字段处理页面展示 | 可以读取共享契约。若字段要等后端方案确定，先停下依赖这部分的改动。 |
| 换一组关键词查后端是否已经支持自评 | 等 Scout。换工具、换文件仍在回答同一个问题。 |
| 收到调查后实现缺失行为 | 按证据决定保留项。有新的独立交付物时，再评估是否值得派给 Builder。 |
| 已有后端自测结果，仍需确认页面刷新后显示自评 | 验证跨端行为。没有具体疑点或前提变化，不重跑整套自测。 |

没有独立工作就等通知。ZCode 自动通知时，主会话让出当前轮次。其他宿主需要显式等待时用原生阻塞等待。不轮询、不用 `sleep` 拖时间、不为填空扩展任务。部分结果返回时，只推进依赖已满足的工作。验收发现问题时，交回具体失败证据，安排一次针对性返工。

用户点名架构模型时按点名角色处理；当前主会话已使用同一架构模型，或未配置架构角色且用户未指定时，由主会话准备架构方案。点名的模型或角色不可用时报告受影响的环节。委派后已绑定角色不可用或实际路由与配置不符时，报告受影响的环节，替换角色或由主会话接手须经用户授权；正常直接执行不需要这种授权。宿主计划模式和工作区权限限制优先。

请使用宿主当前公布且已确认可用的精确模型 ID 和档位。探索通常用低档、实现用中高档、架构用高档；未确认档位时省略 `effort`，沿用宿主默认。角色无法承担任务时，应指出受影响的环节并改用用户批准的绑定。

## 安装与宿主入口

把技能装进宿主目录只让宿主发现并调用它，**不会生成子代理，也不会修改规则或模型设置**。宿主配置由技能在预览确认后写入；下表的技能目录和配置工具写入的目录是两回事。`--host-home` 只改变配置工具读写的配置根目录，不安装技能，也不改变宿主的技能搜索路径。

| 宿主（`--host`） | 用户级技能目录（技能安装） | 项目规则入口（`--project`） | 生成的用户级 / 项目级配置 |
| --- | --- | --- | --- |
| ZCode（`zcode`） | `~/.agents/skills/setup-model-delegation` 或 `~/.zcode/skills/setup-model-delegation` | `<项目>/AGENTS.md` | 用户 `~/.zcode/agents/*.md`，项目 `<项目>/.zcode/agents/*.md` |
| Claude Code（`claude-code`） | `~/.claude/skills/setup-model-delegation` 或 `$CLAUDE_CONFIG_DIR/skills/setup-model-delegation` | `<项目>/AGENTS.md`，由根 `CLAUDE.md`（仅有 `.claude/CLAUDE.md` 时用后者）中的 `@` 导入指向它 | 用户 `<Claude 配置目录>/agents/*.md`，项目 `<项目>/.claude/agents/*.md` |
| Codex（`codex`） | `~/.agents/skills/setup-model-delegation` | `<项目>/AGENTS.md`，已有非空 `AGENTS.override.md` 时使用它 | 用户 `$CODEX_HOME/agents/*.toml`（默认 `~/.codex/agents/*.toml`），项目 `<项目>/.codex/agents/*.toml` |
| OpenCode（`opencode`） | `~/.config/opencode/skills/setup-model-delegation`，也兼容 `~/.agents/skills/setup-model-delegation` | `<项目>/AGENTS.md`，或经 `--rules <作用域内绝对路径>` 指定 | 用户 `~/.config/opencode/agents/*.md`（随 `$XDG_CONFIG_HOME`），项目 `<项目>/.opencode/agents/*.md` |

用户级规则写入对应配置目录：ZCode 为 `~/.zcode/AGENTS.md`；Claude Code 为 `<Claude 配置目录>/AGENTS.md`，由同目录 `CLAUDE.md` 导入；Codex 为 `$CODEX_HOME/AGENTS.md`（默认 `~/.codex/AGENTS.md`，已有非空 `AGENTS.override.md` 则更新它）；OpenCode 为 `~/.config/opencode/AGENTS.md`（随 `$XDG_CONFIG_HOME` 或经 `--rules` 指定）。

Claude Code 若已确认当前版本会直接加载同一个 `AGENTS.md` 且不会遮蔽旧规则，可在预览和应用时加 `--claude-native-agents`，工具将不添加并撤掉自己生成的导入。OpenCode 未传 `--rules`、目标 `AGENTS.md` 尚不存在而兼容入口 `CLAUDE.md` 非空（项目级为项目根的 `CLAUDE.md`，用户级为 `~/.claude/CLAUDE.md`）时，会为防遮蔽而报错；先核实实际加载方式，再指定经确认的 `--rules`。

各宿主差异和限制见 [references/](references/)：[ZCode](references/zcode.md)、[Claude Code](references/claude-code.md)、[Codex](references/codex.md)、[OpenCode](references/opencode.md)、[其他客户端](references/other-hosts.md)。协作规则模板见 [assets/agents-block.md](assets/agents-block.md)。

## 手动安装

克隆仓库后，把 `SKILL.md`、`assets/`、`references/` 和 `scripts/` 复制到名为 `setup-model-delegation` 的技能目录。

以下 Bash 命令以 Claude Code 用户级安装为例。使用其他客户端时，将目标路径换成上表中的对应目录。

```bash
git clone https://github.com/CreyLok-c/setup-model-delegation.git
mkdir -p "$HOME/.claude/skills/setup-model-delegation"
cp -R setup-model-delegation/SKILL.md \
  setup-model-delegation/assets \
  setup-model-delegation/references \
  setup-model-delegation/scripts \
  "$HOME/.claude/skills/setup-model-delegation/"
```

Windows PowerShell：

```powershell
git clone https://github.com/CreyLok-c/setup-model-delegation.git
$dest = Join-Path $HOME ".claude/skills/setup-model-delegation"
New-Item -ItemType Directory -Force -Path $dest | Out-Null
Copy-Item -Force "setup-model-delegation/SKILL.md" $dest
Copy-Item -Recurse -Force "setup-model-delegation/assets" $dest
Copy-Item -Recurse -Force "setup-model-delegation/references" $dest
Copy-Item -Recurse -Force "setup-model-delegation/scripts" $dest
```

## 调用与验证

- Claude Code 使用 `/setup-model-delegation`。Codex 可在提示里写 `$setup-model-delegation`，或通过 `/skills` 选择。也可以直接说“使用 setup-model-delegation 技能，先检查当前客户端可用的模型并预览分工”。
- 用户级、项目级或插件里可能同时存在同名技能。更新后，从宿主的技能列表核对所选副本的路径。
- 写入或更新后，重进会话（或按宿主支持的刷新方式）再验证：确认角色已注册、规则已加载。显式点名路由检查直接点名角色或调用已验证入口，核对实际子代理模型、权限和返回结果，需要时可先用只读小任务再跑一个小改动；自然任务行为验证不点名角色，给主会话普通任务观察是否按收益委派。可复用的例子：普通轻量任务（如单文件小改动、已知位置的小修正）应零派发；独立调查（如跨模块调用链梳理）、可独立交付的实现或独立复核，收益明显时值得派发。
- 用宿主调用记录或可信请求元数据判断真实路由；子代理自述和配置文件只分别说明自述内容与配置值。
- 用[行为验收用例](references/behavior.md)分别检查无独立工作、可并行、部分交付和按证据验收。配置文件写入正确不代表真实会话已经按规则执行。

### 复盘指定的 ZCode 会话

在仓库根目录运行以下命令，把 `SESSION_ID` 换成要检查的本机会话 ID。只做复盘不需要配置模型。

```bash
python -I -B -X utf8 scripts/audit_delegation.py --session SESSION_ID
```

按派单和交付通知定位主会话活动。相同路径和重复命令仅供复核，不能单独证明重复劳动。工具不常驻，不参与日常派发。数据来源与限制见 [ZCode 只读复盘](references/zcode.md#只读复盘)。

## 预览与写入

配置工具要求 Python 3.11 或更高版本，只使用标准库，没有第三方依赖。在仓库根目录运行；[examples/models.json](examples/models.json) 只使用公开占位模型 ID 与档位，可直接用于隔离预览，真实应用前须把 `current`、`models` 和 `roles` 中的 ID、档位换成当前宿主确认可用的值。`current` 可省略，若提供则必须出现在 `models` 中；`effort` 必须出现在对应模型的 `levels` 中。

以下干跑使用临时项目目录，不读取或写入真实客户端配置，也不写入仓库。Bash：

```bash
tmp="$(mktemp -d)"
python -I -B -X utf8 scripts/configure.py --host claude-code --project "$tmp" --diff < examples/models.json
```

Windows PowerShell：

```powershell
$tmp = Join-Path ([System.IO.Path]::GetTempPath()) ("setup-model-delegation-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $tmp | Out-Null
Get-Content -Raw -Encoding UTF8 examples/models.json | python -I -B -X utf8 scripts/configure.py --host claude-code --project "$tmp" --diff
```

`--host` 可取 `zcode`、`claude-code`、`codex`、`opencode`。主要参数：

- `--diff`：打印变更和 unified diff；不加 `--apply` 时始终只预览。
- `--apply`：确认预览无冲突后写入；把预览命令中的 `--diff` 换成 `--apply`（或同时传 `--diff --apply`）即可。
- `--project <绝对路径>`：选择已存在的项目目录，切换为项目级配置。
- `--host-home <绝对路径>`：用户级配置改用自定义宿主配置根目录（直接指向 `.zcode`、`.claude`、`.codex` 或 `opencode` 这一层，不是其父目录）。默认按 `CLAUDE_CONFIG_DIR`、`CODEX_HOME`、`XDG_CONFIG_HOME/opencode` 或 `~` 推导。
- `--claude-native-agents` 仅用于 Claude Code；`--rules <绝对路径>` 仅用于 OpenCode，须是当前作用域内的 `.md` 文件且位于角色目录之外。

### Codex 补充

[Codex 示例](examples/codex.json) 单独指定了 `roles.tester`。使用原三角色输入时，默认复用 Builder 的模型和档位生成独立 Tester。模型和档位都是占位值，应用前应按当前客户端的可用清单替换。只有 Codex 接受这个额外角色。

在 PowerShell 中可以先查看生成的规则和角色差异。

```powershell
Get-Content -Raw -Encoding UTF8 examples/codex.json | python -I -B -X utf8 scripts/configure.py --host codex --diff
```

主会话在派单前把任务名、范围和交付标准写进简短的进度说明。子代理在正文不可读时只使用能明确匹配的交接，直接用最终答复报告证据、限制和异常。主会话要说明失败的标准检查及替代检查的实际覆盖范围。规则分别见 [协作](assets/codex-rules.md)、[测试](assets/codex-testing.md) 和 [交接](assets/codex-handoff.md)。

### OpenCode 补充

OpenCode 的角色 `model` 使用 `provider/model`（[references/opencode.md](references/opencode.md)）。**OpenCode 的 `effort` 不写出**，`effort` 只会生成到 ZCode 的 `thoughtLevel` 和 Codex 的 `model_reasoning_effort`，Claude Code 与 OpenCode 均不生成；真实 OpenCode 配置可省略 `effort`。需要固定 OpenCode 变体时，在模型行提供经当前版本确认完整引用的 `binding`，例如：

```json
{"id": "provider/coding-model", "levels": ["low", "high"], "binding": "provider/coding-model#confirmed-variant"}
```

把 `confirmed-variant` 换成实际确认的变体；角色仍引用模型行的 `id`，工具写出 `binding`。OpenCode 的合并配置不由配置工具解析，脚本也不会像另外三个宿主那样扫描其他文件中的同名角色；**合并后的同名 JSON 或 Markdown 角色要靠宿主或人工检查**，避免应用后被其他定义覆盖（[references/opencode.md](references/opencode.md)）。

## 写入边界、备份与冲突

- 工具只维护自己生成的 `delegation-*` 角色文件、规则文件的 `rules` 托管区、Codex 的 `codex-testing` 托管区，以及 Claude Code `CLAUDE.md` 的 `import` 托管区。每次 `--apply` 都会重新计算变更，在锁内复核文件内容，然后用临时文件替换目标文件。配置已一致时跳过写入。
- **备份清单**：每次 `--apply` 产生实际变更时，先在系统临时目录创建 `setup-model-delegation-*` 目录，内含 `manifest.json` 和 `1.bak` 等原文件副本（原本不存在的文件在清单中 `backup` 为 `null`），输出会打印备份目录路径。写入失败时会尝试撤回本次已写入的文件，无法撤回的路径会列出，恢复以该备份目录和清单为准。
- **现有自建角色冲突**：ZCode、Claude Code、Codex 会扫描角色目录（含子目录）中的同名角色，并核对目标文件是否带有 `# 由 setup-model-delegation 生成` 标记；发现同名自建角色或归属未确认的文件时报错，不会覆盖。Codex 还会检查同作用域 `config.toml` 中的显式 `[agents.<name>]`。请先重命名、移走或人工处理冲突。规则文件中的托管区标记只有一端、重复、顺序错误或代码围栏未闭合时也会报错。OpenCode 只核对直接目标文件的归属，合并角色的检查见上节。
- **同一模型需显式认可**：让同一个模型承担全部角色前，先取得用户明确同意。若 `models` 只有一个模型，用户接受后必须在输入中加 `"allow_same_model": true`，否则工具报错；若清单有多个模型但角色实际都选了同一个，脚本不会自动检查，仍应先征得用户认可。

## 跨宿主权限差异

| 宿主 | 只读角色与写入能力 | 档位与继承 |
| --- | --- | --- |
| ZCode | 架构 `Read`；scout `Read`、`Bash`；builder `Read`、`Edit`、`Write`、`Bash`。`Bash` 本可写入，scout 只读依赖角色指令和当前授权约束。 | `effort` 写入 `thoughtLevel`；builder 遵守正常权限检查。 |
| Claude Code | 架构与 scout 使用 `Read`、`Glob`、`Grep`；builder 另加 `Edit`、`Write`、`Bash`。 | 不输出 `effort`；角色沿用父会话审批策略，托管策略或自定义设置可能覆盖绑定。 |
| Codex | 架构与 scout 的只读约束只写在 `developer_instructions` 中；没有工具白名单。 | `effort` 写入 `model_reasoning_effort`；沿用父会话供应商、沙箱和审批策略，需要强制只读时在调用时使用宿主支持的只读权限。适配按已核对的 CLI 0.179.0 发现规则，较旧版本先核对角色发现与派发能力。 |
| OpenCode | 架构与 scout 设置 `permission.edit: deny`、`permission.bash: deny`；所有角色均 `permission.task: deny`；builder 继承客户端权限且禁止再次派发。 | 不输出 `effort`；固定变体用经确认的 `binding`。 |

所有生成的角色指令都要求不再派发子代理。委派后已绑定角色不可用或实际路由与配置不符时，报告受影响的环节；替换角色或由主会话接手须经用户授权，正常直接执行不需要这种授权。宿主的计划模式和工作区权限限制优先。

## 维护

在仓库根目录运行测试：

```bash
python -I -B -X utf8 -m unittest discover -s tests -v
```

GitHub Actions 在 Windows 和 Linux 上分别用 Python 3.11 和 3.14 运行同一组测试。[CI 工作流](.github/workflows/ci.yml) · [回归测试](tests/test_configure_cli.py)

在仓库中维护技能。修改宿主适配时，同步更新对应的参考文档和回归测试。本机需要试用新版本时，将仓库中的技能文件复制到已确认生效的技能目录，再刷新客户端。[手动安装](#手动安装)
