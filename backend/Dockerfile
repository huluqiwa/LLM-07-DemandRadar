# 需求雷达后端镜像（api / worker / scheduler 共用）
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv

RUN pip install --no-cache-dir "uv==0.11.17"

WORKDIR /app

# 先装依赖再拷源码，最大化层缓存
COPY pyproject.toml uv.lock* ./
RUN uv sync --frozen --no-dev --no-install-project

COPY app ./app
# 迁移文件与 alembic.ini 进镜像：容器内可执行 `alembic upgrade head`
COPY alembic.ini ./
COPY migrations ./migrations

ENV PATH="/opt/venv/bin:${PATH}"

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]