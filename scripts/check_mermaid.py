"""静态校验 Markdown 中的 Mermaid 代码块；不渲染，不依赖 mermaid CLI。

检查项：围栏配对、首行图类型、sequenceDiagram 的 alt/else/end 与
activate/deactivate 配平、方括号/圆括号配平（跳过引号内文本）、
``<<stereotype>>`` 是否成对。任一结构错误以退出码 1 结束。
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

ALLOWED_TYPES = frozenset(
    {
        # 仅收录 Mermaid 官方支持的图类型；`usecaseDiagram` 等 PlantUML 语法
        # 不在白名单内，否则会让渲染时必然报错的图块通过检查。
        "flowchart",
        "graph",
        "sequenceDiagram",
        "classDiagram",
        "stateDiagram",
        "stateDiagram-v2",
        "erDiagram",
        "gantt",
        "journey",
        "pie",
        "mindmap",
        "timeline",
        "requirementDiagram",
    }
)
OPEN_FENCE = re.compile(r"^\s*```mermaid\s*$")
CLOSE_FENCE = re.compile(r"^\s*```\s*$")
SEQ_ALT = re.compile(r"^\s*alt\b")
SEQ_ELSE = re.compile(r"^\s*else\b")
SEQ_END = re.compile(r"^\s*end\b")
SEQ_ACT = re.compile(r"^\s*activate\b")
SEQ_DEACT = re.compile(r"^\s*deactivate\b")
SEQ_ARROW = re.compile(r"-{1,2}>>")


def markdown_files() -> list[Path]:
    """返回需要扫描的 Markdown 文件：根目录 README 与 docs 下全部 md。"""
    files = [ROOT / "README.md"]
    docs = ROOT / "docs"
    if docs.is_dir():
        files.extend(sorted(p for p in docs.rglob("*.md") if p.is_file()))
    return [p for p in files if p.is_file()]


def extract_blocks(text: str) -> tuple[list[tuple[int, list[str]]], list[str]]:
    """提取 mermaid 围栏；返回（起始行与块内容, 结构错误信息）。"""
    blocks: list[tuple[int, list[str]]] = []
    errors: list[str] = []
    current: list[str] | None = None
    start_line = 0
    for lineno, line in enumerate(text.splitlines(), start=1):
        if current is None:
            if OPEN_FENCE.match(line):
                current = []
                start_line = lineno
        elif CLOSE_FENCE.match(line):
            blocks.append((start_line, current))
            current = None
        else:
            current.append(line)
    if current is not None:
        errors.append(f"第 {start_line} 行的 ```mermaid 围栏缺少闭合 ```")
    return blocks, errors


def mask_quoted(line: str) -> str:
    """把单/双引号内的字符替换为空格，避免误计括号。"""
    out: list[str] = []
    quote = ""
    for char in line:
        if quote:
            out.append(" ")
            if char == quote:
                quote = ""
        elif char in {'"', "'"}:
            quote = char
            out.append(" ")
        else:
            out.append(char)
    return "".join(out)


def check_brackets(lines: list[str]) -> list[str]:
    """逐行检查方括号与圆括号配平。"""
    errors: list[str] = []
    for offset, raw in enumerate(lines, start=2):
        line = mask_quoted(raw)
        for left, right in (("[", "]"), ("(", ")")):
            if line.count(left) != line.count(right):
                errors.append(
                    f"第 {offset} 行 {left}{right} 不配平: "
                    f"{line.count(left)} vs {line.count(right)}"
                )
    return errors


def check_stereotypes(lines: list[str]) -> list[str]:
    """检查 <<stereotype>> 的两个尖括号是否成对出现且顺序正确。"""
    errors: list[str] = []
    for offset, raw in enumerate(lines, start=2):
        line = SEQ_ARROW.sub("   ", raw)
        left, right = line.find("<<"), line.find(">>")
        if left == -1 and right == -1:
            continue
        if left == -1:
            errors.append(f"第 {offset} 行存在多余的 >>: {line.strip()}")
        elif right == -1 or left >= right:
            errors.append(f"第 {offset} 行 <<stereotype>> 不配对: {line.strip()}")
    return errors


def check_sequence(lines: list[str]) -> list[str]:
    """检查顺序图的 alt/else/end 与 activate/deactivate 计数。"""
    body = [ln for ln in lines if ln.strip() and not ln.lstrip().startswith("%%")]
    counts = {
        "alt": sum(bool(SEQ_ALT.match(ln)) for ln in body),
        "else": sum(bool(SEQ_ELSE.match(ln)) for ln in body),
        "end": sum(bool(SEQ_END.match(ln)) for ln in body),
        "activate": sum(bool(SEQ_ACT.match(ln)) for ln in body),
        "deactivate": sum(bool(SEQ_DEACT.match(ln)) for ln in body),
    }
    errors: list[str] = []
    if counts["alt"] != counts["end"]:
        errors.append(
            f"alt/end 不配平: alt={counts['alt']} end={counts['end']}"
        )
    if counts["else"] > counts["alt"]:
        errors.append(
            f"else 多于 alt: else={counts['else']} alt={counts['alt']}"
        )
    if counts["activate"] != counts["deactivate"]:
        errors.append(
            f"activate/deactivate 不配平: "
            f"{counts['activate']} vs {counts['deactivate']}"
        )
    return errors


def check_block(lines: list[str]) -> tuple[str, list[str]]:
    """检查单个 mermaid 块，返回（图类型, 错误列表）。"""
    body = [ln for ln in lines if ln.strip() and not ln.lstrip().startswith("%%")]
    if not body:
        return "<empty>", ["mermaid 块为空"]
    diagram_type = body[0].strip().split()[0]
    errors: list[str] = []
    if diagram_type not in ALLOWED_TYPES:
        errors.append(f"未识别的图类型: {diagram_type}")
    errors.extend(check_brackets(lines))
    errors.extend(check_stereotypes(lines))
    if diagram_type == "sequenceDiagram":
        errors.extend(check_sequence(lines))
    return diagram_type, errors


def main() -> int:
    """扫描全部文档并打印逐文件结论；有结构错误返回 1。"""
    total = 0
    failures = 0
    for path in markdown_files():
        text = path.read_text(encoding="utf-8")
        blocks, errors = extract_blocks(text)
        by_type: dict[str, int] = {}
        for start_line, lines in blocks:
            diagram_type, block_errors = check_block(lines)
            by_type[diagram_type] = by_type.get(diagram_type, 0) + 1
            errors.extend(f"[块起始于第 {start_line} 行] {e}" for e in block_errors)
        total += len(blocks)
        rel = path.relative_to(ROOT)
        summary = ", ".join(f"{k}={v}" for k, v in sorted(by_type.items())) or "无"
        if errors:
            failures += len(errors)
            print(f"FAIL {rel}: {len(blocks)} 个块 ({summary})")
            for error in errors:
                print(f"  - {error}")
        else:
            print(f"PASS {rel}: {len(blocks)} 个块 ({summary})")
    status = "FAIL" if failures else "PASS"
    print(f"Mermaid 结构校验 {status}：共 {total} 个块，{failures} 处错误")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
