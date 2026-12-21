"""安装版 / 便携版目录规范。

安装版:
  程序: {app}/
  配置/标定/日志: C:\\ProgramData\\U1mATester\\
  测试结果: Documents\\U1mATester\\

便携版:
  全部相对 EXE 旁 data\\ 镜像同结构。
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

from .version import APP_NAME_SHORT


def _is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def app_dir() -> Path:
    """程序安装/解压根目录(只读资源所在处)。"""
    if _is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def resource_dir() -> Path:
    """打包资源目录: sounds / docs / resources。"""
    # PyInstaller one-file 把 --add-data 解压到 _MEIPASS；裸 EXE 旁没有
    # sounds/ 时必须读取这里，否则 SoundService 会生成短默认音。
    bundle = getattr(sys, "_MEIPASS", None)
    return Path(bundle).resolve() if bundle else app_dir()


def _deployed_resource_dir(name: str) -> Path:
    """外置资源允许现场替换；不存在时回退到 one-file 内嵌资源。"""
    external = app_dir() / name
    if external.is_dir():
        return external
    return resource_dir() / name


def is_portable_mode() -> bool:
    if os.environ.get("U1MA_PORTABLE", "").strip() in ("1", "true", "TRUE", "yes", "YES"):
        return True
    flag = app_dir() / "portable.flag"
    if flag.is_file():
        return True
    # 开发态默认便携(写在仓库旁 data/)
    if not _is_frozen():
        return True
    # 安装到 Program Files 视为安装版
    app = str(app_dir()).lower().replace("/", "\\")
    if "\\program files" in app:
        return False
    # 其它冻结部署默认便携,避免无权限写 ProgramData
    return True


@dataclass(frozen=True)
class AppPaths:
    portable: bool
    app_root: Path
    config_dir: Path
    calibration_dir: Path
    device_dir: Path
    logs_dir: Path
    backup_dir: Path
    results_dir: Path
    csv_dir: Path
    reports_dir: Path
    export_dir: Path
    sounds_dir: Path
    docs_dir: Path

    @property
    def app_config_path(self) -> Path:
        return self.config_dir / "app.json"

    @property
    def serial_config_path(self) -> Path:
        return self.config_dir / "serial.json"

    @property
    def app_icon_path(self) -> Path:
        res = _deployed_resource_dir("resources")
        for name in ("app_icon.ico", "app_icon.png"):
            candidate = res / name
            if candidate.is_file():
                return candidate
        return res / "app_icon.ico"


def resolve_paths() -> AppPaths:
    # 测试隔离:避免读写开发机上的 data/config 导致弹窗卡住自动化
    if os.environ.get("U1MA_TEST", "").strip() in ("1", "true", "TRUE", "yes", "YES"):
        import tempfile
        root = Path(tempfile.mkdtemp(prefix="u1ma_test_"))
        return AppPaths(
            portable=True,
            app_root=root,
            config_dir=root / "config",
            calibration_dir=root / "calibration",
            device_dir=root / "device",
            logs_dir=root / "logs",
            backup_dir=root / "backup",
            results_dir=root / "Results",
            csv_dir=root / "CSV",
            reports_dir=root / "Reports",
            export_dir=root / "Export",
            sounds_dir=_deployed_resource_dir("sounds"),
            docs_dir=_deployed_resource_dir("docs"),
        )
    root = app_dir()
    portable = is_portable_mode()
    if portable:
        data = root / "data"
        config = data / "config"
        calibration = data / "calibration"
        device = data / "device"
        logs = data / "logs"
        backup = data / "backup"
        results_root = data / "Results"
        csv_dir = data / "CSV"
        reports = data / "Reports"
        export = data / "Export"
    else:
        program_data = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / APP_NAME_SHORT
        config = program_data / "config"
        calibration = program_data / "calibration"
        device = program_data / "device"
        logs = program_data / "logs"
        backup = program_data / "backup"
        docs = Path.home() / "Documents" / APP_NAME_SHORT
        results_root = docs / "Results"
        csv_dir = docs / "CSV"
        reports = docs / "Reports"
        export = docs / "Export"

    return AppPaths(
        portable=portable,
        app_root=root,
        config_dir=config,
        calibration_dir=calibration,
        device_dir=device,
        logs_dir=logs,
        backup_dir=backup,
        results_dir=results_root,
        csv_dir=csv_dir,
        reports_dir=reports,
        export_dir=export,
        sounds_dir=_deployed_resource_dir("sounds"),
        docs_dir=_deployed_resource_dir("docs"),
    )


def ensure_runtime_dirs(paths: AppPaths | None = None) -> AppPaths:
    """创建可写目录(不覆盖已有配置/标定文件)。"""
    p = paths or resolve_paths()
    for d in (
        p.config_dir,
        p.calibration_dir,
        p.device_dir,
        p.logs_dir / "app",
        p.logs_dir / "serial",
        p.logs_dir / "fault",
        p.logs_dir / "audit",
        p.backup_dir,
        p.results_dir,
        p.csv_dir,
        p.reports_dir,
        p.export_dir,
    ):
        d.mkdir(parents=True, exist_ok=True)
    return p
