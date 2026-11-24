"""校验 docs/openapi.yaml 与 FastAPI 生成的 OpenAPI schema 是否对齐。

只比对路径模板、HTTP 方法与响应状态码；不一致时打印差异并以退出码 1 结束。
"""

from __future__ import annotations

import sys
from pathlib import Path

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
