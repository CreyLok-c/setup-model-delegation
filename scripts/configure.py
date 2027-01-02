import argparse
import difflib
import json
import os
import re
import stat
import sys
import tempfile
import tomllib
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path


SKILL = "setup-model-delegation"
OWNER = f"# 由 {SKILL} 生成"
CODEX_WORKFLOW_MARKER = "<!-- setup-model-delegation:codex-workflow:v1 -->"
ASSETS = Path(__file__).resolve().parents[1] / "assets"
ROLES = {
    "architect": (
        "为复杂架构和重构提出实施方案。只做设计。",
        "依据交接证据核对必要材料，给出推荐方案、接口契约、迁移顺序、兼容和回滚要求，以及验收条件。区分已知事实和假设。只读检查，本轮不修改文件。",
    ),
    "scout": (
        "只读定位代码、调用关系和影响范围。",
        "按任务范围读取和搜索代码。仅执行只读命令，例如 rg --files、rg -n 或 git ls-files。禁止写入文件或执行会修改工作区的命令。返回文件和行号、相关行为、调用关系及待确认点。",
    ),
    "builder": (
        "实现已明确的代码和测试改动，并运行自测。",
        "只修改任务指定范围，保留约定的行为及用户已有改动。按交接要求实现和补测试，运行验收命令。报告改动文件、实际执行的命令、结果和卡点。若需要改变接口或扩大范围，把决定交还主会话。",
    ),
}
CODEX_ROLES = {
    **ROLES,
    "scout": (
        "只读调查代码、调用链、根因及影响范围。",
        "只做派单限定的只读调查和定位。用文件、行号、调用关系说明结论及影响，区分证据和推断，列出未确认项。禁止写入、修改环境、执行测试或修复。",
    ),
    "builder": (
        "实现和修复业务代码，依据测试证据返工。",
        "仅修改本单授权的实现文件，遵守项目约定，保留其他人的改动。需要扩大范围、改变契约或缺少依赖时先交回主会话。不要编写或修改测试、运行测试或执行验证，均由主会话指派 delegation-tester。交付改动文件、关键行为、兼容风险和建议验证命令。根据具体失败证据返工。",
    ),
    "tester": (
        "专职编写、执行测试和复测，报告失败与验证范围。",
        "按明确的测试范围、预期和验收条件执行。优先使用项目既有测试与工具，按需覆盖正常、边界和失败路径。仅在获授权时改测试、测试数据或夹具。纯执行不改源文件，不改业务实现，不削弱断言、不跳过失败来换取通过。报告实际命令和结果、通过与失败及跳过数、关键错误、替代验证的覆盖差异和未测范围。区分功能、用例和环境问题。受阻时说明原因，复测以修复后的版本为准。",
    ),
}
HOME_DIRS = {
    "zcode": ".zcode",
    "claude-code": ".claude",
    "codex": ".codex",
    "opencode": ".config/opencode",
}
PROJECT_DIRS = {**HOME_DIRS, "opencode": ".opencode"}
HOME_VARS = {"codex": "CODEX_HOME", "claude-code": "CLAUDE_CONFIG_DIR"}
INHERITED_MODELS = {"inherit", "inherit-parent", "auto", "default"}


@dataclass(frozen=True)
class Change:
    path: Path
    before: bytes | None
    after: bytes | None


def model_id(value):
    if not isinstance(value, str) or not value or len(value) > 256:
        raise ValueError("模型 ID 必须是有效的非空字符串。")
    if any(char.isspace() or not char.isprintable() for char in value):
        raise ValueError("模型 ID 含有空白或控制字符。")
    return value


