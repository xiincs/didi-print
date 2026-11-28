"""配置加载与校验。

优先级：`DIDI_PRINT_CONFIG` 指定的 YAML > `backend/config.yaml` > `config.example.yaml`。
少数运行参数可用环境变量覆盖。API 密钥不进入配置模型，也不落日志。
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

logger = logging.getLogger(__name__)

BACKEND_ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_CONFIG = BACKEND_ROOT / "config.example.yaml"

PathValue = Path | None


def _expand_path(value: Any) -> Any:
    if value is None or value == "":
        return None
    raw = str(value)
    return Path(os.path.expandvars(os.path.expanduser(raw)))


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AppSection(_Section):
    name: str = "didi-print"
    host: str = "0.0.0.0"
    port: int = Field(default=8080, ge=1, le=65535)
    lan_only: bool = True
    kiosk: bool = True
    auto_fullscreen_on_new_file: bool = True
    log_level: str = "INFO"


class DesktopReadSection(_Section):
    """用户主动点击时，从电脑微信“文件传输助手”复制最后一条纯文本。

    只读动作：激活微信 → 右键最后一条消息 → 点“复制” → 读剪贴板。
    不发送、不修改、不删除消息，不读微信数据库，也不持续监听。
    """

    enabled: bool = True
    # 安全约束固定生效：只接受纯文本、只取最后一条。字段保留用于配置审查。
    require_pure_text: bool = True
    last_message_only: bool = True
    # 单条文字超过这个长度就提示分次获取，不静默截断。
    max_text_chars: int = Field(default=10000, ge=100, le=50000)
    # 整个读取流程（LLM Agent + 可选兜底）的最长执行时间。
    capture_timeout_seconds: int = Field(default=240, ge=10, le=600)
    # 主路径：让 LLM 自己看屏幕、调用桌面 skill（不是固定步骤）。
    use_llm_agent: bool = True
    agent_timeout_seconds: int = Field(default=150, ge=20, le=600)
    # 恢复窗口/搜索/滚动/右键菜单都要各占一步；14 步常在“点复制”前耗尽。
    agent_max_steps: int = Field(default=22, ge=4, le=40)
    agent_max_output_tokens: int = Field(default=2048, ge=256, le=8192)


class WechatSection(_Section):
    enabled: bool = True
    auto_detect: bool = True
    watch_dirs: list[Path] = Field(default_factory=list)
    inbox_dir: PathValue = None
    decode_dat_images: bool = True
    # 运行中定期重新探测微信目录（新电脑常见“应用先启动、微信后登录”）。
    # 0 = 只在启动时探测一次。
    rescan_seconds: int = Field(default=30, ge=0, le=3600)
    # 实况照片（wxgf）内部是 HEVC，需要 ffmpeg 取静态画面；空 = 自动查找。
    ffmpeg_path: str = ""
    stable_seconds: float = Field(default=3.0, ge=0, le=120)
    # 启动时回填最近收到的文件，让界面一打开就能看到真实微信文件。
    scan_existing: bool = True
    scan_limit: int = Field(default=30, ge=0, le=500)
    scan_days: int = Field(default=7, ge=0, le=3650)
    ignore_globs: list[str] = Field(
        default_factory=lambda: ["*.tmp", "*.db", "*.db-wal", "*.db-shm", "*.ini", "*.log"]
    )
    desktop_read: DesktopReadSection = Field(default_factory=DesktopReadSection)

    @field_validator("watch_dirs", mode="before")
    @classmethod
    def _expand_watch_dirs(cls, value: Any) -> list[Path]:
        if value is None:
            return []
        return [p for p in (_expand_path(item) for item in value) if p is not None]

    @field_validator("inbox_dir", mode="before")
    @classmethod
    def _expand_inbox_dir(cls, value: Any) -> PathValue:
        return _expand_path(value)


class PrintDefaults(_Section):
    paper: str = "A4"
    color: Literal["mono", "color"] = "mono"
    duplex: Literal["simplex", "duplex"] = "simplex"
    copies: int = Field(default=1, ge=1, le=999)
    fit: Literal["fit", "actual"] = "fit"


class PrintSection(_Section):
    backend: Literal["mock", "windows"] = "mock"
    printer_name: str = ""
    mock_dir: Path = Path("mock_printer")
    sumatra_path: PathValue = None
    queue_poll_seconds: float = Field(default=2.0, gt=0, le=60)
    max_pages_without_confirm: int = Field(default=20, ge=1)
    defaults: PrintDefaults = Field(default_factory=PrintDefaults)

    @field_validator("mock_dir", "sumatra_path", mode="before")
    @classmethod
    def _expand_paths(cls, value: Any) -> PathValue:
        return _expand_path(value)


class ImageSection(_Section):
    target_dpi: int = Field(default=300, ge=72, le=600)
    margin_mm: float = Field(default=10, ge=0, le=50)
    max_long_edge_px: int = Field(default=3000, ge=600, le=10000)
    enhance: bool = True
    grayscale_for_mono: bool = True
    max_parallel: int = Field(default=1, ge=1, le=4)
    # 所有图片先由 DeepSeek 视觉 Agent 判断，再决定是否整理。
    # 发送给模型的图片默认长边 2048；设 0 表示发送原图（长边 4096 的
    # 微信照片会让每轮 prompt 和思考量急剧变大）。zoom/verify_crop 仍看原图。
    ai_review: bool = True
    ai_timeout_seconds: float = Field(default=600, ge=10, le=900)
    ai_max_steps: int = Field(default=60, ge=2, le=100)
    # 图片 Agent 已关闭 DeepSeek 思考模式；8192 留给工具调用和长计划，
    # 避免 finish_reason=length。若以后重新开启思考，reasoning 也占 max_tokens。
    ai_max_output_tokens: int = Field(default=8192, ge=256, le=8192)
    ai_max_pages: int = Field(default=4, ge=1, le=4)
    ai_max_image_edge: int = Field(default=2048, ge=0, le=8192)
    # 模型未完成（输出被截断/连续空响应）时，后台队列是否立即重跑一次。
    ai_retry_incomplete: bool = True
    # 同时整理几张图片；Agent 主要是网络等待，可按 DeepSeek 账号额度提高。
    # 每张图片内部仍按版面→单页串行，只有不同图片之间并行。
    ai_concurrency: int = Field(default=12, ge=1, le=32)
    # 以下字段是旧版本地规则流程的配置，保留用于兼容已有 config.yaml；
    # 新流程不使用它们做决策。
    auto_optimize: bool = True
    split_two_page: Literal["auto", "always", "never"] = "auto"
    vision_assist: bool = False
    vision_max_edge_px: int = Field(default=1024, ge=512, le=2048)


class AgentSection(_Section):
    enabled: bool = True
    provider: Literal["deepseek"] = "deepseek"
    base_url: str = "https://api.deepseek.com"
    # deepseek-flash 是 1M 上下文模型；API 不接受 Claude Code 风格的 [1m] 后缀。
    model: str = "deepseek-flash"
    api_key_env: str = "DEEPSEEK_API_KEY"
    web_search: bool = True
    timeout_seconds: float = Field(default=30, gt=0, le=300)
    # 定制打印可能生成整页长文档（含联网搜索），单独放宽超时。
    custom_timeout_seconds: float = Field(default=180, gt=0, le=600)
    require_confirmation: bool = True
    fallback_rules: bool = True
    max_history_messages: int = Field(default=20, ge=0, le=200)


class ConverterSection(_Section):
    backend: Literal["auto", "word-com", "libreoffice", "remote", "mock"] = "auto"
    libreoffice_path: PathValue = None
    timeout_seconds: int = Field(default=90, ge=5, le=600)
    remote_url: str = ""

    @field_validator("libreoffice_path", mode="before")
    @classmethod
    def _expand_libreoffice(cls, value: Any) -> PathValue:
        return _expand_path(value)


class ContentSection(_Section):
    renderer: Literal["edge"] = "edge"
    edge_path: PathValue = None
    cache_max_mb: int = Field(default=50, ge=1, le=2048)
    cache_days: int = Field(default=30, ge=1, le=3650)
    poem_require_source: bool = True

    @field_validator("edge_path", mode="before")
    @classmethod
    def _expand_edge(cls, value: Any) -> PathValue:
        return _expand_path(value)


class StorageSection(_Section):
    data_dir: Path = Path("./data")
    retention_days: int = Field(default=7, ge=1, le=3650)
    max_file_mb: int = Field(default=100, ge=1, le=4096)

    @field_validator("data_dir", mode="before")
    @classmethod
    def _expand_data_dir(cls, value: Any) -> Path:
        expanded = _expand_path(value)
        return expanded or Path("./data")


class RemoteOpsSection(_Section):
    tailscale: bool = False


class Settings(BaseModel):
    """应用完整配置。实例由 :func:`load_settings` 创建。"""

    model_config = ConfigDict(extra="forbid")

    app: AppSection = Field(default_factory=AppSection)
    wechat: WechatSection = Field(default_factory=WechatSection)
    print: PrintSection = Field(default_factory=PrintSection)
    image: ImageSection = Field(default_factory=ImageSection)
    agent: AgentSection = Field(default_factory=AgentSection)
    converter: ConverterSection = Field(default_factory=ConverterSection)
    content: ContentSection = Field(default_factory=ContentSection)
    storage: StorageSection = Field(default_factory=StorageSection)
    remote_ops: RemoteOpsSection = Field(default_factory=RemoteOpsSection)

    # 不参与序列化；只用于解析相对路径。
    source_path: Path | None = Field(default=None, exclude=True)

    @property
    def config_dir(self) -> Path:
        return self.source_path.parent if self.source_path else BACKEND_ROOT

    @property
    def vendor_dirs(self) -> list[Path]:
        """查找随应用分发的第三方程序（SumatraPDF / LibreOffice）。

        打包版由 Electron 通过 DIDI_PRINT_RESOURCES 指向 `resources/vendor`；
        开发机的仓库根目录、用户配置目录旁也可能放有 vendor。
        """
        dirs = [self.config_dir / "vendor"]
        resources = os.getenv("DIDI_PRINT_RESOURCES", "").strip()
        if resources:
            dirs.append(Path(resources) / "vendor")
        return dirs

    def resolve_path(self, value: Path) -> Path:
        """把配置中的相对路径解析到配置文件所在目录。"""
        return value if value.is_absolute() else (self.config_dir / value).resolve()

    @property
    def data_path(self) -> Path:
        return self.resolve_path(self.storage.data_dir)

    @property
    def db_path(self) -> Path:
        return self.data_path / "didi-print.db"

    @property
    def workspace_path(self) -> Path:
        return self.data_path / "workspace"

    @property
    def preview_path(self) -> Path:
        return self.data_path / "previews"

    @property
    def cache_path(self) -> Path:
        return self.data_path / "cache"

    @property
    def log_path(self) -> Path:
        return self.data_path / "logs"

    @property
    def mock_printer_path(self) -> Path:
        """模拟打印输出；相对路径以 data_dir 为基准。"""
        mock_dir = self.print.mock_dir
        return mock_dir if mock_dir.is_absolute() else (self.data_path / mock_dir).resolve()

    @property
    def inbox_path(self) -> Path:
        """手动收件箱；相对路径以 data_dir 为基准。"""
        inbox = self.wechat.inbox_dir
        if inbox is None:
            return self.data_path / "inbox"
        return inbox if inbox.is_absolute() else (self.data_path / inbox).resolve()


def _apply_env_overrides(data: dict[str, Any]) -> None:
    """只覆盖少量部署相关字段，避免把密钥等敏感信息写进配置。"""
    app_data = data.setdefault("app", {})
    if host := os.getenv("DIDI_PRINT_HOST"):
        app_data["host"] = host
    if port := os.getenv("DIDI_PRINT_PORT"):
        app_data["port"] = int(port)
    if level := os.getenv("DIDI_PRINT_LOG_LEVEL"):
        app_data["log_level"] = level

    storage_data = data.setdefault("storage", {})
    if data_dir := os.getenv("DIDI_PRINT_DATA_DIR"):
        storage_data["data_dir"] = data_dir

    agent_data = data.setdefault("agent", {})
    if base_url := os.getenv("DEEPSEEK_BASE_URL"):
        agent_data["base_url"] = base_url
    if model := os.getenv("DEEPSEEK_MODEL"):
        agent_data["model"] = model


def _find_config(path: Path | None) -> Path | None:
    if path is not None:
        candidate = Path(path)
        if not candidate.is_file():
            raise FileNotFoundError(f"配置文件不存在: {candidate}")
        return candidate.resolve()

    if env_path := os.getenv("DIDI_PRINT_CONFIG"):
        candidate = Path(env_path)
        if not candidate.is_file():
            raise FileNotFoundError(f"DIDI_PRINT_CONFIG 指向的文件不存在: {candidate}")
        return candidate.resolve()

    preferred = BACKEND_ROOT / "config.yaml"
    if preferred.is_file():
        return preferred.resolve()
    if EXAMPLE_CONFIG.is_file():
        return EXAMPLE_CONFIG.resolve()
    return None


def load_settings(path: Path | str | None = None) -> Settings:
    """读取并校验 YAML；缺少 config.yaml 时回退到示例配置。"""
    source = _find_config(Path(path) if path is not None else None)
    raw: dict[str, Any] = {}

    if source is not None:
        with source.open("r", encoding="utf-8") as fp:
            loaded = yaml.safe_load(fp) or {}
        if not isinstance(loaded, dict):
            raise ValueError(f"配置文件顶层必须是映射: {source}")
        raw = loaded
        if source == EXAMPLE_CONFIG:
            logger.warning("未找到 backend/config.yaml，正在使用 config.example.yaml")
    else:
        logger.warning("未找到任何配置文件，使用内置默认值")

    _apply_env_overrides(raw)
    settings = Settings.model_validate(raw)
    settings.source_path = source
    return settings
