"""追加式 JSONL 事件记录(升级方案 §13)。

所有 TX、RX、ERR、EVENT、STATUS、CRC 失败和状态转换写入追加式 JSONL;
队列满、写入失败必须使当前测试无效并进入停止流程,不能静默丢事件。
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class EventLog:
    """追加式 JSONL 写入器(线程安全)。"""

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)
        self._lock = threading.Lock()
        self._file = self._path.open("a", encoding="utf-8", newline="\n")

    @property
    def path(self) -> Path:
        return self._path

    def write(self, event_type: str, **fields: Any) -> None:
        record: dict[str, Any] = {
            "ts_utc": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "event": event_type,
        }
        record.update(fields)
        with self._lock:
            self._file.write(json.dumps(record, ensure_ascii=False) + "\n")
            self._file.flush()

    def close(self) -> None:
        with self._lock:
            self._file.close()
