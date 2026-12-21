"""多源 SNTP (RFC 4330) 自动对时与权威时间戳服务（零外部依赖）。

内置 14 台阿里云 + 腾讯云公共 NTP 时间服务器：
- 阿里云：ntp.aliyun.com, ntp1.aliyun.com ~ ntp7.aliyun.com
- 腾讯云：ntp.tencent.com, ntp1.tencent.com ~ ntp5.tencent.com

设计特性：
1. 纯 Python 标准库（socket UDP 123 + struct）实现 RFC 4330 四时间戳偏移计算；
2. 并发探测多个节点（阿里+腾讯混合）并取前 3 个最快有效响应的中位数，抵御单点抖动；
3. 校时后以 time.monotonic() 推进内部权威时钟，无需修改 Windows 系统时间（免 UAC 提权），
   也不受系统时间被手动修改影响；
4. 若工控机断外网，支持自动降级向内网协作总后台 /api/v1/time 对时；全部不可达时回退本机时钟并清晰标注来源。
"""

from __future__ import annotations

import json
import socket
import statistics
import struct
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Iterable, Sequence

NTP_EPOCH_DELTA = 2208988800  # 1900-01-01 -> 1970-01-01 (秒)
CN_TZ = timezone(timedelta(hours=8))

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


@dataclass(frozen=True)
class NtpSample:
    server: str
    offset_sec: float
    rtt_ms: float
    stratum: int


@dataclass(frozen=True)
class TimeSyncStatus:
    synced: bool
    source: str
    offset_ms: float
    rtt_ms: float
    synced_at: str
    server_count: int
    last_error: str = ""

    def label_short(self) -> str:
        if not self.synced:
            return "本机时钟(未对时)"
        if self.source.startswith("HUB"):
            return f"总后台已对时({self.offset_ms:+.0f}ms)"
        return f"NTP已对时({self.source}, {self.offset_ms:+.0f}ms)"


def query_sntp_once(host: str, *, timeout: float = 1.5) -> NtpSample | None:
    """向单个 NTP 服务器发起一次 RFC 4330 SNTP UDP 123 查询。"""
    packet = b"\x1b" + b"\x00" * 47
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    try:
        t1 = time.time()
        sock.sendto(packet, (host, 123))
        data, _addr = sock.recvfrom(1024)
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
        return NtpSample(server=host, offset_sec=offset, rtt_ms=round(rtt * 1000.0, 1), stratum=stratum)
    except Exception:
        return None
    finally:
        try:
            sock.close()
        except Exception:
            pass


def query_hub_time(base_url: str, *, timeout: float = 2.0) -> NtpSample | None:
    """当实验室断外网时，降级向内网协作总后台 /api/v1/time 请求权威时间。"""
    url = f"{str(base_url or '').strip().rstrip('/')}/api/v1/time"
    if not url.startswith(("http://", "https://")):
        return None
    try:
        t1 = time.time()
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        t4 = time.time()
        data = json.loads(raw)
        srv_ms = float(data.get("unix_ms") or 0)
        if srv_ms <= 0:
            return None
        rtt = max(0.0, t4 - t1)
        srv_sec = srv_ms / 1000.0
        offset = srv_sec - (t1 + rtt / 2.0)
        src = str(data.get("ntp_source") or "HUB")
        return NtpSample(
            server=f"HUB:{src}",
            offset_sec=offset,
            rtt_ms=round(rtt * 1000.0, 1),
            stratum=2,
        )
    except Exception:
        return None


