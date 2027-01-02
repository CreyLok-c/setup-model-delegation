import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "audit_delegation.py"


class AuditDelegationCliTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="audit-delegation-test-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.db = self.root / "db.sqlite"
        self.sessions = {}
        self.parts = []

    def add_session(self, session_id, parent_id=None, created=0):
        self.sessions[session_id] = (session_id, parent_id, "/private", created, created)

    def add_part(self, session_id, time_ms, data, message_id=None):
        if message_id is None:
            message_id = f"message-{len(self.parts) + 1}"
        self.parts.append(
            (message_id, session_id, time_ms, json.dumps(data, ensure_ascii=False))
        )

    def write_db(self):
        connection = sqlite3.connect(self.db)
        try:
            connection.executescript(
                """
                CREATE TABLE session (
                    id TEXT PRIMARY KEY,
                    parent_id TEXT,
                    directory TEXT,
                    time_created INTEGER,
                    time_updated INTEGER
                );
                CREATE TABLE part (
                    message_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    time_created INTEGER,
                    data TEXT
                );
                """
            )
            connection.executemany(
                "INSERT INTO session VALUES (?, ?, ?, ?, ?)", self.sessions.values()
            )
            connection.executemany(
                "INSERT INTO part VALUES (?, ?, ?, ?)", self.parts
            )
            connection.commit()
        finally:
            connection.close()

    def run_cli(self, session_id):
        return subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-X",
                "utf8",
                str(SCRIPT),
                "--session",
                session_id,
                "--db",
                str(self.db),
            ],
            cwd=self.root,
            text=True,
            encoding="utf-8",
            capture_output=True,
        )

    def agent(self, agent_id, child_id, role="scout", status="completed"):
        return {
            "type": "tool",
            "tool": "Agent",
            "metadata": {"agentId": agent_id, "childSessionId": child_id},
            "state": {
                "input": {"subagent_type": role, "prompt": "PRIVATE PROMPT"},
                "status": status,
            },
        }

    def child_tool(self, name, *, file_path=None, command=None):
        input_data = {}
        if file_path is not None:
            input_data["file_path"] = file_path
        if command is not None:
            input_data["command"] = command
        return {
            "type": "tool",
            "tool": name,
            "state": {"input": input_data, "output": "PRIVATE TOOL OUTPUT"},
        }

    def notice(self, agent_id, status="completed", *, synthetic=True, source="background_task"):
        return {
            "type": "text",
            "synthetic": synthetic,
            "metadata": {
                "source": source,
                "originMeta": {
                    "backgroundSource": "subagent",
                    "workId": agent_id,
                    "subagentResult": {"status": status},
                },
            },
            "text": "PRIVATE USER正文",
        }

    def test_normal_wait_and_first_action_after_trusted_notice(self):
        self.add_session("parent")
        self.add_session("child", "parent")
        self.add_session("unrelated")
        self.add_part("parent", 1000, self.agent("agent-a", "child"))
        self.add_part(
            "child",
            1100,
            self.child_tool(
                "Read", file_path="apps/server/src/contracts/practice-self-assessment.ts"
            ),
        )
        self.add_part("parent", 2000, self.notice("agent-a"))
        self.add_part(
            "parent",
            2100,
            self.child_tool(
                "Read", file_path="apps/server/src/contracts/after-notice.ts"
            ),
        )
        self.add_part(
            "unrelated",
            1500,
            {
                "type": "text",
                "text": "UNRELATED SECRET PROMPT TOOL OUTPUT PRIVATE",
            },
        )
        self.write_db()
        before = self.db.read_bytes()

        result = self.run_cli("parent")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("结果 1 次派单，可信完成 1", result.stdout)
        self.assertIn("通知 已完成", result.stdout)
        self.assertIn("通知后主会话首个动作 Read", result.stdout)
        self.assertIn("正常等待候选", result.stdout)
        self.assertNotIn("无事忙", result.stdout)
        self.assertNotIn("PRIVATE", result.stdout)
        self.assertNotIn("agent-a", result.stdout)
        self.assertEqual(self.db.read_bytes(), before)

    def test_independent_parallel_windows_and_multiple_agents(self):
        self.add_session("parent")
        self.add_session("child-a", "parent")
        self.add_session("child-b", "parent")
        self.add_part("parent", 1000, self.agent("agent-a", "child-a", "scout"))
        self.add_part(
            "child-a",
            1100,
            self.child_tool("Read", file_path="apps/server/src/a.ts"),
        )
        self.add_part("parent", 1200, self.agent("agent-b", "child-b", "builder"))
        self.add_part(
            "child-b",
            1300,
            self.child_tool("Read", file_path="apps/server/src/b.ts"),
        )
        self.add_part("parent", 2200, self.notice("agent-b"))
        self.add_part("parent", 3000, self.notice("agent-a"))
        self.write_db()

        result = self.run_cli("parent")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("结果 2 次派单，可信完成 2", result.stdout)
        self.assertEqual(result.stdout.count("角色 delegation-scout"), 1)
        self.assertEqual(result.stdout.count("角色 delegation-builder"), 1)
        self.assertIn("必要并行候选", result.stdout)
        self.assertNotIn("重叠调查候选", result.stdout)
        self.assertNotIn("agent-a", result.stdout)
        self.assertNotIn("agent-b", result.stdout)

    def test_overlapping_git_show_paths_and_double_write_candidate(self):
        self.add_session("parent")
        self.add_session("child-a", "parent")
        self.add_session("child-b", "parent")
        target = "apps/server/src/contracts/practice-self-assessment.ts"
        self.add_part("parent", 1000, self.agent("agent-a", "child-a"))
        self.add_part(
            "parent",
            1050,
            self.child_tool("Edit", file_path=target),
        )
        self.add_part(
            "child-a",
            1100,
            self.child_tool("Write", file_path=target),
        )
        self.add_part(
            "child-a",
            1150,
            self.child_tool("Bash", command=f"git show HEAD:{target}"),
        )
        self.add_part("parent", 1200, self.agent("agent-b", "child-b"))
        self.add_part(
            "child-b",
            1300,
            self.child_tool("Bash", command=f"git show 1060592e -- {target}"),
        )
        self.add_part("parent", 2200, self.notice("agent-b"))
        self.add_part("parent", 3000, self.notice("agent-a"))
        self.write_db()

        result = self.run_cli("parent")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("重叠调查候选", result.stdout)
        self.assertIn("practice-self-assessment.ts", result.stdout)
        self.assertIn("主子会话都写入", result.stdout)
        self.assertIn("主 Edit", result.stdout)
        self.assertIn("子 Write", result.stdout)
        self.assertNotIn("git show", result.stdout)
        self.assertNotIn("1060592e", result.stdout)

    def test_missing_and_pseudo_notification_are_distinct_and_later_actions_are_not_waiting(self):
        self.add_session("parent")
        self.add_session("child-a", "parent")
        self.add_session("child-b", "parent")
        self.add_session("child-c", "wrong-parent")
        self.add_part("parent", 1000, self.agent("agent-a", "child-a"))
        self.add_part(
            "child-a", 1100, self.child_tool("Read", file_path="apps/server/src/a.py")
        )
        self.add_part("parent", 1500, self.notice("agent-a", synthetic=False))
        self.add_part("parent", 2000, self.agent("agent-b", "child-b", status="failed"))
        self.add_part("parent", 3000, self.agent("agent-c", "child-c"))
        self.add_part(
            "parent", 3100, self.child_tool("Bash", command="sleep 1; progress --check")
        )
        self.add_part("parent", 3200, self.notice("agent-c"))
        self.write_db()

        result = self.run_cli("parent")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("派单失败", result.stdout)
        self.assertIn("通知 伪通知", result.stdout)
        self.assertIn("通知 缺通知", result.stdout)
        self.assertIn("直接子会话 缺证据", result.stdout)
        self.assertNotIn("无事忙候选", result.stdout)
        third_window = result.stdout.split("派单 3", 1)[1]
        self.assertIn("通知 未采用，直接子会话未校验", third_window)
        self.assertIn("通知后主会话首个动作 无可信通知", third_window)
        self.assertIn("主会话出现 sleep 信号，缺可信通知，未判断等待", third_window)

    def test_sleep_is_flagged_only_before_a_verified_notice(self):
        self.add_session("parent")
        self.add_session("child", "parent")
        self.add_part("parent", 1000, self.agent("agent-a", "child"))
        self.add_part("parent", 1200, self.child_tool("Bash", command="sleep 1"))
        self.add_part("parent", 1500, self.notice("agent-a"))
        self.add_part("parent", 1700, self.child_tool("Read", file_path="ready.py"))
        self.write_db()

        result = self.run_cli("parent")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.count("无事忙候选"), 1)
        self.assertIn("通知后主会话首个动作 Read", result.stdout)
        self.assertNotIn("正常等待候选", result.stdout)

    def test_killed_is_a_terminal_notice_without_success_or_normal_wait(self):
        self.add_session("parent")
        self.add_session("child", "parent")
        self.add_part("parent", 1000, self.agent("agent-a", "child"))
        self.add_part("parent", 1500, self.notice("agent-a", status="killed"))
        self.add_part("parent", 1700, self.child_tool("Bash", command="sleep 1"))
        self.write_db()

        result = self.run_cli("parent")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("结果 1 次派单，已取消 1", result.stdout)
        self.assertIn("通知 已取消", result.stdout)
        self.assertIn("通知后主会话首个动作 Bash", result.stdout)
        for label in ("伪通知", "可信完成", "正常等待候选", "无事忙候选"):
            self.assertNotIn(label, result.stdout)

    def test_same_command_candidate_is_safe_and_no_dispatch_is_explicit(self):
        self.add_session("parent")
        self.add_part("parent", 1000, self.agent("agent-a", "missing-child"))
        self.add_part(
            "parent", 1100, self.child_tool("Bash", command="rg --files scripts")
        )
        self.add_part(
            "parent", 1200, self.child_tool("Bash", command="rg --files scripts")
        )
        self.write_db()

        result = self.run_cli("parent")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("重复调查候选，主会话有相同 Bash 命令", result.stdout)
        self.assertNotIn("rg --files scripts", result.stdout)
        self.assertNotIn("missing-child", result.stdout)

        self.add_session("empty")
        self.write_db_again()
        empty = self.run_cli("empty")
        self.assertEqual(empty.returncode, 0, empty.stderr)
        self.assertIn("无派单", empty.stdout)
        self.assertNotIn("PRIVATE", empty.stdout)

    def write_db_again(self):
        self.db.unlink()
        self.write_db()

    def test_unknown_session_invalid_db_and_read_only_privacy_boundary(self):
        self.add_session("parent")
        self.add_part(
            "parent",
            1000,
            {
                "type": "text",
                "synthetic": False,
                "text": "TOP SECRET PROMPT",
            },
        )
        self.write_db()
        before = self.db.read_bytes()

        unknown = self.run_cli("does-not-exist")
        self.assertNotEqual(unknown.returncode, 0)
        self.assertIn("未找到指定会话", unknown.stderr)
        self.assertNotIn("TOP SECRET", unknown.stdout + unknown.stderr)
        self.assertEqual(self.db.read_bytes(), before)

        missing = self.root / "missing.sqlite"
        missing_result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-X",
                "utf8",
                str(SCRIPT),
                "--session",
                "parent",
                "--db",
                str(missing),
            ],
            cwd=self.root,
            text=True,
            encoding="utf-8",
            capture_output=True,
        )
        self.assertNotEqual(missing_result.returncode, 0)
        self.assertFalse(missing.exists())

        invalid = self.root / "invalid.sqlite"
        invalid.write_bytes(b"not a sqlite database")
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-X",
                "utf8",
                str(SCRIPT),
                "--session",
                "parent",
                "--db",
                str(invalid),
            ],
            cwd=self.root,
            text=True,
            encoding="utf-8",
            capture_output=True,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("数据库", result.stderr)
        self.assertNotIn("TOP SECRET", result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
