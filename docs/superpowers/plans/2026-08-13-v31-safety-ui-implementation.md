# V3.1 Safety, Stability, UI, and Performance Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 修复审计确认的高压安全、帧关联、数据一致性和稳定性缺陷，并按用户截图优化 Tkinter UI 与大数据绘图性能。

**Architecture:** 保持 `TestCoordinator` 作为唯一协议状态机，`protocol.py` 只负责组帧与字段语义，`app_v3.py` 负责 UI 映射和后端调度。新增一个无 Tk 依赖的曲线视图缓存模块，避免在 UI 文件中继续堆积性能算法；不改 U1mA、TARGET_REACHED、SESSION、SEQ、OUT、CRC 的业务含义。

**Tech Stack:** Python 3.14、Tkinter/ttk、pyserial、`decimal.Decimal`、`unittest`、PyInstaller、Inno Setup。

## Global Constraints

- 安全优先级：安全 > 数据正确性 > 状态机 > 稳定性 > UI > 性能 > 美观。
- 未经再次确认不得修改 U1mA、0.75U1mA、I75、TARGET_REACHED、SESSION、SEQ、OUT、CRC 的既有语义。
- MCU 必须先本地禁止输出、DAC 清零并确认 `HV_DISABLE_FEEDBACK`，PC 才能接受 TARGET_REACHED。
- 状态未知必须显示为危险/未知，不能授予 ARM_TOKEN，不能开始下一轮。
- 所有生产代码行为修改必须先有失败测试，并实际观察预期失败。
- 保留当前大文件结构，除独立曲线缓存外不做核心状态机重构。
- 只精确修改和暂存本计划中的文件，不覆盖工作区其他 Cursor 改动。

---

## File Structure

- `voltage_current_tester/coordinator.py`：协议状态机、关联 ID、超时与安全关断闭环。
- `voltage_current_tester/protocol.py`：ACK/STATUS/HELLO 字段的严格解析契约。
- `voltage_current_tester/profiles.py`：模拟器准入 Profile 和参数上限；真实设备无批准 Profile 时拒绝启动。
- `voltage_current_tester/backends.py`：串口写超时和模拟器故障真实性。
- `voltage_current_tester/settings.py`：设置校验、损坏隔离和原子保存。
- `voltage_current_tester/sound_service.py`：声音优先级、抢占、去重和线程结束。
- `voltage_current_tester/chart_view.py`：新建，无 Tk 依赖的曲线抽样与版本缓存。
- `voltage_current_tester/ui_theme.py`：用户确认的白色工业仪表主题令牌。
- `voltage_current_tester/app_v3.py`：安全操作门禁、DPI 布局、UI 状态映射和缓存接入。
- `test_cases/test_coordinator.py`：状态机 P0/P1 回归。
- `test_cases/test_protocol.py`：协议字段和关联契约回归。
- `test_cases/test_simulator.py`：模拟器故障注入回归。
- `test_cases/test_v31_foundation.py`：配置损坏和原子保存回归。
- `test_cases/test_sound_service.py`：新建，声音调度回归。
- `test_cases/test_chart_view.py`：新建，抽样正确性与性能回归。
- `test_cases/test_app_v3.py`：按钮、设置、DPI、生命周期和 UI 结构回归。

### Task 1: Coordinator DATA and fail-safe behavior

**Files:**
- Modify: `test_cases/test_coordinator.py`
- Modify: `voltage_current_tester/coordinator.py`

**Interfaces:**
- Consumes: `TestCoordinator.on_line(line: str)`, `take_actions() -> list[str]`。
- Produces: `_begin_safety_shutdown(reason: str)` 统一停止入口；既有公共接口保持不变。

- [ ] **Step 1: Write failing DATA safety tests**

添加独立测试，手工构造 CRC 合法帧并断言：

```python
def test_target_reached_below_limit_never_sends_higher_set(self):
    # 完成握手和 START，发送第一个 SET；注入 I=999 且 STOP=TARGET_REACHED 的 DATA。
    # 断言状态不是 READY_TO_SEND，take_actions() 中没有 SET。

def test_voltage_fault_stops_instead_of_sending_next_set(self):
    # 注入 V_STATUS=FAULT、I_STATUS=OK、I<LIMIT。
    # 断言进入停止流程且没有更高 SET。

def test_semantically_invalid_event_is_fail_safe_during_measurement(self):
    # 注入 CRC 正确但 EVENT 字段组合非法的帧。
    # 断言不再 WAITING_DATA，产生 STOP 或 DISABLE_OUTPUT。
```