def bindings(data, host):
    if not isinstance(data, dict) or not isinstance(data.get("models"), list):
        raise ValueError("输入需要 models 数组和 roles 对象。")
    models = {}
    for entry in data["models"]:
        if not isinstance(entry, dict):
            raise ValueError("每个模型需要一个包含 id 的对象。")
        key = model_id(entry.get("id"))
        levels = entry.get("levels", [])
        if key in models or not isinstance(levels, list) or any(
            not isinstance(level, str) or not re.fullmatch(r"[a-z][a-z0-9_-]*", level)
            for level in levels
        ):
            raise ValueError(f"模型目录中的 {key} 重复或档位格式有误。")
        models[key] = (model_id(entry.get("binding", key)), levels)
    current = data.get("current")
    if current is not None and model_id(current) not in models:
        raise ValueError("current 须来自本次已确认可用的模型目录。")
    if not models:
        raise ValueError("模型目录为空。请确认当前客户端可用的模型。")
    if len(models) == 1 and data.get("allow_same_model") is not True:
        raise ValueError("只有一个可用模型。接受同模型协作后可设置 allow_same_model。")
    selected = data.get("roles")
    allowed = CODEX_ROLES if host == "codex" else ROLES
    if not isinstance(selected, dict) or not ROLES.keys() <= selected.keys() <= allowed.keys():
        if host == "codex":
            raise ValueError("roles 需要 architect、scout、builder，architect 可为 null。Codex 还可选 tester。")
        raise ValueError("roles 需要 architect、scout、builder，architect 可为 null。")
    result = {}
    for role, choice in selected.items():
        if role == "architect" and choice is None:
            continue
        if not isinstance(choice, dict):
            raise ValueError(f"{role} 缺少模型绑定。")
        key = model_id(choice.get("model"))
        if key not in models:
            raise ValueError(f"{role} 指定的 {key} 不在本次可用模型目录。")
        binding, levels = models[key]
        effort = choice.get("effort")
        if effort is not None and effort not in levels:
            raise ValueError(f"{role} 的推理档位须来自 {key} 的档位清单。")
        if binding.casefold() in INHERITED_MODELS:
            raise ValueError(f"{role} 需要固定模型 ID。")
        if host == "opencode" and not all(binding.partition("/")[::2]):
            raise ValueError(f"{role} 需要 OpenCode 的 provider/model 引用。")
        result[role] = (binding, effort)
    return current, result


def scalar(value):
    return json.dumps(value, ensure_ascii=False)


def render_agent(host, role, model, effort):
    name = f"delegation-{role}"
    if host == "codex":
        description, responsibility = CODEX_ROLES[role]
        handoff = (ASSETS / "codex-handoff.md").read_text(encoding="utf-8").strip().replace("{role}", name)
        instruction = f"{handoff}\n\n{responsibility}"
    else:
        description, instruction = ROLES[role]
    instruction = (
        f"{instruction}\n\n你是由主会话指派的子代理。遵循当前项目的约定与权限，"
        "仅完成这次委派，不再派发子代理。遇到模型、工具或权限限制时如实回报。"
    )
    fields = {"name": name, "description": description, "model": model}
    if host == "codex":
        fields["developer_instructions"] = instruction
        if effort:
            fields["model_reasoning_effort"] = effort
        return OWNER + "\n" + "".join(f"{key} = {scalar(value)}\n" for key, value in fields.items())

    if host == "zcode":
        tools = {
            "architect": ["Read"],
            "scout": ["Read", "Bash"],
            "builder": ["Read", "Edit", "Write", "Bash"],
        }
        fields.update(tools=tools[role], injectAgentsMd=True)
        if effort:
            fields["thoughtLevel"] = effort
    elif host == "claude-code":
        fields["tools"] = "Read, Glob, Grep"
        if role == "builder":
            fields["tools"] += ", Edit, Write, Bash"
    else:
        fields.pop("name")
        fields["mode"] = "subagent"
        fields["permission"] = {"task": "deny"}
        if role != "builder":
            fields["permission"].update(edit="deny", bash="deny")

    header = "".join(f"{key}: {scalar(value)}\n" for key, value in fields.items())
    return f"---\n{OWNER}\n{header}---\n\n{instruction}\n"


def existing_file(path):
    if path.is_symlink():
        raise ValueError(f"目标是符号链接 {path}。请核对真正的配置入口。")
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"目标不是普通文件 {path}。")
    content = path.read_bytes()
    content.decode("utf-8-sig")
    if b"\0" in content:
        raise ValueError(f"目标包含二进制数据 {path}。")
    return content


def ensure_scope(path, root):
    if not path.is_relative_to(root) or ".." in path.parts:
        raise ValueError(f"路径不在配置范围内 {path}。")
    for part in (path, *path.parents):
        if part.is_symlink() or getattr(part, "is_junction", lambda: False)():
            raise ValueError(f"配置路径经过链接 {part}。请指定实际目录。")
        if part == root:
            break


def active_markdown(lines):
    active = []
    fence = None
    for index, line in enumerate(lines):
        match = re.fullmatch(rb" {0,3}(`{3,}|~{3,})(.*)", line.rstrip(b"\r\n"))
        if fence is not None:
            if match and match[1][:1] == fence[:1] and len(match[1]) >= len(fence) and not match[2].strip():
                fence = None
        elif match and (match[1].startswith(b"~") or b"`" not in match[2]):
            fence = match[1]
        elif not line.startswith((b"    ", b"	")):
            active.append(index)
    return active, fence is not None


