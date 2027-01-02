from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sqlite3
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


DEFAULT_DB = "~/.zcode/cli/db/db.sqlite"
ROLE_ALIASES = {
    "architect": "delegation-architect",
    "scout": "delegation-scout",
    "builder": "delegation-builder",
    "delegation-architect": "delegation-architect",
    "delegation-scout": "delegation-scout",
    "delegation-builder": "delegation-builder",
}
KNOWN_TOOLS = frozenset({"Agent", "Read", "Bash", "Edit", "Write", "Glob", "Grep"})
WRITE_TOOLS = frozenset({"Edit", "Write"})
FAILURE_STATES = frozenset({"failed", "error", "cancelled", "canceled"})
NOTIFICATION_STATES = {
    "completed": "已完成",
    "failed": "失败",
    "error": "失败",
    "cancelled": "已取消",
    "canceled": "已取消",
    "killed": "已取消",
}
CODE_SUFFIXES = frozenset(
    {
        ".c",
        ".cc",
        ".cpp",
        ".cs",
        ".go",
        ".h",
        ".hpp",
        ".java",
        ".js",
        ".jsx",
        ".kt",
        ".m",
        ".php",
        ".py",
        ".rb",
        ".rs",
        ".swift",
        ".ts",
        ".tsx",
        ".vue",
    }
)
SAFE_ID = re.compile(r"[A-Za-z0-9_-]{1,256}")
SAFE_BASENAME = re.compile(r"[A-Za-z0-9._-]{1,160}")
SLEEP_COMMAND = re.compile(r"(?:^|[;&|]\s*|\b(?:then|do)\s+)sleep(?:\s|$)")
GIT_SHOW_REV_PATH = re.compile(r"^git\s+show\s+[^\s]+:([^\s]+)$")
GIT_SHOW_SEPARATOR = re.compile(r"^git\s+show\s+[^\s]+\s+--\s+([^\s]+)$")


class AuditError(Exception):
    pass


@dataclass(frozen=True)
class Part:
    message_id: str
    time_ms: int | None
    order: int
    data: dict[str, Any] | None

    @property
    def key(self) -> tuple[int, int]:
        return (self.time_ms if self.time_ms is not None else -1, self.order)


@dataclass(frozen=True)
class Notice:
    part: Part
    status: str


@dataclass(frozen=True)
class ToolEvidence:
    actor: str
    name: str
    time_ms: int
    order: int
    message_id: str
    paths: tuple[tuple[str, str], ...]
    command_signature: str | None
    wait_kind: str | None

    @property
    def key(self) -> tuple[int, int]:
        return (self.time_ms, self.order)

    @property
    def write_kind(self) -> str | None:
        return self.name if self.name in WRITE_TOOLS else None


@dataclass
class DispatchWindow:
    number: int
    part: Part
    role: str
    agent_id: str | None
    child_id: str | None
    emitted_status: str
    child_valid: bool = False
    notice: Notice | None = None
    unverified_notice: Notice | None = None
    pseudo_notice: bool = False
    parent_tools: list[ToolEvidence] = field(default_factory=list)
    child_tools: list[ToolEvidence] = field(default_factory=list)
    first_action: ToolEvidence | None = None
    signals: list[str] = field(default_factory=list)


@dataclass
class AuditReport:
    dispatches: list[DispatchWindow]
    global_signals: list[str]


def normalize_identifier(value: Any) -> str | None:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    text = str(value)
    if not text or len(text) > 512 or any(ord(char) < 32 for char in text):
        return None
    return text


def short_message_id(value: Any) -> str | None:
    text = normalize_identifier(value)
    if text is None or SAFE_ID.fullmatch(text) is None:
        return None
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]


def parse_time_ms(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, float):
        if not math.isfinite(value) or value < 0:
            return None
        return int(value)
    if isinstance(value, str) and re.fullmatch(r"\d+", value):
        return int(value)
    return None