- [ ] **Step 2: Run tests and verify RED**

Run: `python -m unittest test_cases.test_coordinator.CoordinatorTest.test_target_reached_below_limit_never_sends_higher_set test_cases.test_coordinator.CoordinatorTest.test_voltage_fault_stops_instead_of_sending_next_set test_cases.test_coordinator.CoordinatorTest.test_semantically_invalid_event_is_fail_safe_during_measurement -v`

Expected: 当前代码分别因继续 SET、接受 V_STATUS=FAULT、静默忽略非法 EVENT 而失败。

- [ ] **Step 3: Implement minimal DATA/fail-safe changes**

在 `_on_DATA` 中先处理 `sample.stop` 的一致性，再判断继续升压；要求 V/I 状态均可用于业务判断。活动状态的 EVENT/ERR 语义错误调用统一安全停止入口，非活动状态记录故障但不伪造安全。

- [ ] **Step 4: Run focused tests and coordinator suite**

Run: `python -m unittest test_cases.test_coordinator -v`

Expected: 所有 coordinator 测试通过，没有新增异常输出。

### Task 2: HELLO, START, STATUS, STOP, and DISABLE correlation

**Files:**
- Modify: `test_cases/test_coordinator.py`
- Modify: `test_cases/test_protocol.py`
- Modify: `voltage_current_tester/coordinator.py`
- Modify: `voltage_current_tester/profiles.py`

**Interfaces:**
- Produces: `CoordinatorConfig` 增加批准设备/Profile 字段和 `status_timeout_ms/status_max_attempts`；`TestCoordinator` 保留现有构造方式并为模拟器提供安全默认值。
- Produces: 当前 STOP/DISABLE `action_id` 和 STATUS `query_id/status_id` 成为在途关联状态。

- [ ] **Step 1: Write failing handshake and correlation tests**

覆盖：不批准 HELLO、START 回显 LIMIT/OUT/STEP 不一致、STATUS 错 QUERY_ID、旧 STATUS_ID、STATUS 超时重试耗尽、STOP 两个关闭字段任一为 0、DISABLE 错 ACTION_ID、重复停止不耗尽重试。

关键断言示例：

```python
def test_wrong_status_query_id_cannot_grant_arm_token(self):
    coordinator.send_status_query()
    expected_query_id = coordinator._status_query_id
    coordinator.on_line(make_safe_status(query_id="FFFFFFFFFFFFFFFF"))
    self.assertEqual(expected_query_id, coordinator._status_query_id)
    self.assertIsNone(coordinator.arm_token)
```

- [ ] **Step 2: Run new tests and verify RED**

Run: `python -m unittest test_cases.test_coordinator -v`

Expected: 新关联和反馈测试失败，旧测试保持现状。

- [ ] **Step 3: Implement strict correlation and timeout logic**

- HELLO 对照批准 Profile；门禁失败进入故障且不发送 START。
- START OK 匹配冻结参数。
- STATUS 匹配 QUERY_ID、BOOT_ID、SESSION；`STATUS_ID` 单调递增；timeout 有界重试，耗尽后保持 UNKNOWN 并进入安全故障。
- STOP ACK 同时要求两个关闭字段为 1；DISABLE ACK 匹配 ACTION_ID。
- 重复用户停止复用当前在途动作，不增加 attempts；只有 timeout 重试才递增。
- START/SET 发出时立即将 safety 改为 OUTPUT_ENABLED/UNKNOWN，不沿用 RESIDUAL_SAFE。

- [ ] **Step 4: Run protocol/coordinator suites**

Run: `python -m unittest test_cases.test_protocol test_cases.test_coordinator -v`

Expected: 全部通过。

### Task 3: Simulator and serial backend fidelity

**Files:**
- Modify: `test_cases/test_simulator.py`
- Modify: `voltage_current_tester/backends.py`

