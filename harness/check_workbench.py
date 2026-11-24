#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
check_workbench.py — Harness 工作台 SSOT 派生视图守门工具（project-harness 通用版）

设计原则（Soft Rule → Structural Constraint → Automated Check）：
工作台是 View / 投影，不是 Memory / 事实存储层。本脚本用固定字段、条目数与长度上限
把"多写、乱写"在结构上堵住，并核对工作台与目录、文件之间的一致性，杜绝事实副本、
幽灵施工单与状态漂移。

用法：
    python check_workbench.py                       # 根目录取脚本所在目录的父目录
    python check_workbench.py <项目根目录>
    python check_workbench.py <项目根目录> --max-bytes 12288 --json

退出码：0 = 通过（允许有 WARN）；1 = 存在不合规项；2 = 用法或环境错误。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

# Windows 控制台中文输出不崩溃（首句设置编码，不依赖系统代码页）
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

MAX_WORKBENCH_BYTES = 8192
MAX_FOCUS_COUNT = 3
MAX_ROW_CHARS = 200
ALLOWED_P_STATUSES = {"进行中", "等待验收", "阻塞", "暂缓", "完成"}
REQUIRED_SECTIONS = (
    "项目信息",
    "当前焦点",
    "工作认领",
    "P 索引",
    "开放 Issue",
    "项目级决定",
    "待办",
)
P_INDEX_HEADER = ["P", "问题域", "状态", "一句话当前事实", "一句话下一步"]
PLACEHOLDER_CELLS = {"—", "-", "无", "暂无", "无活动任务", "无活动施工", "无开放 Issue", ""}


