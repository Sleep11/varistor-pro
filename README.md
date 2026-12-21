# VaristorPro · 氧化锌压敏电阻 U1mA 智能测试系统

[![License: MITNC-1.0](https://img.shields.io/badge/License-MITNC--1.0-red.svg)](./LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](#从源码运行)
[![Protocol 0.3](https://img.shields.io/badge/Protocol-0.3-green.svg)](./docs/串口协议.md)

> 项目已由旧名 `HV-VI-Tector` / `U1mATester` 正式更名为 **VaristorPro**，当前已清理历史 0.2 冗余代码，全面聚焦协议 0.3 全栈与协作总后台（V3.1.0）。桌面客户端默认离线运行，不内置任何私有服务器地址，可按需连接自部署的 Docker 协作总后台。

Windows 上位机与 Docker 协作总后台全栈方案：

- **协议 0.3（当前，PC 主导单步轮询）**：HELLO 握手、CRC-16 校验、PC 逐轮发送 `SET` 单步控制，结果由纯 `Decimal` 插值计算。**当前软件版本 V3.1.0。**
- **协议 0.2（历史参考）**：旧协议与 0.3 不兼容，不作为 0.3 真实硬件的回滚版本；历史设计文档保留于 `docs/` 中以便追溯。

> **安全警告:** 这是上位机和协议实现,不是高压安全控制器。5kV/30kV 可能致命,电脑、Windows 调度和串口通信均不能承担安全关断。真实设备必须由控制板和独立硬件完成限流、比较器关断、门盖联锁、急停、自动放电、残压检测及可靠接地。本软件任何界面状态都不能替代硬件关断反馈。**未完成真实高压验证、校准与安全验收前,本软件不得用于真实高压测试。**

## 当前状态

| 项目 | 状态 |
| --- | --- |
| 协议 0.3:HELLO 握手 + 版本门禁 | 已实现 |
| 协议 0.3:PC 单步轮询(SET/SEQ/OUT ↔ DATA) | 已实现 |
| CRC-16/CCITT-FALSE、SESSION/SEQ/OUT 严格匹配 | 已实现 |
| 协议 0.3 模拟 MCU(状态机 + 故障注入) | 已实现 |
| 协议 0.3 V3.1.0 仪表盘界面（PySide6 + pyqtgraph） | 已实现（专属工业蓝电光 V-I 图标、Fluent 浅色/深色原子同步切换、可最大化、大 V/I、HV/残压、阶段条、多曲线叠加对比） |
| 协作总后台（Docker: MySQL 8.0 + Redis 7 + FastAPI + Nginx SPA） | 已实现，支持自部署（默认监听 `:18080`，详见 [server/README.md](./server/README.md)；10 张表 + 13 条外键与复合索引、Redis 登录防暴破限流、首页 3 样式趋势图 + 4 类质量分析图表 + 固定双层顶栏防按钮跳动、测试机台台账与校准预警、定时备份与 `/downloads/` 客户端下载中心） |
| 纯 Decimal 非线性系数 α（U0.1mA 插值）与测试机台绑定 | 已实现（桌面端与总后台统一纯 Decimal 算法，Excel/HTML/CSV/图表全链路展示） |
| A 组工业提示音 / 声音队列 / 诊断包 / About | 已实现 |
| 便携版 + Inno Setup 安装脚本 | 已实现(`build_v31.bat` / `installer/installer.iss`) |
| 单文件 Excel 导出(测试概要 + 采样数据 + 当前 SESSION 通信事件) | 已实现 |
| 0.2 旧协议冗余入口 (`app.py`) | 已清理（历史规范文档完整保留于 `docs/`） |
| 14 节点阿里云 + 腾讯 NTP 自动对时与本地 SQLite3 WAL | 已实现（桌面端与服务端双端自动授时，带权威时间戳入库） |
| 客户端 SSO 免登直达网页后台 & 原路径覆盖自更新 | 已实现（30s 一次性 Redis 票据 + 内置进度条下载/SHA-256 校验/原路径覆盖重启） |
| 单片机固件核心骨架（C99 协议 0.3 + Modbus RTU + Fail-Safe 状态机） | 核心骨架已完成（`firmware/stm32_gateway/`，GCC `-Werror` 零告警、主机测试 `3/3` 与 Python↔C99 联调通过；待实板 HAL 驱动与高压电源寄存器表绑定） |
| DAC、ADC、高压模块和测量电路 | 商用混合架构与厂家采购索取清单已归档（`docs/hardware/`），待硬件采购与实装 |
| 真实氧化锌电阻片高压验证 | 未进行 |
| 计量校准与安全认证 | 未进行 |

## 2026-11 协作总后台、质量分析图表、非线性系数 α 与设备台账升级

- **Docker 化协作总后台**（详见 [server/README.md](./server/README.md)）：MySQL 8.0（10 张表、13 条外键）+ Redis 7（会话令牌、热点缓存、幂等锁、登录防暴破限流）+ FastAPI + Nginx Fluent 深/浅色 SPA，支持复制 `server/.env.example` 为 `.env` 配置强密码后一键启动，并内置 `/downloads/` 客户端下载中心。桌面客户端默认离线运行，启用协作功能时在「登录后台」或「设置 → 云端」中填写自建总后台地址即可。
- **质量分析图表页（4 类交互式图表 + 一键导出高清 PNG）**：U1mA–I75 工艺规格合格框散点图（点击散点直达 V-I 曲线）、SPC 时间序列控制图（U1mA / I75 / α 三切 + ±3σ 与 USL/LSL）、U1mA 分布直方图与批次良率/Cpk 对比、工程师工作量 / 机台对比 / 异常停止原因帕累托图。
- **纯 Decimal 非线性系数 α（Alpha）**：在不修改硬件协议前提下，按采集顺序纯 `Decimal` 插值 `U0.1mA (100µA)` 并自动计算 `α = 1 / log10(U1mA / U0.1mA)`，桌面端、总后台、图表与 Excel/HTML/CSV 报告全面透出。
- **测试机台台账（人 + 机 + 料溯源）**：新增 `test_devices` 表与校准周期到期预警，桌面端「设置 → 云端」支持配置本机机台编号，上传自动关联并在总览仪表盘与台账页提醒到期校准。
- **专属工业图标与离线补传**：新增多尺寸 EXE 程序图标与 Web Favicon；客户端登录自动同步离线测试记录、待发分享与反馈草稿，支持多选同事批量分享与 2–5 条 V-I 曲线叠加对比。

## 2026-08-14 首页与导出增强

以下功能已在当前源码实现；正式 EXE 与安装包需以本次构建和发布验收记录为准：

- 首页区域 1：实际电压/实际电流标题改为深黑粗体并严格对称，数字继续使用蓝/绿大字。
- 左侧空白区：增加只读“测试准备”卡片，复用现有连接、握手、参数和高压/残压状态。
- 右侧空白区：增加“本轮运行”和“安全确认”，只陈列 Coordinator 已确认的安全证据，不提供物理接触授权。
- 数据导出：CSV 升级为单个 `.xlsx`，默认打开桌面目录，包含测试概要、采样数据、通信事件三个工作表。
- 测试报告：保留 HTML，重做为结论优先、含矢量 V-I 曲线、适合 A4 打印的正式报告。
- 声音：保留 A 组音色与播放优先级，通过素材归一化和限幅提高外放响度。

### 当前窗口与视觉策略

- 界面与绘图已迁移至 **PySide6 + pyqtgraph**（不再保留 Tkinter V3.1 回退路径），采用 Win11 Fluent 卡片式设计，顶部工具栏支持一键切换 **Fluent 浅色 / Fluent 深色** 主题并自动持久化（设置窗「高级」页亦可切换）。
- 主窗口默认尺寸为 `1280×800`（适配 1920×1080 @125% DPI），设置为最小尺寸并支持自由缩放与最大化，缩放时左右控制/结果栏保持锚定，中央大数字与曲线绘图区自适应扩展。
- 曲线采用 `pyqtgraph.PlotWidget` 复用固定图元更新（含面积填充、悬浮十字准星与光标实时读数），不做全量清空重建。
- Excel 组件仅在首次导出 Excel 时由现有导出工作线程加载，应用启动和 HTML 报告路径不再提前加载 `openpyxl`。
- 125%/150% DPI 与不同显示器工作区仍需目标设备人工验证。

完整边界、布局、字段、列宽、打印规则和验收条件见 [V3.1 首页信息密度、Excel、报告与声音增强设计](./docs/superpowers/specs/2026-08-14-v31-dashboard-excel-report-audio-design.md)，实施记录见 [对应实施计划](./docs/superpowers/plans/2026-08-14-v31-dashboard-excel-report-audio-implementation.md)。

后续硬件、固件和验证步骤见 [后续开发规划](./docs/后续开发规划.md)，协议 0.3 设计见 [升级方案](./docs/氧化锌电阻片高压测试程序升级方案.md)，实施记录见 [协议 0.3 实施计划](./docs/协议0.3实施计划.md)，文献收集见 [外部资料与文献清单](./docs/外部资料与文献清单.md)。

## 文档导航

| 文档 | 适合谁 |
| --- | --- |
| [Cursor 全栈交叉验证与深度审计交付手册](./docs/CURSOR_CROSS_VALIDATION_GUIDE.md) | **代码审计 / 交叉验证首选** — 软件功能、网页样式、双链路协议与硬件/STM32 固件四大专项检查表与审查 Prompt |
| [协议边界收紧（2026-11-25）](./docs/协议边界收紧_2026-11-25.md) | 协议 0.3 与插值现行硬边界（负采样拒绝、`BELOW_RANGE` 上界、`STEP_MAX`、I75 回落无效） |
| [双端界面视觉打磨记录（2026-11-25）](./docs/界面视觉打磨记录_2026-11-25.md) | 桌面端与网页总后台/下载页浅深色 Fluent 视觉收紧与双主题实测记录 |
| [文档总览](./docs/README.md) | 全部文档分类与维护边界 |
| [学习路线](./docs/学习路线.md) | **新人首选** — 完全不懂时最快上手 |
| [项目说明](./docs/项目说明.md) | 项目是什么、谁做什么、当前进度 |
| [控制板最低实现清单](./docs/控制板最低实现清单.md) | 硬件/固件同事 — 串口命令、DATA 格式、OUT→DAC |
| [商用设备安全高可用硬件搭建方案](./docs/hardware/商用设备安全高可用硬件搭建方案.md) | 硬件采购与电气集成 — 市面成熟商用电源对比、安全联锁/自动泄放 BOM 与四步联调 |
| [双链路通信协议联合评审与软硬件实现清单](./docs/hardware/双链路通信协议联合评审与软硬件实现清单.md) | 协议/硬件联合评审 — 协议 0.3 + Modbus RTU V1.02 优缺点、高压 EMI 防护与 6 项协同优化 |
| [高压电源厂家技术规格与协议索取清单](./docs/hardware/高压电源厂家技术规格与协议索取清单.md) | 电源采购对接 — 可直接发厂家的技术规格与 Modbus 寄存器索取表 |
| [STM32 C99 安全控制网关核心骨架](./firmware/stm32_gateway/README.md) | 嵌入式开发者 — 零 `malloc` 协议 0.3 + Modbus RTU + Fail-Safe 状态机源码与测试 |
| [使用说明](./docs/使用说明.md) | 操作员 — 界面按钮、连接步骤、常见问题 |
| [串口协议](./docs/串口协议.md) | 固件开发者 — 协议 0.3 完整规范 |
| [V3.1 首页信息密度、Excel、报告与声音增强设计](./docs/superpowers/specs/2026-08-14-v31-dashboard-excel-report-audio-design.md) | 当前 UI/导出/报告/声音增强规格 |

## 功能(协议 0.3 / V3.1.0)

- 连接后自动 HELLO 握手:校验 `PROTOCOL=0.3`、设备型号/固件/校准、下行 Profile ID 与 SHA-256
- 自动 STATUS 查询取得 ARM_TOKEN 与残压安全证据,未就绪不能开始测试
- PC 主导单步轮询:任意时刻最多一个未完成 SET,SEQ/SESSION/OUT/SAMPLE_ID 严格关联
- 达到阈值后仅当控制板确认 `TARGET_REACHED + OUTPUT_COMMAND_DISABLED=1 + HV_DISABLE_FEEDBACK=1` 时结果有效
- 顶部：标题 + 连接/HV/测试状态 + 固定槽位模拟提示（切换模拟器不挤压界面）+ 全局紧急停止 + **深浅主题切换 / 设置（内含「关于」页签） / 反馈（含自动截图与我的回复工单） / 登录后台**；页签行包含 **首页 / 分享数据 / 操作日志 / 通信调试 / 诊断信息** 及右侧 **我的数据（已登录时 30s 免登直达个人网页后台） / 检查更新（内置下载；SHA-256 必填，缺失或失败均阻断安装；通过后原路径覆盖安装）**
- 左侧：产品编号/批次/备注（关联测试数据记录，与「反馈」独立）、模式（默认「真实串口」）、串口/参数（始终可见，切模拟器自动禁用无关串口控件，非标准调试阈值免弹窗直启）、连接状态按钮、开始/停止/紧急关断
- 中央：实际电压/电流大数字 + 精简曲线工具栏（坐标切换、`复位视图`、清除显示、`实时刷新`、OUT/SEQ/延迟）+ pyqtgraph V-I 渐变曲线（上方提示：**左键选点 · 右键平移 · 右键双击复原 · 滚轮缩放**，含悬停最近点 Tooltip 及底部本轮进度条与回放滑条）
- 「分享数据」内置三栏工作台：每次测完自动按 SESSION 去重入库并默认同步后台（已移除易重复收录的手工收录按钮）；左侧清晰区分 **「我的测试 / 收到分享 / 我发出的 / 团队共享库」** 与同事双向计数 `(收X / 发Y)`，点击同事支持按「全部互动 / TA 发给我 / 我发给 TA」切换；中间支持交互式曲线、多曲线叠加对比与勾选 **公开到团队共享库**
- 右侧:测试结果(U1mA / 0.75U1mA / I75)+ 数据操作(导出 Excel / 报告 / 丢弃)+ 本轮运行与安全证据;宽度固定不可左右拖
- 顶部导航:首页 / 操作日志 / 通信调试 / 诊断信息四个固定页面;不再使用可拖动分隔条；三页日志统一 1.55 倍行距与红/黄/绿故障自动着色（与导出 HTML 共用同一套规则）
- 主窗口最小尺寸 `1280×800`，支持自由拖拽缩放与最大化，首页不使用滚动条；全部下拉框统一采用主题色小号下箭头（▼）
- 顶部:阶段条 + 全宽状态栏(状态偏左,版本/SESSION 等技术信息偏右,SESSION 可缩略)
- 清除显示:只清实时 V/I 与曲线,右侧最终结果与磁盘文件保留;开始新测试时重置结果区
- 纯 `Decimal` 插值计算 U1mA、0.75U1mA、漏电流 I75
- 导出单个 Excel:`测试概要`、`采样数据`、`通信事件`三个工作表；概要含状态中文/原始代码、通信统计与「是否标准 U1mA 测试」；采样含 `I_BOUND_UA` 与两个关断反馈；事件带本地时区时间戳；**原始帧与通信事件已脱敏 `ARM_TOKEN` 等敏感字段**；保存对话框默认打开桌面；标准测试文件名以 `U1mA测试数据_` 开头，调试阈值以 `调试阈值{N}uA测试数据_` 开头；后台导出期间禁止丢弃数据
- HTML 报告顶部显示导出时间和当前时区，停止原因、残压状态按“中文说明（原始代码）”展示；标准测试文件名以 `U1mA测试报告_` 开头，调试模式标题/命名带实际阈值
- HTML 报告:结论优先、内嵌矢量 V-I 曲线、正式采样附录与打印隐藏的 RAW/日志附录（附录同样脱敏）
- 模拟器模式内置 13 种故障注入;模拟器默认快速响应(已无「模拟真实节奏」开关)
- 声音使用 `sounds` 下 A 组工业设备提示音:连接、开始、残压安全分别单次提示;正常到达目标/高压关闭不重复播报;故障音可打断普通队列,紧急关断优先播放关断警报
- 诊断页按 250ms 限频刷新,集中显示连接线程、设备协议、安全状态、SESSION/SEQ/OUT/SAMPLE_ID、冻结参数、通信错误计数、UI/声音线程和最近错误;界面与诊断 ZIP **不包含** `ARM_TOKEN`/`auth_token`/`api_key` 原文（配置仅导出 `app.sanitized.json`）

## 运行环境

- Windows 10 或 Windows 11,64 位
- 打包 EXE 无需安装 Python
- 真实串口模式需安装控制板对应的 USB 转串口驱动(CH340、CP210x、FT232 等)

### 打包产物

```text
dist\VaristorPro.exe                             协议 0.3 V3.1 正式名（当前，build_v31.bat）
release\portable\VaristorPro.exe                 便携版（含 portable.flag）
release\output\VaristorPro-Setup-3.1.0.exe       安装版（Inno Setup，需本机编译）
```

`dist/`、`build/` 与 `release/` 都是可再生成目录并已加入 `.gitignore`。正式构建见 `build_v31.bat`，安装脚本见 `installer/installer.iss`，验收清单源文件见 [docs/release/ACCEPTANCE.md](./docs/release/ACCEPTANCE.md)。

### 从源码运行

- Python 3.10 或更高版本
- `python -m pip install -r requirements.txt`（`pyserial`、`openpyxl`、`PySide6`、`pyqtgraph`、`numpy`）

```powershell
python -m voltage_current_tester.app_v3    # VaristorPro 协议 0.3 V3.1.0（PySide6 + pyqtgraph）
```

> **依赖许可提示：** V3.1 桌面界面与绘图依赖 `PySide6`（主要涉及 LGPL 等开源许可）、`pyqtgraph`（MIT）、`numpy`（BSD）、`pyserial`（BSD）和 `openpyxl`（MIT），安装脚本中文翻译文件 `installer/ChineseSimplified.isl` 保留上游作者版权声明。对外或商业分发打包程序时请注意核对动态链接、版权与随附许可文本要求，具体以各依赖库官方许可证原文为准。

或双击 / 运行:

```text
启动软件V3.pyw     # 协议 0.3 V3.1.0
run.bat            # 同上(pythonw -m ...app_v3)
```

## 快速开始(0.3 版)

### 模拟器模式(无设备验证)

1. 将模式切换到"模拟器"：无关的串口/波特率/刷新串口自动禁用，绿色主按钮直接变为可点击的 **`开始模拟测试`**，顶部黄色警示语旁出现 **`模拟器演练`** 入口。
2. 直接点击`开始模拟测试`即可自动连接、握手并逐轮发送 SET，约 200 轮到达阈值，结果区显示 `U1mA≈5000V`、`0.75U1mA≈3750V`、漏电流≈3uA；也可点顶部`模拟器演练`一键运行「标准 U1mA / 快速采样 (STEP=20) / 低压调试 (500uA)」或演练 12 种内置故障注入（故障后点击开始即可自动复位恢复）。
3. 曲线支持光标划过显示最近点 `V/I/OUT/SEQ` Tooltip、滚轮以指针为中心缩放、`选点/平移` 拖拽切换、双击或点击`复位视图`恢复全览，以及底部本轮进度条与回放滑条精准定位任意采样点。
4. 右侧`导出 Excel` / `导出测试报告`；保存对话框默认打开桌面，顶部进入「操作日志 / 通信调试 / 诊断信息」可查看 1.55 倍行距及红/黄/绿故障自动着色。

模拟数据只验证软件流程,不能作为产品测试结果。

### 连接真实控制板(0.3 固件)

1. 安装驱动并连接控制板,切换到"真实串口",选择 COM 口与波特率。
2. 点击`连接设备`;HELLO 握手不匹配时禁止开始测试。
3. 确认参数后点击`开始测试`。残压未安全时禁止再次开始。

### 连接自建协作总后台（可选）

桌面客户端默认以**离线模式**运行，不预置任何远程服务器地址：

1. 按 [server/README.md](./server/README.md) 配置 `server/.env` 并执行 `docker compose up -d --build` 启动本地或局域网总后台（默认端口 `:18080`）。
2. 在桌面客户端点击右上角「离线模式 / 登录后台」或打开「设置 → 云端」，填入您自建的总后台地址（如 `http://127.0.0.1:18080` 或局域网地址）并登录，即可启用自动同步、同事分享、工单反馈、SSO 免登与检查更新。

## 计算方法(0.3)

全部使用标准库 `Decimal`,局部 `Context(prec=28, rounding=ROUND_HALF_EVEN)`,显示量化不回写计算值:

```text
U1mA   = V1 + (LIMIT - I1) / (I2 - I1) * (V2 - V1)   # 第一组 I1 < LIMIT <= I2 的连续相邻有效点
U0.1mA = 在 100µA 处遵循相同单调与有效点契约线性插值
α      = 1 / log10(U1mA / U0.1mA)                     # 氧化锌压敏非线性系数（仅当 U1mA > U0.1mA > 0）
V75    = 0.75 * U1mA                                  # Decimal("0.75")
I75    = I3 + (V75 - V3) / (V4 - V3) * (I4 - I3)     # 第一组 V3 <= V75 <= V4 的相邻有效点
```

有效点要求:`V_STATUS=OK`、`I_STATUS=OK` 且 `V>=0`、`I>=0`;U1mA 取第一组相邻有效点且两点必须 `OUT2>OUT1`、`V2>V1`、`I2>I1`（第一组不单调则整段无效）;`BELOW_RANGE` 及负值等无效点隔断,不跨段拼接;I75 遇相邻有效点电压下降则整段无效（不得用后续回升点补算）,等压点跳过且不外推;没有跨过阈值时结果保持 `-`。

## 系统结构(0.3)

```text
电脑软件(协议 0.3)
  -> HELLO 握手 / STATUS 残压门禁 / SET 单步轮询(最多一个未完成请求)
USB 串口
控制/安全网关(未来固件)
  -> 本地状态机、DAC 控制、ADC 采样、硬件使能、本地过流关断、看门狗
  -> 厂家设备适配层 + Downstream Device Profile(如泰思曼 Modbus,资料未齐)
高压模块
  -> 对产品逐步升压
测量电路
  -> 隔离、缩放后的实际 V/I 送回控制板 ADC
电脑软件
  -> 校验、记录、插值计算 U1mA / 0.75U1mA / 漏电流
```

## 项目结构

```text
voltage_current_tester/
  app_v3.py           # 协议 0.3 V3.1.0 PySide6 + pyqtgraph Fluent 主界面（当前默认，无 Tk V3.1 回退）
  qt_widgets.py       # PySide6 控件（统一下拉箭头、行号语义日志框、交互式 pyqtgraph 曲线视图）
  ui_theme.py         # Win11 Fluent 浅色 / 深色双主题 QSS 与 Windows 原生标题栏适配
  log_highlighting.py # 桌面三页日志与导出 HTML 共用的红/黄/绿分级着色与通信 Token 规则
  collaboration.py    # 本地 SQLite3 WAL 持久化、按 SESSION 去重、收/发分享箱与反馈队列
  cloud_client.py     # 零外部依赖 REST API v1 客户端（登录、SSO 票据、截图反馈、SHA-256 必填校验更新下载）
  sensitivity.py      # ARM_TOKEN / Bearer / api_key 等敏感字段脱敏
  diagnostics.py      # 诊断包（仅 sanitized 配置 + 脱敏日志）
  time_sync.py        # 14 节点阿里云 + 腾讯 SNTP 自动授时与本地单调偏移保护
  exporting.py        # 单文件 Excel（懒加载 openpyxl，含 U0.1mA/α/机台/授时来源）与 HTML 测试报告导出
  chart_view.py       # 曲线抽稀与缓存
  backends.py         # 真实串口 + 模拟器(0.3，含 12+ 故障注入)
  coordinator.py      # PC 单步协调器(0.3 状态机)
  protocol.py         # 协议 0.2 + 0.3 帧层(CRC/解析)
  calculations.py     # 纯 Decimal 插值（U1mA / U0.1mA / α / 0.75U1mA / I75）
  profiles.py         # Hardware Profile(模拟器固定向量)
  eventlog.py         # JSONL 事件记录
  paths.py / settings.py / version.py / sound_service.py
server/               # Docker 化协作总后台（MySQL 8.0 + Redis 7 + FastAPI + Nginx SPA/Canvas 引擎/下载中心）
firmware/stm32_gateway/ # C99 零 malloc STM32 安全控制网关核心（协议 0.3 + Modbus RTU V1.02 + Fail-Safe FSM + HAL 模板）
resources/            # 多尺寸 EXE 图标（.ico/.png/.svg）
test_cases/           # 单元测试(协议 0.3 + 纯 Decimal + Qt UI/图表/协作 + 云端 + 脱敏 + Python↔C99 跨语言 + 文档一致性，210 项全通过)
docs/                 # 使用、协议、硬件、规划、发布与设计文档
sounds/               # 当前正式声音素材
installer/            # Inno Setup 安装配置
tools/                # 可重复执行的维护工具（打包归档、图标生成、探针）
启动软件V3.pyw / run.bat
build_v31.bat / requirements*.txt / version.json
```

## 验证与打包

运行全部测试:

```powershell
$env:U1MA_TEST='1'; $env:U1MA_MUTE='1'
python -m unittest discover -s test_cases -v
python -m unittest test_cases.test_docs -v   # 文档一致性
```

2026-08-14 目录整理后已完成一次完整测试、PyInstaller 构建、Inno Setup 编译和 EXE 启动冒烟；最终测试数量以本次提交前的验证结果为准，产物 SHA-256 记录保存在 [发布验收清单](./docs/release/ACCEPTANCE.md)。仓库不保留 EXE、安装包或 PyInstaller 中间产物。

正式 V3.1 打包:

```powershell
.\build_v31.bat
```

## 构建产物管理规则

1. `build/`、`dist/`、`release/` 只保存本机最新构建，不提交 Git；需要时由 `build_v31.bat` 和 Inno Setup 重新生成。
2. 源码、锁定依赖、声音、版本文件、安装脚本和发布验收记录必须提交 Git，以 `git commit` 作为可追溯基线。
3. 正式交付的 EXE/安装包应发布到 GitHub Release 或独立交付目录，不在源码仓库中长期堆积历史二进制。
4. `data/`、标定、日志和测试结果属于本地运行数据，不随项目清理删除，也不提交 Git。

## 已知限制

- 0.3 STM32 C99 安全控制网关核心（`firmware/stm32_gateway/`）已完成主机单测与 Python 跨语言联调，但板级 HAL 驱动（DAC/ADC/安全继电器 GPIO）仍为移植占位，尚未在真实控制板与高压模块上联调;
- 泰思曼等高压电源的下行 Modbus 参数未取得,Downstream Profile 只有模拟固定向量;
- 当前插值采用相邻点线性计算,采样点过稀时氧化锌非线性区误差会增大;
- 0.3 界面未实现"0.75U1mA 二次稳压实测"(缺产品标准,见升级方案 §10.3);
- 协作总后台默认通过 HTTP (`:18080`) 提供局域网自部署服务，如需公网或跨网段传输建议前置 HTTPS 反向代理;
- 125%/150% DPI、不同显示器工作区和 A4 打印预览仍需人工验收；
- 本软件不能替代符合要求的高压测试设备、计量校准或安全认证。

## 开源协议与许可说明

本项目自有源码与文档采用 **[MIT + NO CLAUDE License (MITNC-1.0)](./LICENSE)**（`SPDX-License-Identifier: LicenseRef-MITNC-1.0`，上游协议文本来源：[the-shop/mitnc](https://github.com/the-shop/mitnc)）：

- 除 `LICENSE` 第 2 条定义的 Excluded Party（Anthropic, PBC 及其关联实体、代表其行事的人员及爬虫/训练/评估系统与模型）外，任何个人、团队、科研机构与商业组织均可享有 MIT 风格的使用、复制、修改、合并、发布、分发、再许可与商业使用权限，再分发与衍生作品需保留版权声明与第 2 条排除条款。
- 注：依据 OSI [Open Source Definition](https://opensource.org/osd) 第 5 条，因包含针对特定实体的排除条款，`MITNC-1.0` 在法律分类上属于 **source-available（源码可用）** 自定义许可协议，GitHub 界面会将其识别为自定义协议（`Other`）。
- 本项目依赖的第三方库（如 `PySide6`、`pyqtgraph`、`numpy`、`pyserial`、`openpyxl`、FastAPI、SQLAlchemy 等）及第三方资源文件仍各自遵循其原有开源协议。