**Interfaces:**
- Produces: `SerialBackend(port: str, baudrate: int, *, timeout: float = 0.2, write_timeout: float = 1.0)`，原两参数调用兼容。
- Produces: `SimulatorV3Backend.set_fault()` 的 `hv_feedback_fail/status_silence/residual_unsafe_persistent/duplicate_sample_id` 故障可观察。

- [ ] **Step 1: Write failing simulator tests**

```python
def test_hv_feedback_failure_is_not_overwritten_by_target_frame(self):
    # 跑到目标，断言反馈字段不是两个 1，协调器不得 VALID_COMPLETE。

def test_status_silence_drops_all_status_responses_until_fault_cleared(self):
    # 连续发送两个 STATUS，均无返回。

def test_duplicate_sample_id_reuses_id_without_advancing_device_sample(self):
    # 两次不同 SET 返回同 SAMPLE_ID，用于 PC 拒绝重复样本。
```

- [ ] **Step 2: Verify RED**

Run: `python -m unittest test_cases.test_simulator -v`

- [ ] **Step 3: Implement fault precedence and serial timeouts**

生成 TARGET DATA 时先读取故障状态，禁止正常字段覆盖故障注入；持久故障必须持续到显式清除。pyserial 构造参数显式设定 bytesize、parity、stopbits、timeout、write_timeout。

- [ ] **Step 4: Verify backend suite**

Run: `python -m unittest test_cases.test_simulator -v`

### Task 4: Settings, UI actions, and lifecycle stability

**Files:**
- Modify: `test_cases/test_v31_foundation.py`
- Modify: `test_cases/test_app_v3.py`
- Modify: `voltage_current_tester/settings.py`
- Modify: `voltage_current_tester/app_v3.py`

**Interfaces:**
- Produces: `UiSettings` 增加 `window_geometry: str`、`log_height: int`；`save_settings()` 原子替换。
- Produces: App 内部 `_schedule_after(name, delay, callback)` / `_cancel_all_after()` 生命周期辅助。

- [ ] **Step 1: Write failing settings and interaction tests**

覆盖：损坏 JSON 被改名为 `.corrupt-*`、无效 UI 数值回退、保存使用 replace；设置取消不修改 `mode_var`；活动期间丢弃无效；停止/紧急关断重复点击幂等；销毁后所有登记 after 取消；真实 backend 的安全关闭不依赖 mode 文本。

- [ ] **Step 2: Verify RED**

Run: `python -m unittest test_cases.test_v31_foundation test_cases.test_app_v3 -v`

Expected: 新测试在当前共享变量、常开丢弃按钮和残留 after 行为处失败。

- [ ] **Step 3: Implement atomic settings and UI state gates**

设置对话框使用本地 `StringVar`，确认时再写回；按钮状态由 coordinator/backend 状态计算；活动期间禁用丢弃和导出；关闭安全路径用 `isinstance(SerialBackend)` 或 backend 能力判断。统一保存/cancel after ID，并将关闭轮询改为 `after` 驱动而不是 UI `sleep`。

- [ ] **Step 4: Verify focused UI suite**

Run: `python -m unittest test_cases.test_v31_foundation test_cases.test_app_v3 -v`

Expected: 全部通过且无 Tcl `invalid command name` 输出。

### Task 5: Sound priority and shutdown

**Files:**
- Create: `test_cases/test_sound_service.py`
- Modify: `voltage_current_tester/sound_service.py`

**Interfaces:**
- Produces: 既有 `play/start_fault_alarm/stop_fault_alarm/shutdown` 公共接口不变；内部队列按 priority 排序并支持 cooperative interruption。

- [ ] **Step 1: Write failing sound tests**

使用临时 WAV 路径和可控播放函数，验证普通顺序、相同提示去重、fault 抢占 start、emergency/hv_off 高优先级、shutdown 后工作线程退出、缺失文件不抛异常。

- [ ] **Step 2: Verify RED**

Run: `python -m unittest test_cases.test_sound_service -v`

- [ ] **Step 3: Implement priority queue and cooperative playback**

队列项包含 `(priority, sequence, event_name)`；fault/emergency 设置中断事件并清除低优先级待播项；报警线程使用独立停止事件，停止时 join 有界等待；构造阶段资源生成失败降级为静音并记录状态。

- [ ] **Step 4: Verify sound tests**

Run: `python -m unittest test_cases.test_sound_service -v`

### Task 6: Chart cache and performance