def format_time(time_ms: int | None) -> str:
    if time_ms is None:
        return "时间无效"
    try:
        value = datetime.fromtimestamp(time_ms / 1000, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return "时间无效"
    return value.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def parse_json_object(value: Any) -> dict[str, Any] | None:
    if isinstance(value, bytes):
        try:
            value = value.decode("utf-8")
        except UnicodeDecodeError:
            return None
    if not isinstance(value, str):
        return None
    try:
        parsed = json.loads(value)
    except (json.JSONDecodeError, TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


def nested_dict(value: Any, key: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    child = value.get(key)
    return child if isinstance(child, dict) else {}


def code_path(value: Any) -> tuple[str, str] | None:
    if not isinstance(value, str) or not value or len(value) > 2048:
        return None
    value = value.strip().replace("\\", "/")
    if not value or "\n" in value or "\r" in value or value.startswith("file://"):
        return None
    pieces = [piece for piece in value.split("/") if piece not in {"", "."}]
    if not pieces or ".." in pieces:
        return None
    basename = pieces[-1]
    if SAFE_BASENAME.fullmatch(basename) is None:
        return None
    if Path(basename).suffix.casefold() not in CODE_SUFFIXES:
        return None
    return "/".join(pieces).casefold(), basename


def git_show_paths(command: str) -> list[tuple[str, str]]:
    match = GIT_SHOW_REV_PATH.fullmatch(command) or GIT_SHOW_SEPARATOR.fullmatch(command)
    if match is None:
        return []
    path = code_path(match.group(1))
    return [path] if path is not None else []


def normalize_command(command: Any) -> tuple[str | None, str | None]:
    if not isinstance(command, str) or not command or len(command) > 4096:
        return None, None
    normalized = re.sub(r"\s+", " ", command).strip()
    if not normalized:
        return None, None
    signature = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    wait_kind = "sleep" if SLEEP_COMMAND.search(normalized.casefold()) else None
    return signature, wait_kind


def parse_tool_evidence(part: Part, actor: str) -> ToolEvidence | None:
    data = part.data
    if not isinstance(data, dict) or data.get("type") != "tool":
        return None
    raw_name = data.get("tool")
    if not isinstance(raw_name, str) or part.time_ms is None:
        return None
    name = raw_name if raw_name in KNOWN_TOOLS else "其他工具"
    input_data = nested_dict(nested_dict(data, "state"), "input")
    paths: list[tuple[str, str]] = []
    direct_path = code_path(input_data.get("file_path"))
    if direct_path is not None:
        paths.append(direct_path)
    command_signature = None
    wait_kind = None
    if raw_name == "Bash":
        command = input_data.get("command")
        command_signature, wait_kind = normalize_command(command)
        if isinstance(command, str):
            paths.extend(git_show_paths(re.sub(r"\s+", " ", command).strip()))
    unique_paths = tuple(dict.fromkeys(paths))
    return ToolEvidence(
        actor=actor,
        name=name,
        time_ms=part.time_ms,
        order=part.order,
        message_id=part.message_id,
        paths=unique_paths,
        command_signature=command_signature,
        wait_kind=wait_kind,
    )


def parse_agent_dispatch(part: Part) -> tuple[str, str | None, str | None, str] | None:
    data = part.data
    if not isinstance(data, dict) or data.get("type") != "tool" or data.get("tool") != "Agent":
        return None
    metadata = nested_dict(data, "metadata")
    state = nested_dict(data, "state")
    input_data = nested_dict(state, "input")
    raw_role = input_data.get("subagent_type")
    role = ROLE_ALIASES.get(raw_role, "未知角色")
    agent_id = normalize_identifier(metadata.get("agentId"))
    child_id = normalize_identifier(metadata.get("childSessionId"))
    status = state.get("status")
    if status == "completed":
        emitted_status = "已发出"
    elif isinstance(status, str) and status in FAILURE_STATES:
        emitted_status = "派单失败"
    else:
        emitted_status = "缺证据"
    return role, agent_id, child_id, emitted_status


def parse_notice_candidate(part: Part, agent_id: str) -> tuple[Notice | None, bool]:
    data = part.data
    if not isinstance(data, dict) or data.get("type") != "text":
        return None, False
    metadata = nested_dict(data, "metadata")
    origin = nested_dict(metadata, "originMeta")
    work_id = normalize_identifier(origin.get("workId"))
    if work_id != agent_id:
        return None, False
    if (
        data.get("synthetic") is True
        and metadata.get("source") == "background_task"
        and origin.get("backgroundSource") == "subagent"
    ):
        result = nested_dict(origin, "subagentResult")
        raw_status = result.get("status")
        if isinstance(raw_status, str) and raw_status in NOTIFICATION_STATES and part.time_ms is not None:
            return Notice(part, NOTIFICATION_STATES[raw_status]), False
    return None, True


def read_parts(connection: sqlite3.Connection, session_id: Any) -> list[Part]:
    rows = connection.execute(
        "SELECT message_id, time_created, data "
        "FROM part WHERE session_id = ? ORDER BY time_created, rowid",
        (session_id,),
    ).fetchall()
    parts = []
    for order, row in enumerate(rows):
        parts.append(
            Part(
                message_id=normalize_identifier(row[0]) or "",
                time_ms=parse_time_ms(row[1]),
                order=order,
                data=parse_json_object(row[2]),
            )
        )
    return parts


def path_matches(first: str, second: str) -> bool:
    return (
        first == second
        or first.endswith("/" + second)
        or second.endswith("/" + first)
    )


def matching_paths(first: list[ToolEvidence], second: list[ToolEvidence]) -> list[str]:
    names: set[str] = set()
    for left in first:
        for left_key, left_name in left.paths:
            for right in second:
                for right_key, right_name in right.paths:
                    if path_matches(left_key, right_key):
                        names.add(left_name if len(left_name) <= len(right_name) else right_name)
    return sorted(names)


def evidence_text(evidence: list[ToolEvidence]) -> str:
    if not evidence:
        return "无"
    rendered = []
    for item in evidence[:24]:
        message = short_message_id(item.message_id)
        suffix = f" 消息{message}" if message else ""
        rendered.append(f"{item.name} {format_time(item.time_ms)}{suffix}")
    remaining = len(evidence) - len(rendered)
    if remaining:
        rendered.append(f"其余{remaining}项")
    return "、".join(rendered)


def write_names(evidence: list[ToolEvidence]) -> set[str]:
    return {item.name for item in evidence if item.write_kind is not None}


def command_duplicates(evidence: list[ToolEvidence]) -> bool:
    commands = Counter(
        item.command_signature
        for item in evidence
        if item.name == "Bash" and item.command_signature is not None
    )
    return any(count > 1 for count in commands.values())


def interval(window: DispatchWindow) -> tuple[int, int] | None:
    if window.part.time_ms is None or window.notice is None or window.notice.part.time_ms is None:
        return None
    return window.part.time_ms, window.notice.part.time_ms


def intervals_overlap(first: DispatchWindow, second: DispatchWindow) -> bool:
    left = interval(first)
    right = interval(second)
    if left is None or right is None:
        return False
    return left[0] < right[1] and right[0] < left[1]


def find_notices(parts: list[Part], windows: list[DispatchWindow]) -> None:
    candidates: dict[str, list[tuple[Part, Notice | None, bool]]] = {}
    for window in windows:
        if window.agent_id is None:
            continue
        entries = candidates.setdefault(window.agent_id, [])
        for part in parts:
            notice, pseudo = parse_notice_candidate(part, window.agent_id)
            if notice is not None or pseudo:
                entries.append((part, notice, pseudo))
    used: set[tuple[int, int]] = set()
    for window in windows:
        if window.agent_id is None:
            continue
        entries = candidates.get(window.agent_id, [])
        for part, notice, pseudo in entries:
            if part.key < window.part.key or part.key in used:
                continue
            if notice is not None:
                if window.child_valid:
                    window.notice = notice
                else:
                    window.unverified_notice = notice
                used.add(part.key)
                break
            if pseudo:
                window.pseudo_notice = True


def build_windows(
    parent_parts: list[Part],
    child_parts_by_id: dict[str, list[Part]],
    child_ids: dict[str, bool],
) -> list[DispatchWindow]:
    windows: list[DispatchWindow] = []
    for part in parent_parts:
        parsed = parse_agent_dispatch(part)
        if parsed is None:
            continue
        role, agent_id, child_id, emitted_status = parsed
        windows.append(
            DispatchWindow(
                number=len(windows) + 1,
                part=part,
                role=role,
                agent_id=agent_id,
                child_id=child_id,
                emitted_status=emitted_status,
                child_valid=bool(child_id and child_ids.get(child_id)),
            )
        )
    find_notices(parent_parts, windows)
    parent_tools = [
        evidence
        for part in parent_parts
        if (evidence := parse_tool_evidence(part, "主会话")) is not None
    ]
    for index, window in enumerate(windows):
        start = window.part.key
        next_start = windows[index + 1].part.key if index + 1 < len(windows) else None
        end = window.notice.part.key if window.notice is not None else next_start
        if end is None:
            end = max(
                [item.key for item in parent_tools if item.key >= start]
                + [start]
            )
        if window.notice is not None:
            window.parent_tools = [
                item for item in parent_tools if start <= item.key <= end
            ]
        elif next_start is not None:
            window.parent_tools = [
                item for item in parent_tools if start <= item.key < next_start
            ]
        else:
            window.parent_tools = [
                item for item in parent_tools if start <= item.key <= end
            ]
        window.parent_tools = [
            item for item in window.parent_tools if item.order != window.part.order
        ]
        if window.child_id and window.child_valid:
            child_tools = [
                evidence
                for part in child_parts_by_id.get(window.child_id, [])
                if (evidence := parse_tool_evidence(part, "子会话")) is not None
            ]
            if window.part.time_ms is not None:
                if window.notice is not None and window.notice.part.time_ms is not None:
                    child_tools = [
                        item
                        for item in child_tools
                        if window.part.time_ms <= item.time_ms <= window.notice.part.time_ms
                    ]
                elif next_start is not None:
                    child_tools = [
                        item
                        for item in child_tools
                        if window.part.time_ms <= item.time_ms < next_start[0]
                    ]
                else:
                    child_tools = [
                        item for item in child_tools if window.part.time_ms <= item.time_ms
                    ]
            window.child_tools = child_tools
        if window.notice is not None:
            after = [item for item in parent_tools if item.key > window.notice.part.key]
            window.first_action = after[0] if after else None
        add_window_signals(window)
    return windows


def add_window_signals(window: DispatchWindow) -> None:
    wait_kinds = {item.wait_kind for item in window.parent_tools if item.wait_kind}
    if "sleep" in wait_kinds:
        if window.notice is None:
            window.signals.append("主会话出现 sleep 信号，缺可信通知，未判断等待")
        else:
            window.signals.append("无事忙候选，主会话出现 sleep，需复核")
    if command_duplicates(window.parent_tools):
        window.signals.append("重复调查候选，主会话有相同 Bash 命令，需复核")
    same_paths = matching_paths(window.parent_tools, window.child_tools)
    if same_paths:
        rendered = "、".join(same_paths)
        window.signals.append(f"重复调查候选，主子会话接触同一代码文件 {rendered}，需复核")
        parent_writes = [item for item in window.parent_tools if item.write_kind]
        child_writes = [item for item in window.child_tools if item.write_kind]
        write_paths = matching_paths(parent_writes, child_writes)
        if write_paths:
            window.signals.append(
                "主子会话都写入 "
                f"{'、'.join(write_paths)}，主 {'、'.join(sorted(write_names(parent_writes)))}，"
                f"子 {'、'.join(sorted(write_names(child_writes)))}，需复核"
            )
    if (
        window.notice is not None
        and window.notice.status == "已完成"
        and window.child_valid
        and not window.parent_tools
        and not window.signals
    ):
        window.signals.append("正常等待候选，通知前主会话无工具动作，需复核")


def add_global_signals(windows: list[DispatchWindow]) -> list[str]:
    signals: list[str] = []
    for left_index, left in enumerate(windows):
        for right in windows[left_index + 1 :]:
            if not intervals_overlap(left, right):
                continue
            overlap = matching_paths(left.child_tools, right.child_tools)
            if overlap:
                rendered = "、".join(overlap)
                signals.append(
                    f"重叠调查候选，并行窗口接触同一代码文件 {rendered}，需复核"
                )
            elif (
                left.child_valid
                and right.child_valid
                and left.child_tools
                and right.child_tools
                and left.role != "未知角色"
                and right.role != "未知角色"
            ):
                signals.append("必要并行候选，窗口重叠且子会话代码文件信号独立，需复核")
    return list(dict.fromkeys(signals))


def open_read_only_snapshot(db_path: Path) -> sqlite3.Connection:
    try:
        uri = db_path.resolve().as_uri() + "?mode=ro"
    except (OSError, ValueError) as error:
        raise AuditError("数据库路径无效，无法只读打开。") from error
    try:
        connection = sqlite3.connect(uri, uri=True)
    except sqlite3.Error as error:
        raise AuditError("数据库不存在或无法以只读方式打开。") from error
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only = ON")
        connection.execute("BEGIN")
        return connection
    except sqlite3.Error as error:
        connection.close()
        raise AuditError("数据库无法建立只读快照。") from error


def load_report(db_path: Path, session_id: str) -> AuditReport:
    if not session_id:
        raise AuditError("会话 ID 不能为空。")
    connection = open_read_only_snapshot(db_path)
    try:
        try:
            parent = connection.execute(
                "SELECT id FROM session WHERE id = ? LIMIT 1", (session_id,)
            ).fetchone()
        except sqlite3.OperationalError as error:
            raise AuditError("数据库结构不兼容，缺少 session 表或 id 字段。") from error
        if parent is None:
            raise AuditError("未找到指定会话。")
        parent_id = parent["id"]
        try:
            parent_parts = read_parts(connection, parent_id)
        except sqlite3.OperationalError as error:
            raise AuditError("数据库结构不兼容，缺少 part 表或字段。") from error
        raw_dispatches = []
        for part in parent_parts:
            parsed = parse_agent_dispatch(part)
            if parsed is not None:
                raw_dispatches.append((part, parsed))
        child_rows: dict[str, Any] = {}
        child_valid: dict[str, bool] = {}
        for _, (_, _, child_id, _) in raw_dispatches:
            if child_id is None or child_id in child_valid:
                continue
            try:
                child = connection.execute(
                    "SELECT id FROM session WHERE id = ? AND parent_id = ? LIMIT 1",
                    (child_id, parent_id),
                ).fetchone()
            except sqlite3.OperationalError as error:
                raise AuditError("数据库结构不兼容，无法校验直接子会话。") from error
            child_valid[child_id] = child is not None
            if child is not None:
                child_rows[child_id] = child["id"]
        child_parts_by_id: dict[str, list[Part]] = {}
        for child_id, is_valid in child_valid.items():
            if not is_valid:
                continue
            try:
                child_parts_by_id[child_id] = read_parts(connection, child_rows[child_id])
            except sqlite3.OperationalError as error:
                raise AuditError("数据库结构不兼容，缺少子会话 part 字段。") from error
        windows = build_windows(parent_parts, child_parts_by_id, child_valid)
        return AuditReport(windows, add_global_signals(windows))
    except AuditError:
        raise
    except sqlite3.DatabaseError as error:
        raise AuditError("数据库不可读。") from error
    finally:
        try:
            connection.rollback()
        finally:
            connection.close()


def overall_label(windows: list[DispatchWindow]) -> str:
    if not windows:
        return "无派单"
    failed = sum(window.emitted_status == "派单失败" for window in windows)
    missing = sum(
        window.emitted_status == "缺证据"
        or not window.child_valid
        or window.role == "未知角色"
        or (window.notice is None and not window.pseudo_notice)
        for window in windows
    )
    pseudo = sum(
        window.notice is None
        and window.unverified_notice is None
        and window.pseudo_notice
        for window in windows
    )
    completed = sum(window.notice is not None and window.notice.status == "已完成" for window in windows)
    parts = [f"{len(windows)} 次派单"]
    if failed:
        parts.append(f"派单失败 {failed}")
    if missing:
        parts.append(f"缺证据 {missing}")
    if pseudo:
        parts.append(f"伪通知 {pseudo}")
    if completed:
        parts.append(f"可信完成 {completed}")
    cancelled = sum(window.notice is not None and window.notice.status == "已取消" for window in windows)
    if cancelled:
        parts.append(f"已取消 {cancelled}")
    return "，".join(parts)


def render_report(report: AuditReport) -> str:
    lines = ["会话审计", f"结果 {overall_label(report.dispatches)}"]
    if not report.dispatches:
        lines.append("没有发现 Agent 派单记录。")
        return "\n".join(lines) + "\n"
    lines.append("说明 Agent 的 completed 只计为发出，直接子会话和可信通知分别核验。")
    for window in report.dispatches:
        lines.extend(
            [
                f"派单 {window.number}",
                f"角色 {window.role}",
                f"起点 {format_time(window.part.time_ms)}",
                f"派单状态 {window.emitted_status}",
                f"直接子会话 {'已校验' if window.child_valid else '缺证据'}",
            ]
        )
        if window.notice is not None:
            lines.append(
                f"通知 {window.notice.status} {format_time(window.notice.part.time_ms)}"
            )
        elif window.unverified_notice is not None:
            lines.append("通知 未采用，直接子会话未校验")
        elif window.pseudo_notice:
            lines.append("通知 伪通知，未纳入窗口")
        else:
            lines.append("通知 缺通知")
        lines.append(f"主会话工具 {evidence_text(window.parent_tools)}")
        lines.append(f"子会话工具 {evidence_text(window.child_tools)}")
        if window.notice is not None:
            if window.first_action is None:
                lines.append("通知后主会话首个动作 无工具动作")
            else:
                message = short_message_id(window.first_action.message_id)
                suffix = f" 消息{message}" if message else ""
                lines.append(
                    "通知后主会话首个动作 "
                    f"{window.first_action.name} {format_time(window.first_action.time_ms)}{suffix}"
                )
        else:
            lines.append("通知后主会话首个动作 无可信通知")
        lines.extend(f"窗口信号 {signal}" for signal in window.signals)
    lines.extend(f"总体信号 {signal}" for signal in report.global_signals)
    return "\n".join(lines) + "\n"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="只读审计一个 ZCode 会话的派单窗口。")
    parser.add_argument("--session", required=True, help="会话 ID")
    parser.add_argument("--db", default=DEFAULT_DB, help="SQLite 数据库路径")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        report = load_report(Path(args.db).expanduser(), args.session)
        sys.stdout.write(render_report(report))
        return 0
    except AuditError as error:
        print(f"审计失败 {error}", file=sys.stderr)
        return 1
    except OSError:
        print("审计失败 数据库不可读。", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
