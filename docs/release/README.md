# VaristorPro V3.1 发布目录说明

更新日期：2026-11-24

本文件是发布目录说明源文件。运行仓库根目录 `build_v31.bat` 后，它会被复制到生成的 `release/README.md`；生成目录应包含：

```text
release\
├─ VaristorPro.exe    # 正式单文件 EXE（PySide6 + pyqtgraph V3.1.0，原名 U1mATester.exe）
├─ version.json
├─ sounds\
├─ docs\
├─ portable\          # 便携版(含 portable.flag，配置/日志/SQLite 保存在同目录 data\)
├─ output\            # Inno Setup 输出(需用 Inno Setup 6 重新编译安装包)
└─ ACCEPTANCE.md      # 发布验收清单与记录
```

安装版请用 Inno Setup 6 编译 [`installer/installer.iss`](../../installer/installer.iss)。

当前 V3.1.0（PySide6 + pyqtgraph）包含 Win11 Fluent 浅色/深色双主题原子同步切换、可最大化自适应窗口（最小 `1280×800`）、交互式 V-I 曲线（光标最近点悬停 Tooltip、指针中心滚轮缩放、拖拽选点/平移、底部进度条与回放滑条、复位视图）、完整在线协作能力（分享数据收发双向视图、带自动截图与回复查询的反馈工单、30s SSO 免登直达个人网页后台、内置进度条与 **SHA-256 必填**校验的原路径覆盖自更新）、14 节点阿里云 + 腾讯 NTP 自动授时与 SQLite3 WAL 本地持久化、模拟器一键启动与 12 种故障演练面板，以及 `sounds` 目录内 A 组工业设备提示音。

当前发布产物支持单文件 Excel 导出（测试概要、12 列采样数据、带时区时间戳的通信事件；`openpyxl` 延迟加载；调试阈值使用非标准命名/标签；原始帧已脱敏）、桌面默认保存路径，以及与桌面共用日志着色/行距规则、含矢量 V-I 曲线与完整关断反馈字段的离线 HTML 报告。诊断包仅含 `app.sanitized.json`，不含明文令牌。

升级原则：安装器只覆盖程序与只读资源，**不覆盖** `ProgramData\U1mATester\calibration`。