**Files:**
- Create: `voltage_current_tester/chart_view.py`
- Create: `test_cases/test_chart_view.py`
- Modify: `voltage_current_tester/app_v3.py`

**Interfaces:**
- Produces: `select_chart_points(samples, max_points, *, key_x, key_y, critical_indices) -> list[int]`。
- Produces: `ChartViewCache.get(samples, data_version, width, axis_mode, critical_indices) -> ChartViewData`，相同 key 返回缓存。

- [ ] **Step 1: Write failing selection/cache tests**

断言保留首尾点、局部极值、阈值/U1mA/I75 关键索引；输出不超过预算；相同数据版本不重新扫描；追加一个样本只进行一次新计算；50,000 点选择结果在目标时间内生成。

- [ ] **Step 2: Verify RED because module does not exist**

Run: `python -m unittest test_cases.test_chart_view -v`

Expected: import error。

- [ ] **Step 3: Implement pure cache and integrate into canvas draw**

算法按像素桶保留每桶 min/max，并强制合并关键点；App 每次样本变更增加 `_sample_version`，只有版本、尺寸或轴变化才获取新视图。Canvas 仍由 Tk 主线程绘制。

- [ ] **Step 4: Verify chart and app suites**

Run: `python -m unittest test_cases.test_chart_view test_cases.test_app_v3 -v`

### Task 7: Confirmed white industrial UI and DPI layout

**Files:**
- Modify: `voltage_current_tester/ui_theme.py`
- Modify: `voltage_current_tester/app_v3.py`
- Modify: `test_cases/test_app_v3.py`

**Interfaces:**
- Keeps: all existing user-visible controls and callbacks。
- Produces: `SafetyActionBar` 不是新类；以现有 ttk Frame 固定承载开始、停止、紧急关断，避免结构性重构。

- [ ] **Step 1: Write layout behavior tests**

创建 1360×860 窗口并 update，断言三安全按钮已映射、位于可视客户区；最大化/恢复后右栏宽度不低于结果最小宽度；日志 sash 收起/恢复仍可操作；顶部设置/关于和 HV 状态始终存在。

- [ ] **Step 2: Verify RED for current clipped layout**

Run: `python -m unittest test_cases.test_app_v3.AppV3Test.test_safety_actions_visible_at_default_geometry -v`

- [ ] **Step 3: Apply theme and layout changes**

按设计规格使用白色面板、浅灰工作区、蓝色电压、绿色电流/已确认安全、橙色警告、红色危险。参数主体可滚动，安全操作条固定；中心曲线优先扩展；右栏设置可读最小宽度；日志按钮保持截图中的窄侧栏形态。不给安全未知状态绿色。

- [ ] **Step 4: Run UI tests and inspect real screenshots**

Run: `python -m unittest test_cases.test_app_v3 -v`

Manual: 分别启动源码入口检查恢复、最大化和当前高 DPI 环境；保存截图并核对用户基准。

### Task 8: Full verification and release readiness

**Files:**
- Modify only if verification exposes a tested regression.

- [ ] **Step 1: Run calculation boundary tests**

Run: `python -m unittest test_cases.test_calculations -v`

Expected: 既有计算语义全部通过。

- [ ] **Step 2: Run complete suite**

Run: `$env:U1MA_TEST='1'; $env:U1MA_MUTE='1'; .\.venv\Scripts\python.exe -m unittest discover -s test_cases -v`

Expected: 退出码 0，无 Tcl after 错误和未处理线程异常。

- [ ] **Step 3: Re-run independent safety probes**

复核低阈值 TARGET、错 QUERY_ID、STATUS 超时、STOP 反馈失败、START 回显错误、V_STATUS 故障、START 超时、不批准 HELLO、模拟器 HV 反馈失败和重复停止。每项记录状态与待发动作。

- [ ] **Step 4: Run performance benchmark**

测量 1,000、5,000、10,000、50,000 点的缓存 miss 和常规 cache hit/增量刷新；记录 `perf_counter` 和 `tracemalloc`。若目标未达到，不声称性能完成。

- [ ] **Step 5: Inspect worktree and user-owned changes**

Run: `git status --short` and `git diff --check`

确认没有覆盖无关 Cursor 改动，列出本轮文件和仍需真实 MCU/低压/高压验证的项目。
