# 工程与环境规范

本文件只在涉及环境、依赖、脚本、中文文本、日志或发布时读取。项目应在此补充真实环境名称和命令，未配置前不得猜测。

## 项目环境

- 开发环境：Windows + Python 3.12.5（本机解释器 `C:/Users/11256/AppData/Local/Programs/Python/Python312/python.exe`）；依赖见 requirements-dev.txt
- 测试环境：本机 pytest（PYTHONUTF8=1 PYTHONIOENCODING=utf-8），CI 使用 GitHub Actions Ubuntu + Python 3.12
- 构建命令：`docker compose up -d --build`
- 本地运行命令：`uvicorn src.api.app:app --reload --port 8000`
- 发布入口：`docker compose up -d --build`，`/health` 探活
- 数据源：`青河流域数据包-学生版/` 为只读原始观测数据（UTF-8 BOM，读取用 utf-8-sig），任何程序不得写入

使用项目指定的运行时、虚拟环境和依赖管理方式。依赖缺失时只在该环境内安装，不修改全局环境。开发、测试、生产和发布配置保持隔离，不把本地密钥、调试开关或开发地址带入生产。

## 文本编码

- 项目源码、Markdown、JSON、夹具和文本报告统一保存为 UTF-8（无 BOM）。
- 读写文本显式指定 UTF-8，不依赖系统 ANSI/OEM 代码页、PowerShell profile 或工具默认值。
- Python 读写文本使用 encoding="utf-8"。
- PowerShell 5.1 读取无 BOM UTF-8 文件时使用 Get-Content -Encoding UTF8；修改现有文本优先使用能保留编码的补丁方式。
- 不用 PowerShell 5.1 的重定向、Tee-Object 或默认 Out-File 生成程序要读取的文本、JSON 或日志。必须由 PowerShell 落盘时，明确写入 UTF-8 无 BOM 并验证。

## Windows 中文标准流

运行 Python、测试或会输出中文的子进程前：

- 设置 PYTHONUTF8=1。
- 需要稳定标准流时同时设置 PYTHONIOENCODING=utf-8。
- 确认 Console 输入、输出编码和 PowerShell OutputEncoding 均为 UTF-8。
- chcp 65001 只改变控制台代码页，不能代替进程和文件编码设置。

后台进程、日志捕获和启动脚本也必须固定子进程环境及日志文件编码，不能因当前终端显示正常就假定其他机器或生产环境一致。

## 乱码排查

按以下层次定位，不做未经确认的批量转码：

1. 检查文件 BOM、原始字节和严格 UTF-8 解码结果。
2. 检查子进程 stdout/stderr 的实际编码。
3. 检查管道和重定向是否改变编码。
4. 最后检查终端显示层。

记录控制台代码页、Console 输入/输出编码、PowerShell OutputEncoding、实际 Python 路径、sys.stdout.encoding 和 UTF-8 mode。若文件能按 UTF-8 解码但内容已乱码，说明错误文字已被保存，应从可靠原文逐处恢复。

## 用户界面

- 用户可见文案使用准确、自然的中文。
- 内部字段、枚举、版本和错误码先映射为用户能理解的语义。
- 调试信息进入日志或诊断界面，不直接泄露到常规用户界面。

