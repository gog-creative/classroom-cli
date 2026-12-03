import os
import sys
from dataclasses import dataclass
from pathlib import Path


def _default_home() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "classroom-cli"
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "classroom-cli"


def _default_downloads() -> Path:
    return Path.home() / "Downloads" / "classroom"


@dataclass(frozen=True)
class Settings:
    home: Path
    downloads: Path
    # 空なら chrome → msedge → 同梱の chromium の順に試す
    browser: str
    # MCP から読むとき、これより古ければ先に取り直す（分）
    stale_minutes: float
    # 差分取得でもコメントを引き直す期間（日）。コメントが付いても投稿の更新日時は動かない
    comment_days: int
    concurrency: int

    @property
    def data_file(self) -> Path:
        return self.home / "data.json"

    @property
    def profile_dir(self) -> Path:
        return self.home / "browser-profile"

    @property
    def classi_file(self) -> Path:
        return self.home / "classi.json"

    @property
    def classi_cookie_file(self) -> Path:
        return self.home / "classi-cookies.json"

    @property
    def lock_file(self) -> Path:
        return self.home / "sync.lock"


def load() -> Settings:
    env = os.environ.get
    return Settings(
        home=Path(env("CLASSROOM_CLI_HOME") or _default_home()),
        downloads=Path(env("CLASSROOM_CLI_DOWNLOADS") or _default_downloads()),
        browser=(env("CLASSROOM_CLI_BROWSER") or "").strip(),
        stale_minutes=float(env("CLASSROOM_CLI_STALE_MINUTES") or 30),
        comment_days=int(env("CLASSROOM_CLI_COMMENT_DAYS") or 14),
        concurrency=int(env("CLASSROOM_CLI_CONCURRENCY") or 6),
    )


settings = load()