class AuthoritativeClock:
    """线程安全的软件级权威时钟（多源 NTP + 单调时钟锚定 + 总后台兜底）。"""

    def __init__(self, servers: Sequence[str] = DEFAULT_NTP_SERVERS) -> None:
        self._servers: tuple[str, ...] = tuple(s.strip() for s in servers if s and s.strip()) or DEFAULT_NTP_SERVERS
        self._lock = threading.Lock()
        self._synced: bool = False
        self._anchor_epoch: float = time.time()
        self._anchor_mono: float = time.monotonic()
        self._offset_ms: float = 0.0
        self._rtt_ms: float = 0.0
        self._source: str = "本机时钟"
        self._synced_at: str = ""
        self._last_error: str = ""
        self._server_count: int = 0

    @property
    def servers(self) -> tuple[str, ...]:
        return self._servers

    def set_servers(self, servers: Iterable[str]) -> None:
        cleaned = tuple(str(s).strip() for s in servers if str(s).strip())
        if cleaned:
            with self._lock:
                self._servers = cleaned

    def now_epoch(self) -> float:
        with self._lock:
            if not self._synced:
                return time.time()
            return self._anchor_epoch + (time.monotonic() - self._anchor_mono)

    def now_local(self) -> datetime:
        """返回带本地时区（默认 UTC+8 / 本机时区）的权威 datetime。"""
        ep = self.now_epoch()
        return datetime.fromtimestamp(ep).astimezone()

    def now_naive(self) -> datetime:
        """返回与现有数据库/记录格式一致的本地无时区权威 datetime。"""
        return datetime.fromtimestamp(self.now_epoch())

    def now_str(self, fmt: str = "%Y-%m-%d %H:%M:%S") -> str:
        return self.now_naive().strftime(fmt)

    def status(self) -> TimeSyncStatus:
        with self._lock:
            return TimeSyncStatus(
                synced=self._synced,
                source=self._source,
                offset_ms=self._offset_ms,
                rtt_ms=self._rtt_ms,
                synced_at=self._synced_at,
                server_count=self._server_count,
                last_error=self._last_error,
            )

    def sync_now(
        self,
        *,
        timeout: float = 1.5,
        target_samples: int = 3,
        hub_base_url: str = "",
    ) -> TimeSyncStatus:
        """并发轮询阿里/腾讯 14 台 NTP 节点，取中位数校时；失败时自动回退总后台时钟。"""
        servers = list(self._servers)
        # 交错排列阿里云与腾讯云节点，确保第一批就覆盖双厂商双高可用
        aliyun = [s for s in servers if "aliyun" in s]
        tencent = [s for s in servers if "tencent" in s]
        others = [s for s in servers if s not in aliyun and s not in tencent]
        ordered: list[str] = []
        for idx in range(max(len(aliyun), len(tencent))):
            if idx < len(aliyun):
                ordered.append(aliyun[idx])
            if idx < len(tencent):
                ordered.append(tencent[idx])
        ordered.extend(others)

        samples: list[NtpSample] = []
        batch_size = 6
        for start in range(0, len(ordered), batch_size):
            if len(samples) >= target_samples:
                break
            chunk = ordered[start : start + batch_size]
            with ThreadPoolExecutor(max_workers=len(chunk)) as pool:
                futs = [pool.submit(query_sntp_once, host, timeout=timeout) for host in chunk]
                for fut in as_completed(futs):
                    try:
                        smp = fut.result()
                    except Exception:
                        smp = None
                    if smp is not None:
                        samples.append(smp)
                        if len(samples) >= target_samples:
                            break

        if samples:
            offsets = [s.offset_sec for s in samples]
            med_offset = float(statistics.median(offsets))
            best = min(samples, key=lambda s: abs(s.offset_sec - med_offset))
            now_sys = time.time()
            now_mono = time.monotonic()
            with self._lock:
                self._synced = True
                self._anchor_epoch = now_sys + med_offset
                self._anchor_mono = now_mono
                self._offset_ms = round(med_offset * 1000.0, 1)
                self._rtt_ms = best.rtt_ms
                self._source = best.server
                self._server_count = len(samples)
                self._synced_at = datetime.fromtimestamp(self._anchor_epoch).strftime("%Y-%m-%d %H:%M:%S")
                self._last_error = ""
            return self.status()

        # 外网 NTP 不可达时尝试降级到内网总后台权威时间
        if hub_base_url:
            hub_smp = query_hub_time(hub_base_url, timeout=max(1.5, timeout))
            if hub_smp is not None:
                now_sys = time.time()
                now_mono = time.monotonic()
                with self._lock:
                    self._synced = True
                    self._anchor_epoch = now_sys + hub_smp.offset_sec
                    self._anchor_mono = now_mono
                    self._offset_ms = round(hub_smp.offset_sec * 1000.0, 1)
                    self._rtt_ms = hub_smp.rtt_ms
                    self._source = hub_smp.server
                    self._server_count = 1
                    self._synced_at = datetime.fromtimestamp(self._anchor_epoch).strftime("%Y-%m-%d %H:%M:%S")
                    self._last_error = ""
                return self.status()

        with self._lock:
            self._last_error = "14 台阿里/腾讯 NTP 节点均不可达，当前使用本机系统时钟"
        return self.status()


# 全局默认权威时钟单例
global_clock = AuthoritativeClock()