def merge_block(before, body, tag):
    begin = f"<!-- {SKILL}:{tag}:start -->".encode()
    end = f"<!-- {SKILL}:{tag}:end -->".encode()
    text = before or b""
    bom = b"\xef\xbb\xbf" if text.startswith(b"\xef\xbb\xbf") else b""
    text = text[len(bom):]
    lines = text.splitlines(keepends=True)
    active, unfinished_fence = active_markdown(lines)
    starts = [i for i in active if lines[i].strip() == begin]
    ends = [i for i in active if lines[i].strip() == end]
    eol = b"\r\n" if lines and lines[0].endswith(b"\r\n") else b"\n"
    block = b""
    if body is not None:
        block = eol.join([begin, *body.strip().encode().splitlines(), end, b""])
    if not starts and not ends:
        if not block:
            return before
        if unfinished_fence:
            raise ValueError(f"文件末尾的 Markdown 代码围栏未闭合，无法添加 {tag} 托管区。")
        gap = b""
        if text and not text.endswith(eol * 2):
            gap = eol if text.endswith(eol) else eol * 2
        return bom + text + gap + block
    if len(starts) != 1 or len(ends) != 1 or starts[0] >= ends[0]:
        raise ValueError(f"{tag} 托管区标记缺失、重复或顺序错误。")
    return bom + b"".join(lines[:starts[0]]) + block + b"".join(lines[ends[0] + 1:])


CODEX_BLOCK_TAGS = ("rules", "codex-testing")
CODEX_BINDING_LINE = re.compile(
    r"""^(?P<prefix>[ \t]*(?P<quote>['"]?)(?P<key>model|model_reasoning_effort)(?P=quote)[ \t]*=[ \t]*)"""
    r"""(?:"(?:[^"\\]|\\.)*"|'[^']*')(?P<suffix>[ \t]*(?:#.*)?)$"""
)


def codex_block_bounds(before):
    text = (before or b"").removeprefix(b"\xef\xbb\xbf")
    lines = text.splitlines(keepends=True)
    active, _ = active_markdown(lines)
    markers = []
    for index in active:
        match = re.fullmatch(
            rb"<!-- setup-model-delegation:(rules|codex-testing):(start|end) -->", lines[index].strip()
        )
        if match:
            markers.append((index, match[1].decode(), match[2].decode()))
    bounds = {}
    for tag in CODEX_BLOCK_TAGS:
        starts = [index for index, name, kind in markers if name == tag and kind == "start"]
        ends = [index for index, name, kind in markers if name == tag and kind == "end"]
        if not starts and not ends:
            bounds[tag] = None
            continue
        if len(starts) != 1 or len(ends) != 1 or starts[0] >= ends[0]:
            raise ValueError(f"{tag} 托管区标记缺失、重复或顺序错误。")
        if any(starts[0] < index < ends[0] for index, _, _ in markers):
            raise ValueError(f"{tag} 托管区存在嵌套或交叉的标记。")
        bounds[tag] = (starts[0], ends[0])
    return lines, active, bounds


def update_toml_binding(before, role, model, effort):
    """逐项替换受管角色顶层简单绑定，并用 TOML 解析结果核对其他字段。"""
    bom = b"\xef\xbb\xbf" if before.startswith(b"\xef\xbb\xbf") else b""
    content = before[len(bom):].decode("utf-8")
    name = f"delegation-{role}"
    try:
        original = tomllib.loads(content)
    except tomllib.TOMLDecodeError as error:
        raise ValueError(f"无法解析受管角色 {name} 的 TOML：{error}") from error
    if original.get("name") != name:
        raise ValueError(f"受管角色 {name} 的 name 与文件名不一致。")
    if not isinstance(original.get("developer_instructions"), str) or not original["developer_instructions"].strip():
        raise ValueError(f"受管角色 {name} 缺少有效的 developer_instructions。")

    eol = "\r\n" if "\r\n" in content else "\n"
    for key, value in (("model", model), ("model_reasoning_effort", effort)):
        if original.get(key) == value:
            continue
        expected = original.copy()
        if value is None:
            expected.pop(key)
        else:
            expected[key] = value
        lines = content.splitlines(keepends=True)
        # 说明文本或其他表中也可能出现同名赋值。只接受仅改变顶层绑定的候选。
        for trial in binding_candidates(lines, key, value, key in original, eol):
            try:
                if tomllib.loads(trial) == expected:
                    content, original = trial, expected
                    break
            except tomllib.TOMLDecodeError:
                continue
        else:
            raise ValueError(f"无法安全更新 {name} 的模型绑定，请使用顶层单行绑定。")
    return bom + content.encode("utf-8")


