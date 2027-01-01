import json
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

from test_configure_cli import (
    ROOT,
    SCRIPT,
    expected_block as block,
    expected_rules,
    format_result,
    isolated_env,
    payload,
    snapshot,
)


OWNER = "# 由 setup-model-delegation 生成\n"
MARKER = "<!-- setup-model-delegation:codex-workflow:v1 -->"
CUSTOM_RULES = f"## 自定义协作\n\n{MARKER}\n\n- 保留自定义规则。"
CUSTOM_TESTING = "## 自定义测试\n\n- 只保留本机确认的测试规则。"


def managed_role(role, model, effort, instruction, extra=False):
    text = (OWNER + f'name = "delegation-{role}"\n'
            f'description = "自定义 {role} 角色"\n'
            f'model = "{model}"\n'
            f'model_reasoning_effort = "{effort}"\n'
            f'developer_instructions = """\n{instruction}\n"""\n')
    if extra:
        text += 'notes = { owner = "local", keep = true }\n[limits]\nmax_turns = 19\n'
    return text.encode("utf-8")


class CodexWorkflowTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="codex-workflow-test-")
        self.addCleanup(self._tmp.cleanup)
        self.sandbox = Path(self._tmp.name)
        self.home = self.sandbox / "home"
        self.home.mkdir()
        self.temp = self.sandbox / "tmp"
        self.temp.mkdir()
        self.env = isolated_env(self.home, self.temp)

    def run_cli(self, data, *, host_home, host="codex", project=None, apply=False):
        command = [sys.executable, "-I", "-B", "-X", "utf8", str(SCRIPT),
                   "--host", host, "--host-home", str(host_home)]
        if project is not None:
            command += ["--project", str(project)]
        if apply:
            command.append("--apply")
        return subprocess.run(command, input=json.dumps(data, ensure_ascii=False), text=True,
                              encoding="utf-8", capture_output=True, env=self.env,
                              cwd=self.sandbox)

    def assert_ok(self, result):
        self.assertEqual(result.returncode, 0, msg=format_result(result))
        return result

    def load_role(self, path):
        self.assertTrue(path.is_file(), f"missing role file {path}")
        return tomllib.loads(path.read_text(encoding="utf-8"))

    def test_default_and_explicit_tester_bindings_are_idempotent(self):
        for scope in ("user", "project"):
            with self.subTest(scope=scope):
                base = self.sandbox / f"bindings-{scope}"
                home = base / "home"
                home.mkdir(parents=True)
                project = base / "project" if scope == "project" else None
                if project:
                    project.mkdir()
                root = project or home
                roles_dir = root / (".codex" if project else "") / "agents"
                data = payload()
                if scope == "project":
                    data["roles"]["tester"] = {"model": "acme/planner", "effort": "high"}
                before = snapshot(base)
                preview = self.assert_ok(self.run_cli(data, host_home=home, project=project))
                self.assertIn("预览结束。", preview.stdout)
                self.assertEqual(snapshot(base), before)
                self.assert_ok(self.run_cli(data, host_home=home, project=project, apply=True))
                expected_tester = ("acme/planner", "high") if scope == "project" else ("acme/coder", "high")
                for role, (model, effort) in {
                    "architect": ("acme/planner", "high"),
                    "scout": ("acme/coder", "low"),
                    "builder": ("acme/coder", "high"),
                    "tester": expected_tester,
                }.items():
                    role_data = self.load_role(roles_dir / f"delegation-{role}.toml")
                    self.assertEqual(role_data["name"], f"delegation-{role}")
                    self.assertEqual((role_data["model"], role_data["model_reasoning_effort"]), (model, effort))
                self.assertEqual((root / "AGENTS.md").read_bytes(), expected_rules("codex"))
                after = snapshot(base)
                repeat = self.assert_ok(self.run_cli(data, host_home=home, project=project, apply=True))
                self.assertIn("配置一致，无需写入。", repeat.stdout)
                self.assertEqual(snapshot(base), after)

    def test_generated_instructions_keep_role_boundaries_and_handoff(self):
        root = self.sandbox / "instructions"
        self.assert_ok(self.run_cli(payload(), host_home=root, apply=True))
        handoff = (ROOT / "assets" / "codex-handoff.md").read_text(encoding="utf-8")
        checks = {
            "scout": ("只读", "禁止写入"),
            "builder": ("不要编写或修改测试", "运行测试"),
            "tester": ("不改业务实现", "不改源文件"),
        }
        for role, phrases in checks.items():
            with self.subTest(role=role):
                data = self.load_role(root / "agents" / f"delegation-{role}.toml")
                self.assertTrue(data["description"])
                instruction = data["developer_instructions"]
                self.assertIn(handoff.replace("{role}", f"delegation-{role}").strip(), instruction)
                self.assertNotIn("{role}", instruction)
                self.assertIn("你是由主会话指派的子代理", instruction)
                for phrase in phrases:
                    self.assertIn(phrase, instruction)

    def test_tester_rejects_bad_bindings_other_hosts_and_conflicts(self):
        invalid = []
        data = payload()
        data["roles"]["tester"] = None
        invalid.append(("explicit-null", "codex", data))
        data = payload()
        data["roles"]["tester"] = {"model": "acme/coder", "effort": "extreme"}
        invalid.append(("bad-effort", "codex", data))
        data = payload()
        data["roles"]["tester"] = {"model": "acme/unknown", "effort": "high"}
        invalid.append(("unknown-model", "codex", data))
        for host in ("zcode", "claude-code", "opencode"):
            data = payload()
            data["roles"]["tester"] = {"model": "acme/coder", "effort": "high"}
            invalid.append((host, host, data))
        for name, host, data in invalid:
            with self.subTest(case=name):
                root = self.sandbox / "invalid" / name
                root.mkdir(parents=True)
                before = snapshot(root)
                result = self.run_cli(data, host=host, host_home=root, apply=True)
                self.assertEqual(result.returncode, 1, msg=result.stdout + result.stderr)
                self.assertEqual(snapshot(root), before)

        for name in ("unmanaged-role", "explicit-agent"):
            with self.subTest(case=name):
                root = self.sandbox / "conflict" / name
                root.mkdir(parents=True)
                if name == "unmanaged-role":
                    (root / "agents").mkdir()
                    target = root / "agents" / "delegation-tester.toml"
                    target.write_bytes(b'name = "delegation-tester"\nmodel = "local/model"\n')
                else:
                    target = root / "config.toml"
                    target.write_bytes(b'[agents.delegation-tester]\ndescription = "local role"\n')
                before = snapshot(root)
                result = self.run_cli(payload(), host_home=root, apply=True)
                self.assertEqual(result.returncode, 1, msg=result.stdout + result.stderr)
                self.assertEqual(snapshot(root), before)

    def test_generic_codex_rules_upgrade_and_backup_includes_tester(self):
        root = self.sandbox / "upgrade"
        roles = root / "agents"
        roles.mkdir(parents=True)
        prefix = b"# Local rules\n\n"
        suffix = b"\n## Other instructions\nKeep this.\n"
        generic = block("rules", (ROOT / "assets" / "agents-block.md").read_text(encoding="utf-8"))
        (root / "AGENTS.md").write_bytes(prefix + generic + suffix)
        old_tester = managed_role("tester", "old/tester", "low", "旧测试职责", extra=True)
        (roles / "delegation-tester.toml").write_bytes(old_tester)
        self.assert_ok(self.run_cli(payload(), host_home=root, apply=True))
        rules = (root / "AGENTS.md").read_bytes()
        self.assertTrue(rules.startswith(prefix))
        self.assertIn(suffix.strip(), rules)
        new_rules = block("rules", (ROOT / "assets" / "codex-rules.md").read_text(encoding="utf-8"))
        new_testing = block("codex-testing", (ROOT / "assets" / "codex-testing.md").read_text(encoding="utf-8"))
        self.assertEqual(rules.count(new_rules), 1)
        self.assertEqual(rules.count(new_testing), 1)
        self.assertEqual(rules.count(b"<!-- setup-model-delegation:rules:start -->"), 1)
        self.assertNotIn("在现有权限内默认直接读、搜、改、测".encode("utf-8"), rules)
        tester = self.load_role(roles / "delegation-tester.toml")
        self.assertEqual((tester["model"], tester["model_reasoning_effort"]), ("acme/coder", "high"))
        self.assertIn("不改业务实现", tester["developer_instructions"])
        self.assertNotIn("旧测试职责", tester["developer_instructions"])
        backups = list(self.temp.glob("setup-model-delegation-*"))
        self.assertEqual(len(backups), 1)
        manifest = json.loads((backups[0] / "manifest.json").read_text(encoding="utf-8"))
        entries = {Path(item["path"]).resolve(): item["backup"] for item in manifest}
        tester_backup = entries[(roles / "delegation-tester.toml").resolve()]
        self.assertEqual((backups[0] / tester_backup).read_bytes(), old_tester)

    def test_marker_preserves_custom_rules_and_role_metadata(self):
        root = self.sandbox / "custom"
        roles = root / "agents"
        roles.mkdir(parents=True)
        documents = (
            "# 用户前言\n\n".encode("utf-8") + block("rules", CUSTOM_RULES)
            + "\n# 中间说明\n\n".encode("utf-8") + block("codex-testing", CUSTOM_TESTING)
            + "\n# 文末保留\n".encode("utf-8")
        )
        lower_priority = b"# Lower priority\n"
        (root / "AGENTS.md").write_bytes(lower_priority)
        (root / "AGENTS.override.md").write_bytes(documents)
        scout_instruction = '自定义探索\nmodel = "decoy/scout"\n[not.a.table]\ninside = true'
        builder_instruction = "自定义实现\nmodel_reasoning_effort = 'decoy'\n不要改这段"
        originals = {}
        fixtures = {
            "architect": managed_role("architect", "old/architect", "high", "自定义架构", extra=True),
            "scout": managed_role("scout", "old/scout", "high", scout_instruction, extra=True),
            "builder": managed_role("builder", "old/builder", "low", builder_instruction, extra=True),
            "tester": managed_role("tester", "old/tester", "low", "自定义测试", extra=True),
        }
        for role, content in fixtures.items():
            path = roles / f"delegation-{role}.toml"
            path.write_bytes(content)
            originals[role] = tomllib.loads(content.decode("utf-8"))
        data = payload()
        data["roles"]["architect"] = None
        data["roles"]["builder"]["effort"] = "high"
        before = snapshot(root)
        preview = self.assert_ok(self.run_cli(data, host_home=root))
        self.assertIn("预览结束。", preview.stdout)
        self.assertEqual(snapshot(root), before)
        self.assert_ok(self.run_cli(data, host_home=root, apply=True))
        self.assertEqual((root / "AGENTS.override.md").read_bytes(), documents)
        self.assertEqual((root / "AGENTS.md").read_bytes(), lower_priority)
        self.assertFalse((roles / "delegation-architect.toml").exists())
        expected = {"scout": ("acme/coder", "low"),
                    "builder": ("acme/coder", "high"), "tester": ("old/tester", "low")}
        for role, (model, effort) in expected.items():
            with self.subTest(role=role):
                path = roles / f"delegation-{role}.toml"
                current = self.load_role(path)
                self.assertEqual((current["model"], current["model_reasoning_effort"]), (model, effort))
                for key in ("name", "description", "developer_instructions", "notes", "limits"):
                    self.assertEqual(current[key], originals[role][key], f"{role}: changed {key}")
        after = snapshot(root)
        repeat = self.assert_ok(self.run_cli(data, host_home=root, apply=True))
        self.assertIn("配置一致，无需写入。", repeat.stdout)
        self.assertEqual(snapshot(root), after)

    def test_marker_outside_or_inside_fence_does_not_preserve_custom_profile(self):
        old_scout = managed_role("scout", "old/scout", "high", "旧自定义探索")
        variants = {
            "outside": b"<!-- setup-model-delegation:codex-workflow:v1 -->\n\n"
                       + block("rules", "## 普通协作\n\n- 旧规则。") + b"\n"
                       + block("codex-testing", CUSTOM_TESTING),
            "fenced": block("rules", f"## 示例\n\n```markdown\n{MARKER}\n```") + b"\n"
                      + block("codex-testing", CUSTOM_TESTING),
        }
        for name, document in variants.items():
            with self.subTest(case=name):
                root = self.sandbox / "not-custom" / name
                (root / "agents").mkdir(parents=True)
                (root / "agents" / "delegation-scout.toml").write_bytes(old_scout)
                (root / "AGENTS.md").write_bytes(document)
                self.assert_ok(self.run_cli(payload(), host_home=root, apply=True))
                rules = (root / "AGENTS.md").read_bytes()
                self.assertIn(expected_rules("codex"), rules)
                self.assertNotIn(CUSTOM_TESTING.encode(), rules)
                scout = self.load_role(root / "agents" / "delegation-scout.toml")
                self.assertEqual((scout["model"], scout["model_reasoning_effort"]), ("acme/coder", "low"))
                self.assertIn("delegation-scout", scout["developer_instructions"])
                self.assertNotIn("旧自定义探索", scout["developer_instructions"])

    def test_malformed_nested_or_crossed_codex_blocks_are_rejected_without_writes(self):
        start = lambda tag: f"<!-- setup-model-delegation:{tag}:start -->\n".encode()
        end = lambda tag: f"<!-- setup-model-delegation:{tag}:end -->\n".encode()
        rules_block = block("rules", CUSTOM_RULES)
        bad_documents = {
            "missing-testing-end": rules_block + b"\n" + start("codex-testing") + "## 残缺\n".encode(),
            "nested-testing": block("rules", CUSTOM_RULES + "\n" + start("codex-testing").decode())
                              + b"\n" + block("codex-testing", CUSTOM_TESTING),
            "crossed": start("rules") + "## 旧协作\n".encode() + start("codex-testing")
                       + "## 旧测试\n".encode() + end("rules") + end("codex-testing"),
        }
        for name, document in bad_documents.items():
            with self.subTest(case=name):
                root = self.sandbox / "malformed" / name
                (root / "agents").mkdir(parents=True)
                (root / "agents" / "delegation-scout.toml").write_bytes(
                    managed_role("scout", "old/scout", "high", "保留原状"))
                (root / "AGENTS.md").write_bytes(document)
                before = snapshot(root)
                result = self.run_cli(payload(), host_home=root, apply=True)
                self.assertEqual(result.returncode, 1, msg=result.stdout + result.stderr)
                self.assertIn("配置失败", result.stderr)
                self.assertEqual(snapshot(root), before)


if __name__ == "__main__":
    unittest.main()
