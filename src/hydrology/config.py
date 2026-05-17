"""Settings —— 从 ``settings.toml`` + 环境变量加载。

合并自旧 ``config/settings.py``。结构扁平化：所有 BaseModel 在同一文件，
不再分子目录。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, Field, field_validator

if TYPE_CHECKING:
    pass

try:
    import tomllib  # py 3.11+
except ImportError:
    import tomli as tomllib  # type: ignore[no-redef]


__all__ = [
    "DatabaseConfig",
    "DatabasesConfig",
    "PathsConfig",
    "RuntimeConfig",
    "Settings",
    "load_settings",
]


# ============================================================
# Single database
# ============================================================


class DatabaseConfig(BaseModel):
    """单个 SQL Server 数据库配置。"""

    model_config = ConfigDict(frozen=True)

    host: str
    port: int = 1433
    database: str
    username: str
    password: str
    encrypt: bool = False
    trust_server_certificate: bool = True

    def connectorx_url(self) -> str:
        """构造 connectorx URI。**该 URL 含密码；不要日志输出**。"""
        from urllib.parse import quote_plus

        u, p = quote_plus(self.username), quote_plus(self.password)
        params = []
        if self.encrypt:
            params.append("encrypt=true")
        if self.trust_server_certificate:
            params.append("trust_server_certificate=true")
        qs = ("?" + "&".join(params)) if params else ""
        return f"mssql://{u}:{p}@{self.host}:{self.port}/{self.database}{qs}"

    def safe_repr(self) -> str:
        """日志友好（不含密码）。"""
        return f"{self.username}@{self.host}:{self.port}/{self.database}"


class DatabasesConfig(BaseModel):
    """全部数据库的集合。"""

    model_config = ConfigDict(frozen=True)

    basic_hydro: DatabaseConfig
    realtime: DatabaseConfig
    small_river: DatabaseConfig | None = None
    hoh_xil: DatabaseConfig | None = None


# ============================================================
# Paths
# ============================================================


class PathsConfig(BaseModel):
    """运行时使用的所有目录路径。"""

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    output_dir: Path
    log_dir: Path
    cache_dir: Path

    @field_validator("output_dir", "log_dir", "cache_dir", mode="after")
    @classmethod
    def _ensure_exists(cls, v: Path) -> Path:
        v.mkdir(parents=True, exist_ok=True)
        return v


# ============================================================
# Runtime
# ============================================================


class RuntimeConfig(BaseModel):
    """运行时调参（缓存大小、线程数、日志级别等）。"""

    model_config = ConfigDict(frozen=True)

    log_level: str = "INFO"
    thread_pool_size: int = Field(default=3, ge=1, le=16)
    qthreadpool_size: int = Field(default=4, ge=1, le=32)
    query_cache_size: int = Field(default=32, ge=1, le=512)
    query_cache_ttl_seconds: float = Field(default=300.0, ge=10.0, le=3600.0)
    monthly_panel_cache_size: int = Field(default=4, ge=1, le=32)
    monthly_panel_cache_ttl_seconds: float = Field(default=1800.0, ge=60.0)


# ============================================================
# Top-level Settings
# ============================================================


class Settings(BaseModel):
    """全部配置的根。"""

    model_config = ConfigDict(frozen=True)

    databases: DatabasesConfig
    paths: PathsConfig
    runtime: RuntimeConfig = RuntimeConfig()

    def summary(self) -> str:
        """日志友好的简介（不含密码）。"""
        return (
            f"databases={{basic={self.databases.basic_hydro.safe_repr()}, "
            f"realtime={self.databases.realtime.safe_repr()}}}, "
            f"paths={{out={self.paths.output_dir}, log={self.paths.log_dir}}}, "
            f"runtime={{log_level={self.runtime.log_level}}}"
        )


# ============================================================
# Loader
# ============================================================


def load_settings(path: Path | None = None) -> Settings:
    """读取 TOML + 解析。

    优先级：
        1. 显式参数 ``path``
        2. 环境变量 ``HYDROLOGY_CONFIG``
        3. 当前工作目录的 ``settings.toml``
        4. ``$HOME/.config/hydrology/settings.toml``
    """
    candidates: list[Path] = []
    if path is not None:
        candidates.append(path)
    env = os.environ.get("HYDROLOGY_CONFIG")
    if env:
        candidates.append(Path(env))
    candidates.append(Path.cwd() / "settings.toml")
    candidates.append(Path.home() / ".config" / "hydrology" / "settings.toml")

    for cand in candidates:
        if cand.is_file():
            with cand.open("rb") as f:
                raw = tomllib.load(f)
            return Settings.model_validate(raw)

    from hydrology.core.exceptions import ConfigurationError

    raise ConfigurationError(
        "未找到 settings.toml。尝试位置: " + ", ".join(str(c) for c in candidates),
    )