class WorkbenchChecker:
    def __init__(self, root: Path, max_bytes: int = MAX_WORKBENCH_BYTES):
        self.root = root
        self.workbench = root / "harness" / "工作台.md"
        self.p_dir = root / "harness" / "工作线程"
        self.w_dir = root / "harness" / "施工中"
        self.issue_dir = root / "harness" / "Issue"
        self.max_bytes = max_bytes
        self.errors: list[str] = []
        self.warnings: list[str] = []
        self.passes: list[str] = []

    def error(self, msg: str) -> None:
        self.errors.append(msg)

    def warn(self, msg: str) -> None:
        self.warnings.append(msg)

    def ok(self, msg: str) -> None:
        self.passes.append(msg)

    # ---------- 基础工具 ----------

    @staticmethod
    def split_table_row(row: str) -> list[str]:
        """切分表格行：忽略 [[...]] 内部与 \\| 转义的管道符。"""
        parts: list[str] = []
        current: list[str] = []
        in_wikilink = False
        s = row.strip()
        i = 0
        while i < len(s):
            two = s[i : i + 2]
            if two == "[[":
                in_wikilink = True
                current.append("[[")
                i += 2
            elif two == "]]":
                in_wikilink = False
                current.append("]]")
                i += 2
            elif two == "\\|" and i + 2 <= len(s):
                current.append("|")
                i += 2
            elif s[i] == "|" and not in_wikilink:
                parts.append("".join(current).strip())
                current = []
                i += 1
            else:
                current.append(s[i])
                i += 1
        if current:
            parts.append("".join(current).strip())
        if parts and parts[0] == "":
            parts.pop(0)
        if parts and parts[-1] == "":
            parts.pop()
        return parts

    def section(self, content: str, name: str) -> str | None:
        match = re.search(
            r"##\s*" + re.escape(name) + r"[^\n]*\n(.*?)(?=\n##\s|\Z)",
            content,
            flags=re.DOTALL,
        )
        return match.group(1) if match else None

    @staticmethod
    def table_lines(text: str) -> list[str]:
        return [ln.strip() for ln in text.splitlines() if ln.strip().startswith("|")]

    @staticmethod
    def md_dir_files(folder: Path) -> set[str]:
        if not folder.is_dir():
            return set()
        return {
            f.stem for f in folder.glob("*.md") if f.name.lower() != "readme.md"
        }

    # ---------- 各项检查 ----------

    def check_size(self, raw_bytes: bytes) -> None:
        size = len(raw_bytes)
        if size > self.max_bytes:
            self.error(
                f"[体积超限] 工作台 {size} 字节 > 护栏 {self.max_bytes} 字节。"
                f"工作台是可丢弃可重建的派生视图，超预算通常意味着施工细节、测试日志或历史流水回灌。"
            )
        else:
            self.ok(f"工作台体积 {size} / {self.max_bytes} 字节")

    def check_encoding(self, path: Path) -> None:
        raw = path.read_bytes()
        if raw.startswith(b"\xef\xbb\xbf"):
            self.error("[编码] 工作台含 UTF-8 BOM，应保存为 UTF-8 无 BOM。")
            return
        try:
            raw.decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            self.error(f"[编码] 工作台不是严格 UTF-8：{exc}")
            return
        self.ok("工作台为 UTF-8 无 BOM")

    def check_sections(self, content: str) -> None:
        missing = [name for name in REQUIRED_SECTIONS if self.section(content, name) is None]
        legacy = [name for name in ("当前任务", "最新交付", "变更记录") if name in content]
        if missing:
            self.error(f"[结构缺失] 工作台缺少固定章节：{missing}")
        if legacy:
            self.error(
                f"[旧结构] 检测到非派生视图章节 {legacy}。SSOT 契约下这些内容属于 P/W，"
                f"应逐段回流后从工作台删除。"
            )
        if not missing and not legacy:
            self.ok(f"固定章节齐备且无历史类章节（{len(REQUIRED_SECTIONS)} 段）")

    def check_completed_cemetery(self, content: str) -> None:
        done = re.findall(r"^-\s*\[x\]\s*(.*)$", content, flags=re.MULTILINE)
        if done:
            self.error(
                f"[历史坟场] 工作台存在 {len(done)} 条已完成 `- [x]` 记录。"
                f"完成事实应回流对应 P 的验收条件/已验证事实，并从工作台直接移除。"
            )
        else:
            self.ok("无已完成历史清单堆积 (- [x])")

    def check_focus(self, content: str) -> None:
        text = self.section(content, "当前焦点") or ""
        items = [
            ln.strip()
            for ln in text.splitlines()
            if ln.strip().startswith("- ") or re.match(r"^\d+\.\s+", ln.strip())
        ]
        if len(items) > MAX_FOCUS_COUNT:
            self.error(
                f"[焦点过多] 当前焦点 {len(items)} 条 > 上限 {MAX_FOCUS_COUNT} 条。"
                f"焦点是“此刻最该看的三件事”，不是任务总表。"
            )
        elif not items:
            self.warn("[提示] 当前焦点为空")
        else:
            self.ok(f"当前焦点 {len(items)} / {MAX_FOCUS_COUNT} 条")

    def _check_registration_1to1(
        self, content: str, section_name: str, disk_items: set[str], kind: str, id_pattern: str
    ) -> None:
        text = self.section(content, section_name)
        if text is None:
            return
        lines = self.table_lines(text)
        registered: set[str] = set()
        for line in lines[2:] if len(lines) >= 2 else []:
            cols = self.split_table_row(line)
            if not cols:
                continue
            cell = cols[0]
            found = re.findall(id_pattern, cell)
            if found:
                registered.update(found)
            elif cell not in PLACEHOLDER_CELLS:
                link = re.search(r"\[\[([^\]|]+)(?:\|[^\]]+)?\]\]", cell)
                name = Path(link.group(1)).name if link else Path(cell).name
                if name:
                    registered.add(name)

        ghost = {r for r in registered if not any(r in d for d in disk_items)}
        orphan = {d for d in disk_items if not any(r in d for r in registered)}
        if ghost:
            self.error(f"[幽灵 {kind}] 工作台登记但目录中不存在对应文件：{sorted(ghost)}")
        if orphan:
            self.error(f"[遗漏 {kind}] 目录中存在但工作台未登记：{sorted(orphan)}")
        if not ghost and not orphan:
            self.ok(f"{kind} 与目录 1:1 一致（活动 {len(registered)} 个）")

    def check_w(self, content: str) -> None:
        self._check_registration_1to1(
            content, "工作认领", self.md_dir_files(self.w_dir), "施工单 W", r"W-\d{8}-\d+"
        )

    def check_issue(self, content: str) -> None:
        self._check_registration_1to1(
            content,
            "开放 Issue",
            self.md_dir_files(self.issue_dir),
            "Issue",
            r"ISSUE-\d{8}-\d+",
        )

    def check_p_index(self, content: str) -> None:
        text = self.section(content, "P 索引")
        if text is None:
            return
        lines = self.table_lines(text)
        if len(lines) < 2:
            self.error("[表格缺失] P 索引缺少表格或表头")
            return
        header = self.split_table_row(lines[0])
        if header != P_INDEX_HEADER:
            self.error(
                f"[表头不合规] P 索引表头期望 {P_INDEX_HEADER}，实际 {header}。"
                f"派生视图不允许“当前阶段/验收入口/最近证据”等事实存储列，它们属于 P。"
            )
        rows = lines[2:]
        real_rows = []
        for idx, row in enumerate(rows, start=1):
            head_cells = self.split_table_row(row)
            if head_cells and head_cells[0] in PLACEHOLDER_CELLS:
                continue  # 模板占位行（—）不参与字段与状态校验
            real_rows.append(row)
            if len(row) > MAX_ROW_CHARS:
                self.error(
                    f"[行长超限] P 索引第 {idx} 行 {len(row)} 字符 > {MAX_ROW_CHARS}：{row}"
                )
            cols = self.split_table_row(row)
            if len(cols) >= 3 and cols[2] not in ALLOWED_P_STATUSES:
                self.error(
                    f"[状态非法] P 索引第 {idx} 行状态“{cols[2]}”不在允许集合 "
                    f"{sorted(ALLOWED_P_STATUSES)} 内"
                )
            if cols:
                for pid in re.findall(r"P-[0-9A-Za-z\u4e00-\u9fff-]*\d+", cols[0]):
                    if not list(self.p_dir.glob(f"{pid}*.md")):
                        self.error(f"[缺失 P 文件] 工作台引用 {pid}，但 {self.p_dir} 下无对应文件")
        if not any(e.startswith(("[行长超限]", "[表头不合规]", "[状态非法]", "[缺失 P 文件]")) for e in self.errors):
            self.ok(f"P 索引结构与行预算合规（{len(real_rows)} 条）")

    def check_dec_rows(self, content: str) -> None:
        text = self.section(content, "项目级决定")
        if text is None:
            return
        lines = self.table_lines(text)
        rows = [
            row
            for row in lines[2:]
            if not (self.split_table_row(row) and self.split_table_row(row)[0] in PLACEHOLDER_CELLS)
        ]
        over = [(i, len(r)) for i, r in enumerate(rows, start=1) if len(r) > MAX_ROW_CHARS]
        if over:
            detail = "；".join(f"第 {i} 行 {n} 字符" for i, n in over)
            self.error(
                f"[决定行超限] 项目级决定每行应为一句话结论 + 适用范围 + 证据指针（≤{MAX_ROW_CHARS} 字符）。"
                f"完整语义（理由、参数、允许差异）唯一归属对应 P 的已确认决定或 docs 规范：{detail}"
            )
        else:
            self.ok(f"项目级决定行预算合规（{len(rows)} 条）")

    def check_links(self, content: str) -> None:
        broken: list[str] = []
        for link in re.findall(r"\[\[([^\]]+)\]\]", content):
            target = link.split("|")[0].strip()
            if not target:
                continue
            if (self.root / target).exists() or (self.root / f"{target}.md").exists():
                continue
            if list(self.root.rglob(f"{Path(target).name}.md")):
                continue
            broken.append(f"[[{link}]]")
        for text, target in re.findall(r"\[([^\]]+)\]\(([^)]+)\)", content):
            t = target.strip().strip("<>")
            if re.match(r"^(https?:|mailto:|#)", t):
                continue
            relative = t.split("#")[0]
            if not relative:
                continue
            candidate = (self.workbench.parent / relative).resolve()
            if candidate.exists() or Path(relative).is_absolute():
                continue
            if (self.root / relative).exists():
                continue
            broken.append(f"[{text}]({target})")
        if broken:
            self.error(f"[失效链接] 工作台存在无效引用：{broken}")
        else:
            self.ok("内部链接与双链有效")

    def check_evidence_paths(self, content: str) -> None:
        missing = []
        for raw in re.findall(r"`([^`\n]*[/\\][^`\n]*)`", content):
            path = raw.strip().rstrip("/")
            if any(ch in path for ch in "*<>{}（） ") or path.startswith(("http", "~")):
                continue
            target = self.root / path
            if not target.exists() and not (self.root / path.rstrip("/")).exists():
                missing.append(raw)
        if missing:
            self.warn(f"[证据路径待核] 工作台反引号路径未找到对应文件：{sorted(set(missing))}")
        else:
            self.ok("反引号证据路径全部存在")

    # ---------- 主流程 ----------

    def run(self) -> bool:
        print("=== Harness 工作台 SSOT 一致性检查 ===")
        print(f"项目根目录：{self.root}")
        print(f"检查目标：{self.workbench}")
        if not self.workbench.is_file():
            print(f"[FAIL] 工作台不存在：{self.workbench}")
            return False
        content = self.workbench.read_text(encoding="utf-8", errors="replace")
        self.check_size(self.workbench.read_bytes())
        self.check_encoding(self.workbench)
        self.check_sections(content)
        self.check_completed_cemetery(content)
        self.check_focus(content)
        self.check_w(content)
        self.check_issue(content)
        self.check_p_index(content)
        self.check_dec_rows(content)
        self.check_links(content)
        self.check_evidence_paths(content)
        return self.summary()

    def summary(self) -> bool:
        print("---------------------------------------")
        for line in self.passes:
            print(f"[PASS] {line}")
        for line in self.warnings:
            print(f"[WARN] {line}")
        if self.errors:
            print(f"[FAIL] 校验失败，发现 {len(self.errors)} 处不合规：")
            for line in self.errors:
                print(f"   - {line}")
            return False
        print("[SUCCESS] 工作台符合 SSOT 派生视图与结构护栏契约。")
        return True

    def as_dict(self) -> dict:
        return {
            "schema_version": 1,
            "project_root": str(self.root),
            "passes": self.passes,
            "warnings": self.warnings,
            "errors": self.errors,
            "ok": not self.errors,
        }


