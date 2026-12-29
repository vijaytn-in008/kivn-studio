"""Lightweight host resource monitoring for Intel i3 / 8 GB RAM protection."""
from __future__ import annotations

import psutil

from app.config import settings


def get_resource_snapshot() -> dict:
    mem = psutil.virtual_memory()
    swap = psutil.swap_memory()
    disk = psutil.disk_usage(str(settings.data_dir))
    cpu_pct = psutil.cpu_percent(interval=None)

    status = "ok"
    if mem.percent >= settings.ram_pause_percent:
        status = "critical"
    elif mem.percent >= settings.ram_warning_percent:
        status = "warning"

    return {
        "status": status,
        "cpu_percent": round(cpu_pct, 1),
        "ram_total_gb": round(mem.total / (1024**3), 2),
        "ram_used_gb": round(mem.used / (1024**3), 2),
        "ram_available_gb": round(mem.available / (1024**3), 2),
        "ram_percent": round(mem.percent, 1),
        "swap_percent": round(swap.percent, 1),
        "disk_free_gb": round(disk.free / (1024**3), 1),
        "disk_percent": round(disk.percent, 1),
        "ram_warning_percent": settings.ram_warning_percent,
        "ram_pause_percent": settings.ram_pause_percent,
        "max_concurrent_jobs": settings.max_concurrent_jobs,
    }


def can_start_heavy_job() -> tuple[bool, str]:
    snap = get_resource_snapshot()
    if snap["ram_percent"] >= settings.ram_pause_percent:
        return (
            False,
            f"RAM usage is critical ({snap['ram_percent']}%, {snap['ram_available_gb']} GB free). "
            "Close unused apps/tabs before starting another browser or render job.",
        )
    return True, "ok"
