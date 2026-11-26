r"""QuickNote 随手笔记 — 配置管理

配置存放在 %LOCALAPPDATA%\QuickNote\config.json
可用环境变量 QUICKNOTE_HOME 覆盖数据目录（测试用）。
"""
import json
import os

APP_NAME = "QuickNote"


def app_dir() -> str:
    base = os.environ.get("QUICKNOTE_HOME") or os.path.join(
        os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), APP_NAME
    )
    os.makedirs(base, exist_ok=True)
    return base


def config_path() -> str:
    return os.path.join(app_dir(), "config.json")


DEFAULTS = {
    "save_dir": "",          # md 保存目录（首次启动向导选择）
    "max_len": 5000,         # 单条摘录长度上限
}


def load_config() -> dict:
    cfg = dict(DEFAULTS)
    path = config_path()
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                cfg.update(data)
        except (OSError, ValueError):
            pass
    return cfg


def save_config(cfg: dict) -> None:
    path = config_path()
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
