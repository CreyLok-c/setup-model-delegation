import json
import os
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "configure.py"
RULES_ASSET = ROOT / "assets" / "agents-block.md"
HOSTS = ("zcode", "claude-code", "codex", "opencode")
ROLES = ("architect", "scout", "builder")
ROLE_MODELS = {
    "architect": ("acme/planner", "high"),
    "scout": ("acme/coder", "low"),
    "builder": ("acme/coder", "high"),
}
PROJECT_DIRS = {
    "zcode": ".zcode",
    "claude-code": ".claude",
    "codex": ".codex",
    "opencode": ".opencode",
}


def payload():
    return {
        "current": "acme/planner",
        "models": [
            {"id": "acme/planner", "levels": ["high"]},
            {"id": "acme/coder", "levels": ["low", "high"]},
        ],
        "roles": {
            "architect": {"model": "acme/planner", "effort": "high"},
            "scout": {"model": "acme/coder", "effort": "low"},
            "builder": {"model": "acme/coder", "effort": "high"},
        },
    }


def format_result(result):
    return (
        f"exit={result.returncode}\n"
        f"stdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )


def expected_block(tag, body):
    lines = body.strip().splitlines()
    return "\n".join(
        [
            f"<!-- setup-model-delegation:{tag}:start -->",
            *lines,
            f"<!-- setup-model-delegation:{tag}:end -->",
            "",
        ]
    ).encode("utf-8")


def expected_rules(host):
    if host == "codex":
        rules = (ROOT / "assets" / "codex-rules.md").read_text(encoding="utf-8")
        testing = (ROOT / "assets" / "codex-testing.md").read_text(encoding="utf-8")
        return expected_block("rules", rules) + b"\n" + expected_block("codex-testing", testing)
    body = RULES_ASSET.read_text(encoding="utf-8")
    if host == "zcode":
        wait = (ROOT / "assets" / "zcode-wait.md").read_text(encoding="utf-8")
        body = f"{body.strip()}\n\n{wait.strip()}"
    return expected_block("rules", body)


def expected_import(relative="@AGENTS.md"):
    return expected_block("import", relative)


def expected_layout(host, *, host_home, project=None):
    root = Path(project) if project is not None else Path(host_home)
    if project is not None:
        folder = root / PROJECT_DIRS[host] / "agents"
    else:
        folder = root / "agents"
    suffix = ".toml" if host == "codex" else ".md"
    roles = {role: folder / f"delegation-{role}{suffix}" for role in ROLES}
    rules = root / "AGENTS.md"
    claude = root / "CLAUDE.md" if host == "claude-code" else None
    return roles, rules, claude


def parse_frontmatter(path):
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0] != "---":
        raise AssertionError(f"missing frontmatter opener in {path}")
    try:
        end = lines.index("---", 1)
    except ValueError as error:
        raise AssertionError(f"missing frontmatter closer in {path}") from error
    fields = {}
    for line in lines[1:end]:
        if not line or line.startswith("#"):
            continue
        key, separator, raw = line.partition(": ")
        if not separator:
            raise AssertionError(f"unexpected frontmatter line in {path}: {line!r}")
        fields[key] = json.loads(raw)
    return fields, "\n".join(lines[end + 1 :])


def snapshot(root):
    state = {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root).as_posix()
        state[relative] = None if path.is_dir() else path.read_bytes()
    return state


def isolated_env(home, temp):
    env = os.environ.copy()
    for name in (
        "HOME",
        "USERPROFILE",
        "HOMEDRIVE",
        "HOMEPATH",
        "XDG_CONFIG_HOME",
        "CODEX_HOME",
        "CLAUDE_CONFIG_DIR",
        "TMPDIR",
        "TEMP",
        "TMP",
    ):
        env.pop(name, None)
    env.update(
        {
            "HOME": str(home),
            "USERPROFILE": str(home),
            "XDG_CONFIG_HOME": str(home / ".config"),
            "CODEX_HOME": str(home / ".codex"),
            "CLAUDE_CONFIG_DIR": str(home / ".claude"),
            "TMPDIR": str(temp),
            "TEMP": str(temp),
            "TMP": str(temp),
        }
    )
    if os.name == "nt":
        drive, tail = os.path.splitdrive(str(home))
        env["HOMEDRIVE"] = drive
        env["HOMEPATH"] = tail
    return env


class ConfigureCliTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="setup-model-delegation-test-")
        self.addCleanup(self._tmp.cleanup)
        self.sandbox = Path(self._tmp.name)
        self.home = self.sandbox / "home"
        self.temp = self.sandbox / "tmp"
        self.home.mkdir()
        self.temp.mkdir()
        self.env = isolated_env(self.home, self.temp)

    def run_cli(self, host, data, *, host_home, project=None, extra=(), apply=False):
        command = [
            sys.executable,
            "-I",
            "-B",
            "-X",
            "utf8",
            str(SCRIPT),
            "--host",
            host,
            "--host-home",
            str(host_home),
        ]
        if project is not None:
            command += ["--project", str(project)]
        command += list(extra)
        if apply:
            command.append("--apply")
        return subprocess.run(
            command,
            input=json.dumps(data, ensure_ascii=False),
            text=True,
            encoding="utf-8",
            capture_output=True,
            env=self.env,
            cwd=self.sandbox,
        )

    def run_ok(self, host, data, *, host_home, project=None, extra=(), apply=False):
        result = self.run_cli(
            host,
            data,
            host_home=host_home,
            project=project,
            extra=extra,
            apply=apply,
        )
        self.assertEqual(result.returncode, 0, msg=format_result(result))
        return result

    def assert_role_fields(self, host, roles):
        zcode_tools = {
            "architect": ["Read"],
            "scout": ["Read", "Bash"],
            "builder": ["Read", "Edit", "Write", "Bash"],
        }
        claude_tools = {
            "architect": "Read, Glob, Grep",
            "scout": "Read, Glob, Grep",
            "builder": "Read, Glob, Grep, Edit, Write, Bash",
        }
        opencode_permissions = {
            "architect": {"task": "deny", "edit": "deny", "bash": "deny"},
            "scout": {"task": "deny", "edit": "deny", "bash": "deny"},
            "builder": {"task": "deny"},
        }
        for role in ROLES:
            path = roles[role]
            model, effort = ROLE_MODELS[role]
            self.assertTrue(path.is_file(), f"missing role file {path}")
            if host == "codex":
                data = tomllib.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(data.get("name"), f"delegation-{role}")
                self.assertEqual(data.get("model"), model)
                self.assertEqual(data.get("model_reasoning_effort"), effort)
                self.assertTrue(data.get("description"))
                self.assertIn(
                    "你是由主会话指派的子代理",
                    data.get("developer_instructions", ""),
                )
                continue
            fields, body = parse_frontmatter(path)
            self.assertEqual(fields.get("model"), model)
            self.assertTrue(fields.get("description"))
            self.assertIn("你是由主会话指派的子代理", body)
            if host == "zcode":
                self.assertEqual(fields.get("name"), f"delegation-{role}")
                self.assertEqual(fields.get("tools"), zcode_tools[role])
                self.assertIs(fields.get("injectAgentsMd"), True)
                self.assertEqual(fields.get("thoughtLevel"), effort)
            elif host == "claude-code":
                self.assertEqual(fields.get("name"), f"delegation-{role}")
                self.assertEqual(fields.get("tools"), claude_tools[role])
            elif host == "opencode":
                self.assertNotIn("name", fields)
                self.assertEqual(fields.get("mode"), "subagent")
                self.assertEqual(fields.get("permission"), opencode_permissions[role])
            else:
                raise AssertionError(f"unexpected host {host}")

    def test_preview_apply_and_repeat_apply_without_changes(self):
        for scope in ("project", "user"):
            for host in HOSTS:
                with self.subTest(scope=scope, host=host):
                    base = self.sandbox / "lifecycle" / f"{scope}-{host}"
                    host_home = base / "host-home"
                    if scope == "project":
                        project = base / "project"
                        project.mkdir(parents=True)
                    else:
                        project = None
                    roles, rules, claude = expected_layout(
                        host, host_home=host_home, project=project
                    )

                    before = snapshot(self.sandbox)
                    preview = self.run_ok(
                        host, payload(), host_home=host_home, project=project
                    )
                    self.assertIn("预览结束。", preview.stdout)
                    self.assertNotIn("已生成配置。", preview.stdout)
                    self.assertEqual(snapshot(self.sandbox), before)
                    for path in (*roles.values(), rules, *([claude] if claude else [])):
                        self.assertFalse(path.exists(), f"preview wrote {path}")

                    applied = self.run_ok(
                        host, payload(), host_home=host_home, project=project, apply=True
                    )
                    self.assertIn("已生成配置。", applied.stdout)
                    self.assertIn("原文件备份与恢复清单位于 ", applied.stdout)
                    self.assert_role_fields(host, roles)
                    self.assertEqual(rules.read_bytes(), expected_rules(host))
                    if claude is not None:
                        self.assertEqual(claude.read_bytes(), expected_import())
                    else:
                        self.assertFalse((rules.parent / "CLAUDE.md").exists())

                    after_apply = snapshot(self.sandbox)
                    repeat = self.run_ok(
                        host, payload(), host_home=host_home, project=project, apply=True
                    )
                    self.assertIn("配置一致，无需写入。", repeat.stdout)
                    self.assertNotIn("原文件备份与恢复清单位于 ", repeat.stdout)
                    self.assertEqual(snapshot(self.sandbox), after_apply)

    def test_unmanaged_role_is_rejected_and_rules_are_preserved(self):
        existing_rules = b"# Existing rules\r\n\r\n- Keep this rule.\r\n"
        for host in HOSTS:
            with self.subTest(host=host):
                base = self.sandbox / "unmanaged" / host
                project = base / "project"
                project.mkdir(parents=True)
                host_home = base / "host-home"
                roles, rules, _ = expected_layout(
                    host, host_home=host_home, project=project
                )
                rules.write_bytes(existing_rules)
                target = roles["scout"]
                target.parent.mkdir(parents=True, exist_ok=True)
                if host == "codex":
                    original_role = b'name = "delegation-scout"\nmodel = "custom/model"\n'
                else:
                    original_role = (
                        b"---\nname: delegation-scout\nmodel: custom/model\n---\n\ncustom\n"
                    )
                target.write_bytes(original_role)
                before = snapshot(base)

                result = self.run_cli(
                    host,
                    payload(),
                    host_home=host_home,
                    project=project,
                    apply=True,
                )
                self.assertEqual(result.returncode, 1, msg=format_result(result))
                self.assertIn("归属未确认", result.stderr)
                self.assertEqual(snapshot(base), before)
                self.assertEqual(rules.read_bytes(), existing_rules)
                self.assertEqual(target.read_bytes(), original_role)

    def test_existing_rules_are_preserved_and_backup_is_real(self):
        host = "zcode"
        base = self.sandbox / "backup"
        project = base / "project"
        project.mkdir(parents=True)
        host_home = base / "host-home"
        roles, rules, _ = expected_layout(host, host_home=host_home, project=project)
        original_rules = b"# Local rules\n\n- Keep user content.\n"
        rules.write_bytes(original_rules)
        roles["scout"].parent.mkdir(parents=True)
        original_scout = (
            "---\n"
            "# 由 setup-model-delegation 生成\n"
            'name: "delegation-scout"\n'
            'model: "old/model"\n'
            "---\n\n"
            "old instruction\n"
        ).encode("utf-8")
        roles["scout"].write_bytes(original_scout)
        unrelated = roles["scout"].parent / "custom.md"
        unrelated.write_bytes(b"# custom role\n")

        before_preview = snapshot(base)
        preview = self.run_ok(
            host, payload(), host_home=host_home, project=project
        )
        self.assertIn("预览结束。", preview.stdout)
        self.assertEqual(snapshot(base), before_preview)

        applied = self.run_ok(
            host, payload(), host_home=host_home, project=project, apply=True
        )
        self.assertIn("已生成配置。", applied.stdout)
        backup_lines = [
            line
            for line in applied.stdout.splitlines()
            if line.startswith("原文件备份与恢复清单位于 ")
        ]
        self.assertEqual(len(backup_lines), 1, msg=format_result(applied))
        backup_dir = Path(
            backup_lines[0].removeprefix("原文件备份与恢复清单位于 ").strip()
        )
        self.assertTrue(backup_dir.is_dir())
        self.assertTrue(backup_dir.resolve().is_relative_to(self.temp.resolve()))
        manifest = json.loads(
            (backup_dir / "manifest.json").read_text(encoding="utf-8")
        )
        entries = {
            Path(entry["path"]).resolve(): entry["backup"] for entry in manifest
        }
        expected_changed = {path.resolve() for path in roles.values()} | {
            rules.resolve()
        }
        self.assertEqual(set(entries), expected_changed)
        for path, original in ((rules, original_rules), (roles["scout"], original_scout)):
            backup_name = entries[path.resolve()]
            self.assertIsInstance(backup_name, str)
            backup_file = backup_dir / backup_name
            self.assertTrue(backup_file.is_file())
            self.assertEqual(backup_file.read_bytes(), original)
        self.assertIsNone(entries[roles["architect"].resolve()])
        self.assertIsNone(entries[roles["builder"].resolve()])

        updated_rules = rules.read_bytes()
        self.assertTrue(updated_rules.startswith(original_rules))
        self.assertIn(expected_rules(host), updated_rules)
        self.assert_role_fields(host, roles)
        self.assertEqual(unrelated.read_bytes(), b"# custom role\n")

    def test_upgrade_only_replaces_managed_rules(self):
        home = self.sandbox / "upgrade"
        roles, rules, _ = expected_layout("zcode", host_home=home)
        self.run_ok("zcode", payload(), host_home=home, apply=True)
        original_roles = {path: path.read_bytes() for path in roles.values()}
        prefix = b"\xef\xbb\xbf# Local rules\r\n\r\n"
        suffix = b"\r\n## Other instructions\r\nKeep this.\r\n"
        previous = expected_block("rules", "## 多模型协作\n\n- 旧版规则").replace(b"\n", b"\r\n")
        rules.write_bytes(prefix + previous + suffix)

        preview = self.run_ok("zcode", payload(), host_home=home, extra=("--diff",))
        self.assertIn("- 旧版规则", preview.stdout)
        self.assertEqual(rules.read_bytes(), prefix + previous + suffix)
        self.run_ok("zcode", payload(), host_home=home, apply=True)
        self.assertEqual(rules.read_bytes(), prefix + expected_rules("zcode").replace(b"\n", b"\r\n") + suffix)
        self.assertEqual({path: path.read_bytes() for path in roles.values()}, original_roles)
        repeat = self.run_ok("zcode", payload(), host_home=home, apply=True)
        self.assertIn("配置一致，无需写入。", repeat.stdout)

    def test_zcode_rules_only_installs_wait_instructions_and_preserves_ui_roles(self):
        home = self.sandbox / "ui-roles"
        roles, rules, _ = expected_layout("zcode", host_home=home)
        roles["scout"].parent.mkdir(parents=True)
        custom = b"---\nname: delegation-scout\nmodel: custom/model\n---\n"
        roles["scout"].write_bytes(custom)
        rules.write_bytes(b"# Local\n\n" + expected_block("rules", RULES_ASSET.read_text(encoding="utf-8")))
        before = snapshot(home)
        options = ("--rules-only", "--diff")
        preview = self.run_ok("zcode", None, host_home=home, extra=options)
        self.assertEqual(snapshot(home), before)
        self.assertIn("自动唤醒主会话", preview.stdout)
        self.run_ok("zcode", None, host_home=home, extra=options, apply=True)
        self.assertEqual(rules.read_bytes(), b"# Local\n\n" + expected_rules("zcode"))
        text = rules.read_text(encoding="utf-8")
        for term in ("正常结束本轮", "WaitSessions", "git status", "git diff", "TaskStop"):
            self.assertIn(term, text)
        self.assertEqual(roles["scout"].read_bytes(), custom)
        self.assertFalse(roles["builder"].exists())
        self.assertFalse(roles["architect"].exists())
        after = snapshot(home)
        repeat = self.run_ok("zcode", None, host_home=home, extra=options, apply=True)
        self.assertIn("配置一致，无需写入。", repeat.stdout)
        self.assertEqual(snapshot(home), after)

    def test_existing_lock_blocks_apply_without_writes(self):
        host = "zcode"
        base = self.sandbox / "lock"
        project = base / "project"
        project.mkdir(parents=True)
        host_home = base / "host-home"
        roles, rules, _ = expected_layout(host, host_home=host_home, project=project)
        lock = project / ".setup-model-delegation.lock"
        lock.mkdir()
        (lock / "owner").write_text("busy\n", encoding="utf-8")
        before = snapshot(base)

        result = self.run_cli(
            host, payload(), host_home=host_home, project=project, apply=True
        )
        self.assertEqual(result.returncode, 1, msg=format_result(result))
        self.assertIn("运行锁", result.stderr)
        self.assertEqual(snapshot(base), before)
        for path in roles.values():
            self.assertFalse(path.exists())
        self.assertFalse(rules.exists())

    def test_single_model_and_binding_safety_guards(self):
        base = self.sandbox / "guards"
        project = base / "project"
        project.mkdir(parents=True)
        host_home = base / "host-home"
        single = {
            "models": [{"id": "acme/only", "levels": ["medium"]}],
            "roles": {role: {"model": "acme/only"} for role in ROLES},
        }
        before = snapshot(base)

        rejected = self.run_cli(
            "zcode", single, host_home=host_home, project=project, apply=True
        )
        self.assertEqual(rejected.returncode, 1, msg=format_result(rejected))
        self.assertIn("只有一个可用模型", rejected.stderr)
        self.assertEqual(snapshot(base), before)

        accepted = dict(single, allow_same_model=True)
        preview = self.run_ok(
            "zcode", accepted, host_home=host_home, project=project
        )
        self.assertIn("预览结束。", preview.stdout)
        self.assertEqual(snapshot(base), before)

        inherited = payload()
        inherited["models"][1]["binding"] = "inherit"
        invalid_inherited = self.run_cli(
            "zcode", inherited, host_home=host_home, project=project
        )
        self.assertEqual(invalid_inherited.returncode, 1, msg=format_result(invalid_inherited))
        self.assertIn("固定模型 ID", invalid_inherited.stderr)
        self.assertEqual(snapshot(base), before)

        invalid_opencode = payload()
        invalid_opencode["models"][1]["binding"] = "coder-only"
        invalid_reference = self.run_cli(
            "opencode", invalid_opencode, host_home=host_home, project=project
        )
        self.assertEqual(
            invalid_reference.returncode, 1, msg=format_result(invalid_reference)
        )
        self.assertIn("provider/model", invalid_reference.stderr)
        self.assertEqual(snapshot(base), before)

    def test_opencode_respects_existing_claude_entry_and_explicit_rules(self):
        host = "opencode"
        base = self.sandbox / "opencode-rules"
        project = base / "project"
        project.mkdir(parents=True)
        host_home = base / "host-home"
        roles, rules, _ = expected_layout(host, host_home=host_home, project=project)
        legacy = project / "CLAUDE.md"
        legacy_bytes = b"# Legacy rules\n\n- Keep using me.\n"
        legacy.write_bytes(legacy_bytes)
        before = snapshot(base)

        blocked = self.run_cli(
            host, payload(), host_home=host_home, project=project, apply=True
        )
        self.assertEqual(blocked.returncode, 1, msg=format_result(blocked))
        self.assertIn("可能遮蔽兼容入口", blocked.stderr)
        self.assertEqual(snapshot(base), before)

        custom_rules = project / "OPENCODE_RULES.md"
        preview = self.run_ok(
            host,
            payload(),
            host_home=host_home,
            project=project,
            extra=("--rules", str(custom_rules)),
        )
        self.assertIn("预览结束。", preview.stdout)
        self.assertEqual(snapshot(base), before)

        applied = self.run_ok(
            host,
            payload(),
            host_home=host_home,
            project=project,
            extra=("--rules", str(custom_rules)),
            apply=True,
        )
        self.assertIn("已生成配置。", applied.stdout)
        self.assert_role_fields(host, roles)
        self.assertEqual(custom_rules.read_bytes(), expected_rules("opencode"))
        self.assertEqual(legacy.read_bytes(), legacy_bytes)
        self.assertFalse(rules.exists())

    def test_codex_override_file_keeps_its_priority(self):
        host = "codex"
        base = self.sandbox / "codex-override"
        project = base / "project"
        project.mkdir(parents=True)
        host_home = base / "host-home"
        roles, rules, _ = expected_layout(host, host_home=host_home, project=project)
        override = project / "AGENTS.override.md"
        original = b"# Project override\n\n- Keep override priority.\n"
        override.write_bytes(original)

        applied = self.run_ok(
            host, payload(), host_home=host_home, project=project, apply=True
        )
        self.assertIn("已生成配置。", applied.stdout)
        self.assert_role_fields(host, roles)
        updated = override.read_bytes()
        self.assertTrue(updated.startswith(original))
        self.assertIn(expected_rules("codex"), updated)
        self.assertFalse(rules.exists())


if __name__ == "__main__":
    unittest.main()