def binding_candidates(lines, key, value, present, eol):
    if not present:
        # 文件包含 name 和归属标记。插在首个非注释字段前，避免落入某个表。
        index = next(i for i, line in enumerate(lines) if line.strip() and not line.lstrip().startswith("#"))
        yield "".join(lines[:index] + [f"{key} = {scalar(value)}{eol}"] + lines[index:])
        return
    for index, line in enumerate(lines):
        raw = line.rstrip("\r\n")
        match = CODEX_BINDING_LINE.fullmatch(raw)
        if not match or match["key"] != key:
            continue
        suffix = match["suffix"]
        if value is None:
            replacement = suffix.lstrip() + line[len(raw):] if suffix.strip() else ""
        else:
            replacement = f"{match['prefix']}{scalar(value)}{suffix}{line[len(raw):]}"
        yield "".join(lines[:index] + [replacement] + lines[index + 1:])


def absolute_path(path):
    path = Path(path).expanduser()
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError(f"请使用不含上级跳转的绝对路径 {path}。")
    return path


def host_home(args):
    if args.host_home:
        return absolute_path(args.host_home)
    override = os.environ.get(HOME_VARS.get(args.host, ""))
    if override:
        return absolute_path(override)
    if args.host == "opencode" and os.environ.get("XDG_CONFIG_HOME"):
        return absolute_path(os.environ["XDG_CONFIG_HOME"]) / "opencode"
    return Path.home() / HOME_DIRS[args.host]


def agent_name(path, host):
    content = path.read_text(encoding="utf-8-sig")
    if host == "codex":
        try:
            return tomllib.loads(content).get("name")
        except tomllib.TOMLDecodeError:
            return None
    lines = content.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    for line in lines[1:]:
        if line.strip() == "---":
            break
        match = re.fullmatch(r"name:\s*['\"]?([a-zA-Z0-9_-]+)['\"]?\s*(?:#.*)?", line)
        if match:
            return match[1]
    return None


def agent_changes(host, folder, root, chosen, preserve=False):
    ensure_scope(folder, root)
    suffix = ".toml" if host == "codex" else ".md"
    role_names = CODEX_ROLES if host == "codex" else ROLES
    targets = {f"delegation-{role}": folder / f"delegation-{role}{suffix}" for role in role_names}
    if host != "opencode":
        for path in sorted(folder.rglob(f"*{suffix}")):
            ensure_scope(path, root)
            if path not in targets.values() and agent_name(path, host) in targets:
                raise ValueError(f"已有同名角色 {path}。请先处理重名。")
    if host == "codex":
        config = folder.parent / "config.toml"
        ensure_scope(config, root)
        before = existing_file(config)
        if before:
            try:
                explicit = tomllib.loads(before.decode("utf-8-sig")).get("agents", {})
            except tomllib.TOMLDecodeError as error:
                raise ValueError(f"无法解析 Codex 配置 {config}。") from error
            if isinstance(explicit, dict) and (conflicts := sorted(targets.keys() & explicit.keys())):
                raise ValueError(f"Codex 配置中有同名的显式角色 {', '.join(conflicts)}。")

    preserve = preserve and host == "codex"
    changes = []
    for role in role_names:
        path = targets[f"delegation-{role}"]
        ensure_scope(path, root)
        before = existing_file(path)
        if before is not None and OWNER not in before.decode("utf-8-sig").splitlines()[:2]:
            raise ValueError(f"已有同名角色 {path}，归属未确认。")
        binding = chosen.get(role)
        if role == "tester" and binding is None:
            if preserve and before is not None:
                continue
            binding = chosen["builder"]
        if binding is None:
            after = None
        elif preserve and before is not None:
            after = update_toml_binding(before, role, *binding)
        else:
            after = render_agent(host, role, *binding).encode()
        changes.append(Change(path, before, after))
    return changes


