"""結構化 log，並自動遮蔽 token 與金鑰。"""
from __future__ import annotations

import json
import logging
import re
import sys
from datetime import datetime, timezone

# Telegram bot token 的樣子：數字:35 碼左右英數
_TOKEN_RE = re.compile(r"\b\d{6,12}:[A-Za-z0-9_-]{30,}\b")


class RedactFilter(logging.Filter):
    def __init__(self, secrets: list[str] | None = None):
        super().__init__()
        self.secrets = [s for s in (secrets or []) if s]

    def redact(self, text: str) -> str:
        for s in self.secrets:
            text = text.replace(s, "••••" + s[-4:])
        return _TOKEN_RE.sub(lambda m: "••••" + m.group(0)[-4:], text)

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        record.msg = self.redact(msg)
        record.args = None
        if record.exc_info and record.exc_info[1] is not None:
            # 例外訊息也遮蔽
            record.exc_text = self.redact(logging.Formatter().formatException(record.exc_info))
            record.exc_info = None
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        data = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        if record.exc_text:
            data["exc"] = record.exc_text
        return json.dumps(data, ensure_ascii=False)


def setup_logging(secrets: list[str] | None = None, level: int = logging.INFO) -> RedactFilter:
    handler = logging.StreamHandler(sys.stdout)
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # Windows 終端機中文
    except Exception:  # noqa: BLE001
        pass
    handler.setFormatter(JsonFormatter())
    flt = RedactFilter(secrets)
    handler.addFilter(flt)
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    # httpx 會把完整網址（含 bot token）寫進 log，降到 WARNING
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("aiogram.event").setLevel(logging.WARNING)
    return flt
