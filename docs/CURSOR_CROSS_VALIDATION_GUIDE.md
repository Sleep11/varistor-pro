# VaristorPro 全栈交叉验证与深度审计交付手册（Cursor 审查基线）

> **文档用途**：本手册专为 **Cursor（或独立资深工程师）** 对 **VaristorPro V3.1.0（协议 0.3 全栈）** 进行交叉验证、漏洞挖掘、样式核查、协议一致性校验与硬件安全边界审计而编写。  
> **更新日期**：2026-11-25 · **代码仓库**：`https://github.com/Sleep11/varistor-pro`（`main` 分支）  
> **审查范围**：① 桌面软件功能 ② 网页总后台与前端样式 ③ 上下行双链路通信协议 ④ 硬件安全拓扑与 STM32 C99 固件核心。  
> **缺陷清单与修复状态**：[CURSOR_CROSS_VALIDATION_FINDINGS_2026-11-24.md](./CURSOR_CROSS_VALIDATION_FINDINGS_2026-11-24.md) 与 [协议边界收紧_2026-11-25.md](./协议边界收紧_2026-11-25.md)（P0/P1、高价值 P2 与协议边界收紧已落地；回归 **210/210** + C99 **3/3**）

> [!CAUTION]
> **高压安全红线声明（P0 阻断级）**  
> 本仓库目前交付的是 **Windows 上位机、Docker 协作总后台与 STM32 C99 安全网关核心逻辑**，**尚未完成真实板级驱动移植、高压隔离测试与第三方计量校准**。任何情况下，电脑、Windows 调度、USB 串口及网页后台均**不得**承担高压安全关断职责；真实设备必须依赖独立于 PC 的硬件比较器（`<20 µs`）、门盖联锁、急停回路、常闭自动泄放与残压确认。

---

## 一、仓库全景与源码锚点地图

请 Cursor 按以下目录分工建立代码索引（无需猜测路径）：