def claude_imports(root, rules, project, use_native):
    sources = [root / "CLAUDE.md"]
    if project:
        sources.append(root / ".claude" / "CLAUDE.md")
    files = {}
    unmanaged_import = False
    for path in sources:
        ensure_scope(path, root)
        before = existing_file(path)
        unowned = merge_block(before, None, "import")
        files[path] = (before, unowned)
        lines = (unowned or b"").removeprefix(b"\xef\xbb\xbf").splitlines()
        indices, _ = active_markdown(lines)
        for index in indices:
            match = re.fullmatch(r"\s*@([^\s]+)\s*", lines[index].decode("utf-8"))
            if match and (path.parent / Path(match[1]).expanduser()).resolve() == rules.resolve():
                unmanaged_import = True

    existing = [path for path, (before, unowned) in files.items() if before is not None]
    target = existing[0] if existing else sources[0]
    for path, (before, unowned) in files.items():
        if path == target and not use_native and not unmanaged_import:
            relative = Path(os.path.relpath(rules, path.parent)).as_posix()
            yield Change(path, before, merge_block(before, f"@{relative}", "import"))
        else:
            yield Change(path, before, unowned)


def plan(args, chosen):
    home = host_home(args)
    project = absolute_path(args.project) if args.project else None
    if project and not project.is_dir():
        raise ValueError(f"项目目录不存在 {project}。")
    root = project or home
    if root == Path(root.anchor):
        raise ValueError("请指定具体的项目或用户配置目录。")
    folder = project / PROJECT_DIRS[args.host] if project else home
    rules = root / "AGENTS.md"
    if args.rules:
        if args.host != "opencode":
            raise ValueError("--rules 适用于 OpenCode 的自定义规则路径。")
        rules = absolute_path(args.rules)
        if rules.suffix.lower() != ".md" or rules.is_relative_to(folder / "agents"):
            raise ValueError("--rules 需要角色目录以外的 Markdown 规则文件。")
    if args.claude_native_agents and args.host != "claude-code":
        raise ValueError("--claude-native-agents 适用于 Claude Code。")
    if args.host == "codex":
        override = root / "AGENTS.override.md"
        ensure_scope(override, root)
        if existing_file(override):
            rules = override
    ensure_scope(rules, root)
    before = existing_file(rules)
    preserve_codex = False
    if args.host == "codex":
        try:
            lines, active, bounds = codex_block_bounds(before)
        except ValueError as error:
            raise ValueError(f"{rules} 的规则托管区无法更新。{error}") from error
        if project is None and bounds["rules"] is not None and bounds["codex-testing"] is not None:
            start, end = bounds["rules"]
            marker = CODEX_WORKFLOW_MARKER.encode("utf-8")
            preserve_codex = any(
                start < index < end and lines[index].strip() == marker for index in active
            )
    changes = (
        [] if args.rules_only else agent_changes(
            args.host, folder / "agents", root, chosen, preserve=preserve_codex
        )
    )
    if args.host == "opencode" and before is None and not args.rules:
        legacy = root / "CLAUDE.md" if project else Path.home() / ".claude" / "CLAUDE.md"
        if legacy.is_file() and legacy.stat().st_size:
            raise ValueError(
                f"新增 {rules} 可能遮蔽兼容入口 {legacy}。"
                "请先核对旧规则的加载方式，然后用 --rules 指定经确认的规则入口。"
            )
    try:
        if args.host == "codex":
            if preserve_codex:
                after = before
            else:
                body = (ASSETS / "codex-rules.md").read_text(encoding="utf-8")
                after = merge_block(before, body, "rules")
                testing = (ASSETS / "codex-testing.md").read_text(encoding="utf-8")
                after = merge_block(after, testing, "codex-testing")
        else:
            body = (ASSETS / "agents-block.md").read_text(encoding="utf-8")
            if args.host == "zcode":
                body = body.rstrip() + "\n\n" + (ASSETS / "zcode-wait.md").read_text(encoding="utf-8")
            after = merge_block(before, body, "rules")
    except ValueError as error:
        raise ValueError(f"{rules} 的规则托管区无法更新。{error}") from error
    changes.append(Change(rules, before, after))
    if args.host == "claude-code":
        changes.extend(claude_imports(root, rules, bool(project), args.claude_native_agents))
    return root, [change for change in changes if change.before != change.after]


@contextmanager
def lock_scope(root):
    root.mkdir(parents=True, exist_ok=True)
    lock = root / f".{SKILL}.lock"
    try:
        lock.mkdir()
    except FileExistsError as error:
        raise ValueError(f"配置目录中存在运行锁 {lock}。请确认另一次配置是否仍在运行。") from error
    try:
        yield
    finally:
        lock.rmdir()


