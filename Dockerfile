# 青河流域洪水预报系统 —— 运行时镜像
# 教学项目单机部署：仅封装 FastAPI 进程与只读数据源，不内置 CJK 字体。
FROM python:3.12-slim

ENV PYTHONUTF8=1 \
    PYTHONIOENCODING=utf-8 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# 依赖单独成层：requirements.txt 未变化时复用 pip 缓存层。
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 应用、配置、参数与原始数据（forecasts 读取 青河流域数据包-学生版/）
COPY . .

# 运行时可写目录；数据卷挂在 /app/data 与 /app/figures 后仍需目录存在。
# 以非 root 用户运行：容器内进程只持有 /app 与卷的写权限，不做系统级操作。
RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p data/db data/snapshots data/exports figures \
    && chown -R appuser:appuser /app

USER appuser

EXPOSE 8000

CMD ["uvicorn", "src.api.app:app", "--host", "0.0.0.0", "--port", "8000"]