| 领域 | 路径 | 核心职责与关键文件 | 当前成熟度 |
| --- | --- | --- | --- |
| **桌面端主界面与主题** | `voltage_current_tester/` | `app_v3.py`（PySide6 主窗口）、`qt_widgets.py`（pyqtgraph 交互曲线/语义日志）、`ui_theme.py`（Win11 Fluent 浅/深双主题 QSS）、`log_highlighting.py` | 已打包发布 V3.1.0 |
| **桌面端协议与算法** | `voltage_current_tester/` | `protocol.py`（协议 0.3 帧/CRC/语义校验）、`coordinator.py`（PC 单步状态机）、`backends.py`（真实串口 + 13 种故障注入模拟器）、`calculations.py`（纯 `Decimal` U1mA/U0.1mA/α/V75/I75） | 已通过全量单测 |
| **桌面端协作、对时与更新** | `voltage_current_tester/` | `collaboration.py`（SQLite3 WAL + SESSION 去重 + 双向分享）、`cloud_client.py`（REST/SSO/截图反馈/**空 SHA 硬阻断**覆盖升级）、`sensitivity.py`（ARM_TOKEN/令牌脱敏）、`diagnostics.py`（仅 `app.sanitized.json`）、`exporting.py`（懒加载 Excel + HTML 报告） | 已与线上联调通过；2026-11-24 安全加固已合入 |
| **总后台 API 与数据库** | `server/api/` & `server/mysql/` | `server/api/app/main.py`、`models.py`、`schemas.py`、`security.py`、`redis_client.py`、`services/alpha_calc.py`、`services/time_sync.py`、`server/mysql/init/01_schema_and_seed.sql` | 支持 Docker 自部署（默认 `:18080`） |
| **网页前端与下载中心** | `server/web/` | `nginx.conf`、`dist/index.html`、`dist/styles.css`、`dist/charts.js`（零依赖 Canvas 引擎）、`dist/app.js`、`dist/downloads-page.html` | 支持 Docker 自部署（`?v=319`） |
| **STM32 C99 安全网关核心** | `firmware/stm32_gateway/` | `include/protocol_v3.h`、`src/protocol_v3.c`、`include/modbus_rtu.h`、`src/modbus_rtu.c`、`include/gateway_fsm.h`、`src/gateway_fsm.c`、`src/stm32_port_example.c`、`tests/` | GCC `-Werror` + 跨语言联调通过；待实板 HAL 绑定 |
| **硬件规范与选型文档** | `docs/hardware/` & `docs/` | `串口协议.md`、`控制板最低实现清单.md`、`商用设备安全高可用硬件搭建方案.md`、`双链路通信协议联合评审与软硬件实现清单.md`、`高压电源厂家技术规格与协议索取清单.md` | 已归档，待厂家回填寄存器表 |
| **自动化测试套件** | `test_cases/` | 覆盖协议 0.3、协调器、纯 `Decimal`、Qt UI/图表/协作、云端/SSO/更新、Python↔C99 跨语言互操作、文档一致性 | `210/210` Python + `3/3` C99 主机套件全通过 |

---

## 二、快速基线验证命令（Cursor 审查前必跑）

在仓库根目录执行以下命令，确认本地环境与基线状态（Windows PowerShell）：

```powershell
# 1. Python 全量单元测试（含 Qt UI、协议 0.3、纯 Decimal、协作、Python↔C99 跨语言联调与文档一致性）
$env:U1MA_TEST='1'; $env:U1MA_MUTE='1'
.\.venv\Scripts\python.exe -m unittest discover -s test_cases -v

# 2. C99 STM32 安全网关严格编译与主机单元测试（需 gcc 在 PATH）
Set-Location firmware\stm32_gateway
gcc -std=c99 -Wall -Wextra -Werror -O2 -Iinclude src/protocol_v3.c src/modbus_rtu.c src/gateway_fsm.c tests/test_gateway_host.c -o build/test_gateway_host.exe
.\build\test_gateway_host.exe
gcc -std=c99 -Wall -Wextra -Werror -O2 -Iinclude src/protocol_v3.c src/modbus_rtu.c src/gateway_fsm.c tests/gateway_stdio_sim.c -o build/gateway_stdio_sim.exe
Set-Location ..\..

# 3. 网页前端 JS 语法静态检查
node --check server/web/dist/charts.js
node --check server/web/dist/app.js
```

---

## 三、四大重点交叉验证清单（供 Cursor 逐项打分）

请按严重级别分类上报发现的任何差异：
- **P0（阻断）**：高压安全逻辑缺陷、错误判定有效结果、CRC/越界/状态机绕过、密码/令牌明文泄露、数据损坏或 SQL/XSS 注入。
- **P1（高危）**：核心功能失效、并发竞态、离线补传重复入库、跨语言协议字段不一致、API 权限越权。
- **P2（中危）**：布局跳动/裁切、深浅主题对比度问题、Canvas 渲染瑕疵、性能卡顿、边界异常提示不清晰。
- **P3（低危）**：注释/文档表述偏差、冗余代码、代码风格优化。

---

### 模块 A：桌面端软件功能交叉验证（`voltage_current_tester/`）

| 序号 | 检查项 | 关键源码位置 | 预期契约与重点挑刺方向 |
| --- | --- | --- | --- |
| A1 | **最小窗口与按钮防裁切** | `app_v3.py`, `ui_theme.py` | 主窗口最小 `1280×800`，顶部右侧 `● 系统管理员`(宽 `120px`)、`🌙 深色`(`82px`)、`分享数据(N)`(`108px`)、NTP 时钟(`226px`) 在默认及 `125%/150%` DPI 下不得被裁切；切换模拟器/真实串口时警示栏占位固定，不得挤压主界面。 |
| A2 | **模式切换与非标准阈值** | `app_v3.py`, `settings.py` | 默认模式为「真实串口」；切模拟器时无关串口控件禁用、主按钮变为「开始模拟测试」；非标准调试阈值（如 500µA/2000µA）无需弹窗拦截即可直启，但**必须**在结果、导出 Excel/HTML 中明确标记为非标准调试，不得伪装成标准 U1mA。 |
| A3 | **纯 `Decimal` 插值精度与失效门禁** | `calculations.py`, `protocol.py` | 必须全程使用 `Decimal`（局部 `Context(prec=28, rounding=ROUND_HALF_EVEN)`）。有效点必须 `V_STATUS=OK && I_STATUS=OK && V>=0 && I>=0`，且相邻点 `OUT2>OUT1 && V2>V1 && I2>I1`。`V<0` 或 `I<0` 整帧拒绝。`BELOW_RANGE` 必须带 `I_BOUND_UA>=0`，且只有 `I_BOUND_UA < LIMIT` 才可继续，该点隔断插值。I75：相邻有效点电压下降则整段无效，不得用后续回升点补算；等压点跳过，不得外推。未跨越阈值或缺少 `TARGET_REACHED` 双硬件关断确认时，`u1ma_v` / `v75_v` / `i75_ua` 必须为 `None`。`U0.1mA` 与 `α` 在 `U1mA <= U0.1mA` 或无 100µA 跨越时返回 `None`。详见 [协议边界收紧_2026-11-25.md](./协议边界收紧_2026-11-25.md)。 |
| A4 | **交互式 V-I 曲线与多曲线对比** | `qt_widgets.py`, `chart_view.py`, `app_v3.py` | `pyqtgraph` 复用固定图元（禁止每帧全量清场景）；检查鼠标悬停吸附最近点、滚轮缩放、左键选点/右键平移/右键双击复原、回放滑条及 2–5 条叠加对比在空数据/单点/50,000 点下的性能与内存释放。 |
| A5 | **14 节点 NTP 自动授时** | `time_sync.py` | 检查阿里云 8 节点 + 腾讯 6 节点 SNTP 轮询超时、断网降级到本地时钟、`monotonic` 单调防跳变逻辑、线程安全及记录时间戳来源标注（NTP vs 本地）。 |
| A6 | **SQLite3 WAL 与分享去重** | `collaboration.py` | 每次测完按 `SESSION` 自动去重入库并默认推送后台；验证重复点击/断网重连补传是否产生重复行；验证「我的测试 / 收到分享 / 我发出的 / 团队共享库」筛选、`同事 (收X / 发Y)` 双向计数以及 `公开到团队共享库` 幂等性。 |
| A7 | **双栏反馈与自动截图** | `app_v3.py`, `cloud_client.py` | 检查「新建反馈」自动抓取窗口截图的 Base64 体积限制（避免超过 Nginx `20M` 或接口限制）、取消勾选不附带截图、「我的历史反馈」中 `OPEN / IN_REVIEW / RESOLVED / CLOSED` 四态映射与管理员回复展示。 |
| A8 | **30s 免登 SSO 与原路径自更新** | `app_v3.py`, `cloud_client.py`, `installer/installer.iss` | 点击「我的数据」签发 30s 一次性 Redis 票据并打开浏览器直达个人数据页；检查「检查更新」：下载进度回调、**`expected_sha256` 为空或缺失必须硬失败**、校验失败阻断安装、提示关闭当前程序后静默/保留原安装路径（`UsePreviousAppDir=yes`、`CloseApplications=yes`、`RestartApplications=yes`）覆盖安装并重启。 |
| A9 | **Excel 懒加载导出与 HTML 报告** | `exporting.py` | 验证启动时不 import `openpyxl`；导出在后台线程执行且期间禁止关闭/丢弃；核查 3 个工作表（测试概要、12 列采样数据、带时区时间戳通信事件）与 HTML 矢量曲线、异常着色规则一致性。 |
| A10 | **声音队列与诊断信息安全** | `sound_service.py`, `diagnostics.py`, `sensitivity.py` | 紧急关断与故障音可打断普通提示音；诊断页按 250ms 限频刷新；通信调试/操作日志/导出 Excel·HTML/诊断 ZIP 须经 `redact_sensitive_*` 脱敏；诊断包只写 `config/app.sanitized.json`（掩码 `auth_token`/`api_key`），**严禁**泄露 `ARM_TOKEN` 原文或用户密码/Bearer Token。 |

---

### 模块 B：网页总后台与前端样式交叉验证（`server/`）

| 序号 | 检查项 | 关键源码位置 | 预期契约与重点挑刺方向 |
| --- | --- | --- | --- |
| B1 | **图表顶栏零跳动布局（核心样式项）** | `server/web/dist/index.html`, `styles.css`, `app.js` | 首页趋势图及质量分析图 1–4 均采用固定双层顶栏（`.chart-head-top` 放单行省略标题 + 右侧操作按钮；`.chart-toolbar` 左侧严格锚定 `.seg-tabs`，右侧放 `.legend-row`）。**审查要求**：在 `1280px` / `1440px` / `1920px` 视口下切换任意周期（14/30/90 天）或图表样式，核查所有 `.seg-btn` 与 `.chart-actions button` 的 `getBoundingClientRect()` 是否 `Δx = 0, Δy = 0`；核查窄屏换行时是否重叠。 |
| B2 | **Canvas 图表引擎渲染正确性** | `server/web/dist/charts.js` | 重点核查：① `drawSmoothLine(ctx, pts, moveFirst)` 面积填充时 `moveFirst=false`，不得出现斜线截断阴影；② 3 种趋势样式（柱线组合/面积趋势/有效率占比）左右边距统一（`pad.l=44, pad.r=44`）；③ 90 天视图 X 轴日期防重叠、异常日红点标注；④ 质量分析 4 图（合格框散点/α 关联/密度热力图、SPC ±3σ 控制带、直方图/批次 Cpk、人员/机台/帕累托）在 0 条、1 条、500 条数据下不报错、不除零、`devicePixelRatio` 清晰；⑤ 暗黑/浅色主题切换时全图实时重绘且文字对比度达标。 |
| B3 | **下载中心页面与 Nginx 路由** | `server/web/dist/downloads-page.html`, `server/web/nginx.conf` | 检查 `/downloads` 301 跳转 `/downloads/`；`/downloads/` 展示新版下载中心（调用公开接口 `/api/v1/health`、`/api/v1/releases/latest` 及 3 个包 `HEAD` 探测，自动同步 `localStorage.hv_theme` 深浅主题，提供一键复制 SHA-256 与 PowerShell 校验命令）；`/downloads/<file>` 关闭 `autoindex` 仅直出静态文件；确认不破坏桌面端「检查更新」直链。 |
| B4 | **后端鉴权、XSS、SQLi 与防暴破** | `server/api/app/main.py`, `security.py`, `redis_client.py` | 核查：① 所有写接口与敏感读接口均挂载 `require_auth` / `require_admin`；**`POST /records` 更新分支与备注修改必须 owner/ADMIN**；**规格 POST/PATCH、反馈处理、机台创建须 admin（机台更新可责任人）**；分享已读限接收方/发送方/ADMIN/`ALL_COLLEAGUES`；② 登录防暴破限流（10 次/300s 返回 429）与 PBKDF2-SHA256 哈希；③ SSO 票据一次性消费（GETDEL）且 30s；④ 前端动态模板须 `esc()`；⑤ ORM 参数化无 SQL 拼接。 |
| B5 | **MySQL 10 表结构、索引与 Decimal 一致性** | `server/mysql/init/01_schema_and_seed.sql`, `models.py`, `services/alpha_calc.py` | 核查复合索引 `idx_records_batch_date`、`idx_records_mode_state_time`、`idx_devices_status_calib`、`idx_specs_active_prefix` 是否命中实际高频查询（`dashboard`、`analytics/charts`、`records`）；核查 `product_specs.alpha_min` 与 `ON UPDATE CURRENT_TIMESTAMP`；核查服务端 `alpha_calc.py` 与桌面端 `calculations.py` 的纯 `Decimal` 算法是否完全等价（同一组采样点输出误差应为 `0`）。 |
| B6 | **Nginx 安全头与容器隔离** | `server/web/nginx.conf`, `server/docker-compose.yml` | 核查 `X-Content-Type-Options`、`X-Frame-Options`、`Cache-Control` 避免旧 HTML 缓存卡死；核查 `hv-mysql`/`hv-redis`/`hv-api`/`hv-web` 健康检查与卷权限（`downloads` 挂载 `:ro`）。 |

---

### 模块 C：双链路通信协议交叉验证（协议 0.3 + Modbus RTU V1.02）

| 序号 | 检查项 | 关键源码与文档位置 | 预期契约与重点挑刺方向 |
| --- | --- | --- | --- |
| C1 | **上行协议 0.3 帧层与 CRC 一致性** | `voltage_current_tester/protocol.py`, `firmware/stm32_gateway/src/protocol_v3.c`, `docs/串口协议.md` | 交叉比对 Python 与 C99 两端：① CRC 算法均为 **CRC-16/CCITT-FALSE**（`poly=0x1021, init=0xFFFF, refin=false, refout=false, xorout=0x0000`，大写 4 位十六进制）；② 最大帧长 `<= 1024B`、仅允许纯 ASCII、支持 `\n` 与 `\r\n`；③ 拒绝重复 Key、拒绝缺少 `=`、拒绝前导零/科学计数法/`NaN`/`Inf`；④ 固定测试向量两端结果逐字节一致。 |
| C2 | **HELLO 门禁与 STATUS/ARM_TOKEN 机制** | `coordinator.py`, `gateway_fsm.c` | 验证：① 连接后未完成 `HELLO`（含 `PROTOCOL=0.3`、设备型号/固件/校准/Profile SHA-256 校验）禁止进入就绪；② `STATUS` 仅在安全态下发放一次性 `ARM_TOKEN`，且 `QUERY_ID` 严格绑定防止旧回包授信；③ `START` 消费并立即作废 `ARM_TOKEN`，只初始化会话绝不自动升压，且必须回显全部冻结参数，**禁止 MCU 静默截断/改写参数**（越界必须直接拒绝 `ERR`）。 |
| C3 | **单在途 `SET`、幂等重传与双硬件关断确认** | `coordinator.py`, `gateway_fsm.c`, `test_cases/test_stm32_gateway_c.py` | 验证：① 任意时刻最多 1 个在途 `SET`，严格校验 `SESSION` / `SEQ` / `OUT` / `SAMPLE_ID`；② `OUT` 严格单调不减，同 `SEQ+OUT` 重复帧命中幂等缓存不重复升压；③ `step<=0` 或 `step>STEP_MAX` 时 PC 不得发 `SET`，进入停止流程（`STEP_RANGE`）；④ 本地检测到 `I >= LIMIT` 时必须**先硬关断再回传** `DATA,...,STOP=TARGET_REACHED,OUTPUT_COMMAND_DISABLED=1,HV_DISABLE_FEEDBACK=1`；⑤ 任一关断反馈为 `0` 或电流低于 `LIMIT` 伪造 `TARGET_REACHED` 时，上位机必须拒绝判为有效结果并触发安全停机；⑥ `BELOW_RANGE` 且估计上限 `<=0` 或 `>= LIMIT` 时固件发 `SENSOR_FAULT` 并 `FAULT_LOCKED`。 |
| C4 | **下行 Modbus RTU V1.02 实现正确性** | `firmware/stm32_gateway/include/modbus_rtu.h`, `src/modbus_rtu.c`, `docs/hardware/双链路通信协议联合评审与软硬件实现清单.md` | 核查：① CRC 算法为 **CRC-16/MODBUS**（`poly=0xA001` LSB-first，帧尾低字节在前 `CRC_LO, CRC_HI`），**绝不与上行 CCITT-FALSE 混淆**；② `t1.5` / `t3.5` 按 Modbus Serial Line V1.02 规范计算（`>19200 bps` 固定 `750 µs` / `1750 µs`，`<=19200 bps` 按 `11 bit/char` 计算）；③ `FC03 / FC04 / FC06 / FC16` 请求构造、从站地址/功能码/字节数/CRC/异常响应（`func | 0x80`）解析边界（缓冲溢出、截断帧、广播地址）。 |
| C5 | **超时、看门狗与故障语义** | `coordinator.py`, `gateway_fsm.c` | 核查：① `START` 超时时 PC 必须队列发送幂等 `STOP`/`DISABLE_OUTPUT` 而不盲目重发 `START`；② `STOP` 重试受 `STOP_MAX_ATTEMPTS` 上界约束；③ C99 固件 `COMMAND_WATCHDOG_MS` 超时本地硬关断并上发 `EVENT,CODE=COMM_TIMEOUT,STATE=DISCHARGING`（与 [串口协议.md](./串口协议.md) 示例一致；**不是** `FAULT_LOCKED`）；④ 门禁/急停/硬件过流上报 `EVENT,CODE=SAFETY_TRIP` 进入 `FAULT_LOCKED`，需人工复位且确认残压安全后方可解锁；⑤ `FAULT_LOCKED` 时**不得**继续喂外部硬件看门狗。 |

---

### 模块 D：硬件方案与 STM32 C99 固件交叉验证（`firmware/` & `docs/hardware/`）

| 序号 | 检查项 | 关键源码与文档位置 | 预期契约与重点挑刺方向 |
| --- | --- | --- | --- |
| D1 | **混合测控架构合理性与高压安全边界** | `docs/hardware/双链路通信协议联合评审与软硬件实现清单.md`, `docs/hardware/商用设备安全高可用硬件搭建方案.md` | 审视「16-bit 隔离 DAC `0–10V` 主升压 + 独立低侧 24-bit Σ-Δ ADC 微安采样 + 纯硬件比较器 `<20 µs` 过流锁存 + 安全继电器/常闭真空泄放 + Modbus RTU 辅助诊断与冗余软关断」架构：是否存在单点失效（SPOF）？高压分压器电流是否与 DUT 微安采样完全分流隔离？RS-485 磁耦隔离、TVS/GDT 防护、半双工 `TC` 中断切 DE/RE 时序是否存在总线冲突风险？ |
| D2 | **C99 固件内存安全与嵌入式可移植性** | `firmware/stm32_gateway/src/*.c`, `include/*.h` | 核查：① 100% 零 `malloc`/`free`、零未界定递归、零大栈帧数组；② 所有字符串拷贝/拼接（`snprintf`/`memcpy`）均做长度边界与返回值检查，无缓冲区溢出与符号整数溢出；③ 定点小数解析（`parse_decimal_scaled`）在负数、超长小数位、极大整数（如 `INT64_MAX` 边界）下是否安全拒绝；④ `gateway_fsm.c` 8 个状态字符串与 Python `protocol.py` 的 `MCU_STATES` 是否逐字符一致。 |
| D3 | **STM32 HAL 移植模板与中断安全** | `firmware/stm32_gateway/src/stm32_port_example.c` | 审视 UART DMA 接收环形缓冲、RS-485 发送完成中断（`HAL_UART_TxCpltCallback` 必须等 `TC` 而非 `TXE` 再拉低 `DE`）、TIM6 `t3.5` 定界中断、外部 MAX706 硬件看门狗喂狗策略（仅主循环正常且无安全故障时喂狗），核查是否存在 ISR 与主循环共享变量的 `volatile`/临界区竞态隐患。 |
| D4 | **采购门禁与高压联调防呆清单** | `docs/hardware/高压电源厂家技术规格与协议索取清单.md`, `docs/控制板最低实现清单.md` | 核查厂家技术问询项是否覆盖全部不可妥协指标（0–10V 模拟编程线性度与阶跃响应、硬件 EN/Interlock 关断时延、输出端储能电容与泄放电阻、Modbus 寄存器字节序/缩放系数/最大波特率/轮询周期限制）；核查低压假负载四步联调步骤是否先低后高、逐项验证拔 USB/断联锁/模拟过流独立关断。 |

---

## 四、直接交付给 Cursor 的交叉验证指令模板

在 Cursor 中打开本项目后，建议**按顺序分 4 次（或 1 次总审）**复制以下指令执行交叉检查，避免单次上下文过载：

### 1. 全局快速交叉体检（适合首轮扫描）
```text
请先完整阅读 docs/CURSOR_CROSS_VALIDATION_GUIDE.md，然后以资深嵌入式架构师 + 安全工程师 + 前端专家视角，对照源码执行一轮全栈交叉验证：
1. 对比 voltage_current_tester/protocol.py、coordinator.py 与 firmware/stm32_gateway/src/{protocol_v3.c,modbus_rtu.c,gateway_fsm.c} 的状态枚举、CRC 算法、字段约束、错误处理和边界条件；
2. 审查 server/api/app/main.py、models.py、services/alpha_calc.py 与 voltage_current_tester/calculations.py 的算法一致性、权限隔离、XSS/SQLi 防护与 SSO 安全性；
3. 审查 server/web/dist/{index.html,styles.css,charts.js,app.js,downloads-page.html} 与 nginx.conf 的布局防跳动、Canvas 渲染边界与主题适配；
4. 审查 docs/hardware/ 下双链路评审与高压硬件方案是否存在安全单点失效或遗漏项。
要求：所有结论必须给出具体文件名和行号证据，按 P0/P1/P2/P3 分级输出缺陷清单与最小修复方案，不得凭空猜测未阅读的代码。
```

### 2. 专项 A — 桌面端软件功能与计算精审
```text
按 docs/CURSOR_CROSS_VALIDATION_GUIDE.md 模块 A（A1–A10），逐文件精审 voltage_current_tester/ 下的 app_v3.py、calculations.py、coordinator.py、collaboration.py、cloud_client.py、time_sync.py、exporting.py。
重点排查：纯 Decimal 插值边界、线程安全与 Qt 信号槽跨线程风险、离线队列补传幂等、SHA-256 自更新异常回滚、敏感 Token/ARM_TOKEN 日志脱敏。给出带行号的审计报告。
```

### 3. 专项 B — 网页总后台、样式与 Canvas 图表精审
```text
按 docs/CURSOR_CROSS_VALIDATION_GUIDE.md 模块 B（B1–B6），精审 server/web/ 与 server/api/。
重点排查：各分辨率下 5 张图表的双层顶栏是否仍有跳动/溢出、charts.js 在空数据/单点/极端值/深浅主题下的渲染瑕疵、downloads-page.html 降级逻辑、FastAPI 鉴权与 XSS 逃逸遗漏、MySQL 索引覆盖情况。给出带行号的审计报告。
```

### 4. 专项 C+D — 双链路协议、STM32 C99 固件与硬件安全精审
```text
按 docs/CURSOR_CROSS_VALIDATION_GUIDE.md 模块 C 与 D（C1–C5、D1–D4），逐行审查 firmware/stm32_gateway/、test_cases/test_stm32_gateway_c.py 以及 docs/hardware/ 下的全部硬件规范文档。
重点排查：C99 缓冲区/整数溢出/定点小数解析边界、Modbus RTU t1.5/t3.5 与异常码处理、HAL 中断竞态、高压比较器与联锁泄放的单点失效风险，并列出上电低压假负载前必须补齐的阻断项。
```

---

## 五、已知未完成边界（避免误报为 Bug）

以下项目属于**明确的阶段性待办**（已在 `README.md` 与 `docs/后续开发规划.md` 中声明），Cursor 审查时请聚焦“设计是否留足安全余量”，无需将其误判为漏做 Bug：
1. **真实高压硬件与板级 HAL 驱动**：`firmware/stm32_gateway/src/stm32_port_example.c` 中的 DAC/ADC 读写与安全继电器 GPIO 回读目前为抽象占位，待具体高压电源型号与 MCU/ADC/DAC 选型锁定后实装；
2. **高压电源下行 Modbus 寄存器表**：待厂商回复 [高压电源厂家技术规格与协议索取清单.md](./hardware/高压电源厂家技术规格与协议索取清单.md) 后固化映射层；
3. **代码数字签名与 HTTPS 证书**：当前安装包未购买商业 EV 代码签名证书，总后台默认以局域网 HTTP（`:18080`）自部署，跨网段使用需前置 HTTPS 反向代理；
4. **0.75U1mA 二次稳压实测**：当前按既定算法边界采用单次连续升压曲线插值，未设计降压二次稳压流程。