def resolve_root(cli_root: str | None) -> Path:
    if cli_root:
        return Path(cli_root).expanduser().resolve()
    here = Path(__file__).resolve().parent
    if here.name.lower() == "harness":
        return here.parent
    return Path.cwd()


def main() -> int:
    parser = argparse.ArgumentParser(description="工作台 SSOT 派生视图与结构护栏守门检查。")
    parser.add_argument("project", nargs="?", help="项目根目录；脚本位于 harness/ 下时可省略")
    parser.add_argument("--max-bytes", type=int, default=MAX_WORKBENCH_BYTES, help="工作台体积护栏")
    parser.add_argument("--json", action="store_true", help="输出稳定 JSON")
    args = parser.parse_args()

    root = resolve_root(args.project)
    if not root.is_dir():
        print(f"错误：项目根目录不存在或不是目录：{root}", file=sys.stderr)
        return 2
    checker = WorkbenchChecker(root, max_bytes=args.max_bytes)
    if args.json:
        if not checker.workbench.is_file():
            print(json.dumps({"ok": False, "errors": [f"工作台不存在：{checker.workbench}"]}, ensure_ascii=False, indent=2))
            return 1
        content = checker.workbench.read_text(encoding="utf-8", errors="replace")
        checker.check_size(checker.workbench.read_bytes())
        checker.check_encoding(checker.workbench)
        checker.check_sections(content)
        checker.check_completed_cemetery(content)
        checker.check_focus(content)
        checker.check_w(content)
        checker.check_issue(content)
        checker.check_p_index(content)
        checker.check_dec_rows(content)
        checker.check_links(content)
        checker.check_evidence_paths(content)
        print(json.dumps(checker.as_dict(), ensure_ascii=False, indent=2))
        return 0 if checker.errors == [] else 1
    return 0 if checker.run() else 1


if __name__ == "__main__":
    raise SystemExit(main())
