"""服务端多源 SNTP (阿里云 + 腾讯云 14 节点) 权威时间同步模块。

为总后台提供统一的权威时间戳，并向断外网的内网桌面客户端暴露 /api/v1/time 对时基准。
"""

from __future__ import annotations

import socket
import statistics
import struct
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Any

NTP_EPOCH_DELTA = 2208988800

DEFAULT_NTP_SERVERS: tuple[str, ...] = (
    "ntp.aliyun.com",
    "ntp1.aliyun.com",
    "ntp2.aliyun.com",
    "ntp3.aliyun.com",
    "ntp4.aliyun.com",
    "ntp5.aliyun.com",
    "ntp6.aliyun.com",
    "ntp7.aliyun.com",
    "ntp.tencent.com",
    "ntp1.tencent.com",
    "ntp2.tencent.com",
    "ntp3.tencent.com",
    "ntp4.tencent.com",
    "ntp5.tencent.com",
)


def _query_sntp(host: str, timeout: float = 1.5) -> tuple[str, float, float] | None:
    packet = b"\x1b" + b"\x00" * 47
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    try:
        t1 = time.time()
        sock.sendto(packet, (host, 123))
        data, _ = sock.recvfrom(1024)
        t4 = time.time()
        if len(data) < 48:
            return None
        li_vn_mode, stratum = data[0], data[1]
        if (li_vn_mode & 0x07) not in (4, 5) or stratum == 0 or stratum >= 16:
            return None
        rx_sec, rx_frac, tx_sec, tx_frac = struct.unpack("!IIII", data[32:48])
        if tx_sec < NTP_EPOCH_DELTA:
            return None
        t2 = (rx_sec - NTP_EPOCH_DELTA) + (rx_frac / 4294967296.0)
        t3 = (tx_sec - NTP_EPOCH_DELTA) + (tx_frac / 4294967296.0)
        rtt = max(0.0, (t4 - t1) - (t3 - t2))
        if rtt > 2.5:
            return None
        offset = ((t2 - t1) + (t3 - t4)) / 2.0
        return host, offset, round(rtt * 1000.0, 1)
    except Exception:
        return None
    finally:
        try:
            sock.close()
        except Exception:
            pass


class ServerTimeAuthority:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._synced = False
        self._anchor_epoch = time.time()
        self._anchor_mono = time.monotonic()
        self._offset_ms = 0.0
        self._rtt_ms = 0.0
        self._source = "server_local"
        self._synced_at = ""
        self._server_count = 0
        self._stop_evt = threading.Event()
        self._bg_thread: threading.Thread | None = None

    def now_epoch(self) -> float:
        with self._lock:
            if not self._synced:
                return time.time()
            return self._anchor_epoch + (time.monotonic() - self._anchor_mono)

    def now_local(self) -> datetime:
        return datetime.fromtimestamp(self.now_epoch())

    def sync_now(self, timeout: float = 1.5, target_samples: int = 3) -> dict[str, Any]:
        aliyun = [s for s in DEFAULT_NTP_SERVERS if "aliyun" in s]
        tencent = [s for s in DEFAULT_NTP_SERVERS if "tencent" in s]
        ordered: list[str] = []
        for idx in range(max(len(aliyun), len(tencent))):
            if idx < len(aliyun):
                ordered.append(aliyun[idx])
            if idx < len(tencent):
                ordered.append(tencent[idx])

        hits: list[tuple[str, float, float]] = []
        for start in range(0, len(ordered), 6):
            if len(hits) >= target_samples:
                break
            chunk = ordered[start : start + 6]
            with ThreadPoolExecutor(max_workers=len(chunk)) as pool:
                futs = [pool.submit(_query_sntp, h, timeout) for h in chunk]
                for f in as_completed(futs):
                    try:
                        res = f.result()
                    except Exception:
                        res = None
                    if res is not None:
                        hits.append(res)
                        if len(hits) >= target_samples:
                            break

        if hits:
            med = float(statistics.median([h[1] for h in hits]))
            best = min(hits, key=lambda h: abs(h[1] - med))
            now_sys = time.time()
            now_mono = time.monotonic()
            with self._lock:
                self._synced = True
                self._anchor_epoch = now_sys + med
                self._anchor_mono = now_mono
                self._offset_ms = round(med * 1000.0, 1)
                self._rtt_ms = best[2]
                self._source = best[0]
                self._server_count = len(hits)
                self._synced_at = datetime.fromtimestamp(self._anchor_epoch).strftime("%Y-%m-%d %H:%M:%S")
        return self.snapshot()

    def start_background(self, interval_seconds: int = 600) -> None:
        if self._bg_thread is not None and self._bg_thread.is_alive():
            return
        self._stop_evt.clear()

        def _loop() -> None:
            while not self._stop_evt.is_set():
                try:
                    self.sync_now()
                except Exception:
                    pass
                self._stop_evt.wait(interval_seconds)

        self._bg_thread = threading.Thread(target=_loop, name="hv-ntp-sync", daemon=True)
        self._bg_thread.start()

    def stop_background(self) -> None:
        self._stop_evt.set()

    def snapshot(self) -> dict[str, Any]:
        ep = self.now_epoch()
        dt = datetime.fromtimestamp(ep)
        with self._lock:
            return {
                "server_time": dt.strftime("%Y-%m-%d %H:%M:%S"),
                "server_time_ms": dt.strftime("%Y-%m-%d %H:%M:%S.") + f"{int((ep % 1) * 1000):03d}",
                "unix_ms": int(ep * 1000),
                "timezone": "Asia/Shanghai (UTC+08:00)",
                "ntp_synced": self._synced,
                "ntp_source": self._source,
                "offset_ms": self._offset_ms,
                "rtt_ms": self._rtt_ms,
                "synced_at": self._synced_at,
                "quorum_nodes": self._server_count,
                "ntp_pool": list(DEFAULT_NTP_SERVERS),
            }


server_clock = ServerTimeAuthority()