def make_backup(changes):
    directory = Path(tempfile.mkdtemp(prefix=f"{SKILL}-"))
    entries = []
    for index, change in enumerate(changes, 1):
        name = None
        if change.before is not None:
            name = f"{index}.bak"
            (directory / name).write_bytes(change.before)
        entries.append({"path": str(change.path), "backup": name})
    (directory / "manifest.json").write_text(json.dumps(entries, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return directory


def write_file(path, content):
    if content is None:
        path.unlink()
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else 0o600
    handle, filename = tempfile.mkstemp(prefix=f".{SKILL}-", dir=path.parent)
    temp = Path(filename)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(content)
        temp.chmod(mode)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def apply_changes(root, changes):
    for change in changes:
        ensure_scope(change.path, root)
        if existing_file(change.path) != change.before:
            raise ValueError(f"预览后文件发生了变化 {change.path}。请重新预览。")
    backup = make_backup(changes)
    print(f"原文件备份与恢复清单位于 {backup}", flush=True)
    applied = []
    try:
        for change in changes:
            ensure_scope(change.path, root)
            if existing_file(change.path) != change.before:
                raise ValueError(f"写入前文件发生了变化 {change.path}。")
            write_file(change.path, change.after)
            applied.append(change)
    except (OSError, ValueError) as error:
        failed = []
        for change in reversed(applied):
            try:
                ensure_scope(change.path, root)
                if existing_file(change.path) != change.after:
                    failed.append(str(change.path))
                    continue
                write_file(change.path, change.before)
            except (OSError, ValueError):
                failed.append(str(change.path))
        result = f"需参考备份恢复 {', '.join(failed)}。" if failed else "已撤回本次写入。"
        raise ValueError(f"应用配置失败。{error} {result} 恢复清单位于 {backup}。") from error


def show_changes(changes, diff):
    for change in changes:
        action = "删除" if change.after is None else "创建" if change.before is None else "更新"
        print(f"{action} {change.path}")
        if diff:
            before = (change.before or b"").decode("utf-8-sig").splitlines()
            after = (change.after or b"").decode("utf-8-sig").splitlines()
            for line in difflib.unified_diff(before, after, "当前", "拟应用", n=0, lineterm=""):
                print(line)


def main():
    parser = argparse.ArgumentParser(description="预览或应用多模型协作配置。")
    parser.add_argument("--host", choices=HOME_DIRS, required=True)
    parser.add_argument("--project")
    parser.add_argument("--host-home")
    parser.add_argument("--rules")
    parser.add_argument("--rules-only", action="store_true", help="仅更新 ZCode 协作规则，不读模型清单或修改角色。")
    parser.add_argument("--claude-native-agents", action="store_true")
    parser.add_argument("--diff", action="store_true")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if args.rules_only and args.host != "zcode":
        parser.error("--rules-only 仅适用于 ZCode。")
    try:
        current, chosen = (None, {}) if args.rules_only else bindings(json.load(sys.stdin.buffer), args.host)
        root, changes = plan(args, chosen)
        print(f"客户端 {args.host} · {'项目级' if args.project else '用户级'} {root}")
        current_label = f"（当前为 {current}）" if current else ""
        print(f"主会话使用当前选择{current_label}。")
        for role, (binding, effort) in chosen.items():
            level = f"，推理档位 {effort}" if effort and args.host in {"zcode", "codex"} else ""
            print(f"delegation-{role} → {binding}{level}")
        if args.host == "codex" and "tester" not in chosen:
            print("delegation-tester → 默认采用 Builder 绑定，自定义工作流保留已有测试绑定。")
        if args.rules_only:
            print("仅更新协作规则，保留已有角色、模型绑定和工具权限。")
        elif "architect" not in chosen:
            print("复杂架构方案由主会话负责，直至配置独立角色。")
        if not changes:
            print("配置一致，无需写入。")
            return 0
        show_changes(changes, args.diff)
        if not args.apply:
            print("预览结束。")
            return 0
        with lock_scope(root):
            if plan(args, chosen) != (root, changes):
                raise ValueError("配置发生变化，请重新预览。")
            apply_changes(root, changes)
        if args.rules_only:
            print("已更新协作规则。请开启新会话或执行 /reload 后核对规则。")
        else:
            print("已生成配置。请刷新客户端，核对角色注册、规则加载和实际模型路由。")
        return 0
    except (OSError, ValueError) as error:
        print(f"配置失败。{error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
