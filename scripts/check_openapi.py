"""校验 docs/openapi.yaml 与 FastAPI 生成的 OpenAPI schema 是否对齐。

只比对路径模板、HTTP 方法与响应状态码；不一致时打印差异并以退出码 1 结束。
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.api.app import app  # noqa: E402

HTTP_METHODS = frozenset(
    {"get", "post", "put", "patch", "delete", "options", "head", "trace"}
)


def _method_keys(path_item: dict) -> set[str]:
    return {method for method in path_item if method.lower() in HTTP_METHODS}


def _resolve(doc: dict, ref: str) -> dict | None:
    """解析文档内 ``#/a/b/c`` 形式的引用；解析不到返回 None。"""
    if not ref.startswith("#/"):
        return None
    node: Any = doc
    for part in ref[2:].split("/"):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node if isinstance(node, dict) else None


def _properties(doc: dict, schema: dict | None) -> set[str] | None:
    """取 schema 的属性名集合；带 ``$ref`` 时先解析。"""
    if not isinstance(schema, dict):
        return None
    if "$ref" in schema:
        schema = _resolve(doc, str(schema["$ref"]))
        if schema is None:
            return None
    properties = schema.get("properties")
    return set(properties) if isinstance(properties, dict) else None


def _request_schema(item: dict, method: str) -> dict | None:
    body = item.get(method, {}).get("requestBody", {})
    content = body.get("content", {}) if isinstance(body, dict) else {}
    json_body = content.get("application/json", {})
    schema = json_body.get("schema") if isinstance(json_body, dict) else None
    return schema if isinstance(schema, dict) else None


def _check_request_body(
    generated_doc: dict,
    declared_doc: dict,
    generated_item: dict,
    declared_item: dict,
    method: str,
    path: str,
) -> list[str]:
    """比对请求体字段集合，防止文档漏写或写错字段（如新增的 strict）。"""
    generated = _request_schema(generated_item, method)
    declared = _request_schema(declared_item, method)
    if generated is None and declared is None:
        return []
    if generated is None or declared is None:
        side = "生成" if generated is None else "文档"
        return [f"{method.upper()} {path}: 仅{side}侧存在请求体"]
    generated_props = _properties(generated_doc, generated)
    declared_props = _properties(declared_doc, declared)
    if generated_props == declared_props:
        return []
    return [
        f"{method.upper()} {path}: 请求体字段不一致 "
        f"生成={sorted(generated_props or [])} 文档={sorted(declared_props or [])}"
    ]


def _check_refs(doc: dict) -> list[str]:
    """遍历文档检查 ``$ref`` 是否都能解析，避免出现悬空的错误模型引用。"""
    issues: list[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            ref = node.get("$ref")
            if isinstance(ref, str) and _resolve(doc, ref) is None:
                issues.append(f"悬空引用: {ref}")
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(doc)
    return issues


def main() -> int:
    generated = app.openapi()
    spec_path = Path(__file__).resolve().parents[1] / "docs" / "openapi.yaml"
    with spec_path.open(encoding="utf-8") as fh:
        declared = yaml.safe_load(fh)

    generated_paths: dict[str, dict] = generated.get("paths", {})
    declared_paths: dict[str, dict] = declared.get("paths", {})
    issues: list[str] = []

    for path in sorted(set(generated_paths) | set(declared_paths)):
        generated_item = generated_paths.get(path, {})
        declared_item = declared_paths.get(path, {})
        generated_methods = _method_keys(generated_item)
        declared_methods = _method_keys(declared_item)
        if generated_methods != declared_methods:
            issues.append(
                f"路径 {path}: 方法不一致 "
                f"生成={sorted(generated_methods)} 文档={sorted(declared_methods)}"
            )
            continue
        for method in sorted(generated_methods):
            generated_codes = set(generated_item[method].get("responses", {}))
            declared_codes = set(declared_item[method].get("responses", {}))
            if generated_codes != declared_codes:
                issues.append(
                    f"{method.upper()} {path}: 响应码不一致 "
                    f"生成={sorted(generated_codes)} 文档={sorted(declared_codes)}"
                )
                continue
            issues.extend(
                _check_request_body(
                    generated, declared, generated_item, declared_item, method, path
                )
            )

    issues.extend(_check_refs(declared))

    if issues:
        print(f"OpenAPI 校验失败，共 {len(issues)} 处不一致：", file=sys.stderr)
        for issue in issues:
            print(f"  - {issue}", file=sys.stderr)
        return 1

    operation_count = sum(
        len(_method_keys(item)) for item in declared_paths.values()
    )
    print(f"OpenAPI 校验通过：{len(declared_paths)} 个路径，{operation_count} 个操作")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
