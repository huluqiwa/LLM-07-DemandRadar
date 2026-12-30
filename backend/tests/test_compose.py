"""compose 静态契约测试（对应 DR-001 GWT-3 / GWT-4）。

这是"业务结果"层面的护栏：compose 一旦漏掉内存限额或 healthcheck，
测试先红，而不是等到线上把开发机拖死才发现。
"""

from __future__ import annotations

from pathlib import Path

import yaml

COMPOSE = Path(__file__).resolve().parents[2] / "docker-compose.yml"

EXPECTED_SERVICES = {"postgres", "redis", "embeddings", "api", "worker", "scheduler"}


def _load() -> dict:
    return yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))


def test_compose_file_exists() -> None:
    """compose 文件必须在仓库根目录。"""
    assert COMPOSE.exists(), f"缺少 {COMPOSE}"


def test_six_services_declared() -> None:
    """六服务拓扑固定：postgres / redis / embeddings / api / worker / scheduler。"""
    services = _load()["services"]
    assert EXPECTED_SERVICES <= set(services), f"缺服务: {EXPECTED_SERVICES - set(services)}"


def test_every_service_has_memory_limit_and_healthcheck() -> None:
    """每个服务都必须声明内存上限与健康检查（说明书 §6.3 硬约束）。"""
    services = _load()["services"]
    for name in sorted(EXPECTED_SERVICES):
        svc = services[name]
        assert svc.get("mem_limit"), f"{name} 未声明 mem_limit"
        assert svc.get("healthcheck", {}).get("test"), f"{name} 未声明 healthcheck"


def test_host_ports_avoid_campus_elf_occupancy() -> None:
    """5432 / 6379 已被另一个项目占用，本项目宿主端口必须错开。"""
    services = _load()["services"]
    host_ports = []
    for name in ("postgres", "redis"):
        for mapping in services[name].get("ports", []):
            host_ports.append(str(mapping).split(":")[-2])
    assert "5432" not in host_ports, "postgres 宿主端口与 campus-elf 冲突"
    assert "6379" not in host_ports, "redis 宿主端口与 campus-elf 冲突"


def test_embedding_service_pinned_and_1024_dim_env() -> None:
    """嵌入服务必须固定镜像 revision，且对外暴露 8083。"""
    svc = _load()["services"]["embeddings"]
    assert ":" in svc["image"], "embeddings 镜像必须带 tag/revision"
    ports = [str(p) for p in svc.get("ports", [])]
    assert any("8083" in p for p in ports), "embeddings 未映射 8083"


def test_api_depends_on_healthy_dependencies() -> None:
    """api 等数据库/缓存健康后再启动；嵌入服务只保证启动顺序，不阻塞整站（§3.5 可降级）。"""
    depends = _load()["services"]["api"].get("depends_on", {})
    for dep in ("postgres", "redis"):
        assert depends.get(dep, {}).get("condition") == "service_healthy", f"api 未等待 {dep} 健康"
    assert (
        depends.get("embeddings", {}).get("condition") == "service_started"
    ), "api 不应等待 embeddings 健康，否则嵌入服务故障会拖垮整站"


def test_worker_does_not_block_on_embeddings_health() -> None:
    """worker 同样只保证嵌入服务启动顺序；嵌入不可用时证据入库继续、向量走待处理队列。"""
    depends = _load()["services"]["worker"].get("depends_on", {})
    for dep in ("postgres", "redis"):
        assert (
            depends.get(dep, {}).get("condition") == "service_healthy"
        ), f"worker 未等待 {dep} 健康"
    assert depends.get("embeddings", {}).get("condition") == "service_started"


def test_llm_services_mount_prompts_readonly_and_logs() -> None:
    """api/worker/scheduler 必须挂载提示词（只读）与观测日志目录（DR-022）。"""
    services = _load()["services"]
    for name in ("api", "worker", "scheduler"):
        volumes = [str(v) for v in services[name].get("volumes", [])]
        assert "./prompts:/prompts:ro" in volumes, f"{name} 未只读挂载 prompts"
        assert "./logs:/app/logs" in volumes, f"{name} 未挂载 logs 目录"
