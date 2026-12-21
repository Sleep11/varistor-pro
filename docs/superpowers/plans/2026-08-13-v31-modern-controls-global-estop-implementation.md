# V3.1 Modern Controls and Global Emergency Stop Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 为 V3.1 增加双入口全局紧急停止、现代圆角按钮与复选框、可见的日志工具栏和无重叠图表标签，并以证据修复最大化黑闪和 UI 性能/生命周期问题。

**Architecture:** 保持 `AppV3` 和 `TestCoordinator` 的安全边界不变；新增无业务依赖的 `modern_widgets.py` 负责 Canvas 控件，新增 `chart_labels.py` 负责纯函数标签布局，`ui_resize.py` 负责 Configure 合并与诊断计数。`app_v3.py` 只负责装配、状态映射和调用现有 `disable_output()`。

**Tech Stack:** Python 3.14、Tkinter/ttk、Canvas、`unittest`、Windows Graphics Capture（人工验证阶段）、`time.perf_counter`、`tracemalloc`。

## Global Constraints

- 不修改 U1mA、0.75U1mA、I75、TARGET_REACHED、SESSION、SEQ、OUT、CRC 及残压安全语义。
- 顶部“全局紧急停止”和左侧“紧急关断”必须调用同一个幂等 `disable_output()`。
- 后端存在时，即使通信异常，两个紧急入口仍可操作；未连接时禁用。
- 不引入 `ttkbootstrap`、Qt、WebView 或其他 UI 框架。
- 黑闪必须先通过对照实验定位根因，再实施针对性修复；不得用未验证的透明窗口技巧掩盖。
- 所有新行为先写失败测试并观察预期失败，再写生产代码。
- 当前工作区包含用户与 Cursor 的既有未提交文件；每次只检查和暂存本任务列出的精确路径，不清理或覆盖其他改动。

---

## File Structure

- `voltage_current_tester/modern_widgets.py`：圆角按钮、圆角复选框、控件配色和键盘/鼠标状态。
- `voltage_current_tester/chart_labels.py`：标签矩形、边界夹取和碰撞避让纯函数。
- `voltage_current_tester/ui_resize.py`：最大化/Configure 事件合并计数与最新任务门控。
- `voltage_current_tester/app_v3.py`：装配全局急停、现代控件、日志工具栏、底部高度和图表标签。
- `voltage_current_tester/settings.py`：底部信息框默认高度更新为 190。
- `voltage_current_tester/ui_theme.py`：现代卡片颜色令牌；保留状态标签 ttk 样式。
- `test_cases/test_modern_widgets.py`：控件交互和状态回归。
- `test_cases/test_chart_labels.py`：图例/标注边界与碰撞回归。
- `test_cases/test_ui_resize.py`：事件合并与诊断计数回归。
- `test_cases/test_app_v3.py`：双急停、布局、工具栏、销毁生命周期和 DPI 回归。
- `tools/ui_maximize_probe.py`：20 次恢复/最大化诊断探针，只记录 UI 指标，不控制高压业务。

---

### Task 1: Stabilize Tk Lifecycle Before UI Expansion

**Files:**
- Modify: `voltage_current_tester/app_v3.py:134-255, 2491-2517`
- Modify: `voltage_current_tester/app.py:35-74, 577-579`
- Modify: `test_cases/test_app_v3.py`

**Interfaces:**
- Consumes: `AppV3.destroy()`、`AppV3._schedule_after(delay_ms, callback)`。
- Produces: `AppV3._cancel_all_after() -> None`，可重复调用且只在 Tk 主线程释放 Tk 变量和回调。

- [ ] **Step 1: Write a subprocess lifecycle regression test**

在 `test_cases/test_app_v3.py` 增加：

```python
def test_repeated_window_lifecycle_has_no_tcl_cleanup_errors(self) -> None:
    code = (
        "import gc; from voltage_current_tester.app_v3 import AppV3; "
        "[(lambda a: (a.update(), a.destroy(), gc.collect()))(AppV3()) for _ in range(12)]"
    )
    completed = subprocess.run(
        [sys.executable, "-c", code], cwd=PROJECT_ROOT,
        text=True, capture_output=True, timeout=45,
        env={**os.environ, "U1MA_MUTE": "1", "U1MA_TEST": "1"},
    )
    self.assertEqual(completed.returncode, 0, completed.stderr)
    self.assertNotIn("Variable.__del__", completed.stderr)
    self.assertNotIn("invalid command name", completed.stderr)
    self.assertNotIn("main thread is not in main loop", completed.stderr)
```

- [ ] **Step 2: Run the lifecycle test and verify RED**

Run: `python -m unittest test_cases.test_app_v3.AppV3Test.test_repeated_window_lifecycle_has_no_tcl_cleanup_errors -v`

Expected: 当前多窗口销毁顺序在重复运行中输出 `Variable.__del__`、残留 `after` 或非零退出；若单次未复现，循环执行该命令 5 次并保留首次失败 stderr，不能直接进入修复。

- [ ] **Step 3: Implement one idempotent shutdown path**

在 `AppV3` 中增加并使用：

```python
def _cancel_all_after(self) -> None:
    for after_id in tuple(self._after_ids):
        try:
            self.after_cancel(after_id)
        except tk.TclError:
            pass
    self._after_ids.clear()
    for name in ("_tick_after", "_draw_after", "_digit_after", "_sash_drag_after"):
        setattr(self, name, None)

def destroy(self) -> None:
    if self._closed:
        return
    self._closed = True
    self._cancel_all_after()
    self.disconnect_backend(safe=False)
    self.sound.shutdown()
    self.update_idletasks()
    super().destroy()
```

删除重复的 `stop_fault_alarm()` 调用；让旧版 `app.py` 同样保存并取消 `_process_after_id`/`_chart_after_id`，且 `destroy()` 幂等。

- [ ] **Step 4: Verify focused lifecycle and existing UI suites**

Run: `python -m unittest test_cases.test_app_v3.AppV3Test.test_repeated_window_lifecycle_has_no_tcl_cleanup_errors test_cases.test_app_v3 -v`

Expected: 退出码 0，stderr 无 Tcl/线程/析构告警。

- [ ] **Step 5: Commit exact lifecycle files**

```powershell
git add -- voltage_current_tester/app.py voltage_current_tester/app_v3.py test_cases/test_app_v3.py
git commit -m "fix: stabilize tkinter lifecycle cleanup"
```

---

### Task 2: Build Modern Rounded Button and Checkbox Controls

**Files:**
- Create: `voltage_current_tester/modern_widgets.py`
- Create: `test_cases/test_modern_widgets.py`
- Modify: `voltage_current_tester/ui_theme.py`

**Interfaces:**
- Produces: `RoundedButton(parent, *, text, command, variant="secondary", width=120, height=38, state="normal")`。
- Produces: `RoundedButton.configure(**options)`, `RoundedButton.cget(key)`, `RoundedButton.invoke()`。
- Produces: `RoundedCheckbutton(parent, *, text, variable, command=None, state="normal")`，支持 `configure(state=...)` 和 `invoke()`。

- [ ] **Step 1: Write failing widget behavior tests**

```python
class ModernWidgetTest(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk(); self.root.withdraw()

    def tearDown(self):
        self.root.destroy()

    def test_button_invokes_once_and_disabled_button_does_not_invoke(self):
        calls = []
        button = RoundedButton(self.root, text="开始", command=lambda: calls.append(1))
        button.invoke()
        button.configure(state="disabled")
        button.invoke()
        self.assertEqual(calls, [1])

    def test_checkbox_toggles_boolean_variable_and_honors_disabled(self):
        value = tk.BooleanVar(self.root, False)
        check = RoundedCheckbutton(self.root, text="实时", variable=value)
        check.invoke(); self.assertTrue(value.get())
        check.configure(state="disabled"); check.invoke()
        self.assertTrue(value.get())
```

- [ ] **Step 2: Run tests and verify RED**

Run: `python -m unittest test_cases.test_modern_widgets -v`

Expected: FAIL with `ModuleNotFoundError: voltage_current_tester.modern_widgets`.

- [ ] **Step 3: Implement minimal Canvas controls**

实现 `RoundedButton(tk.Canvas)`：保存 `_text/_command/_variant/_state/_hover/_pressed`；以四个圆弧和矩形绘制圆角底；绑定 `<Enter>/<Leave>/<ButtonPress-1>/<ButtonRelease-1>/<space>/<Return>`；点击时 `focus_set()`；只有释放时鼠标仍在控件范围且状态为 normal 才调用命令。

实现 `RoundedCheckbutton(tk.Canvas)`：20×20 圆角方框加文字；通过 `BooleanVar.trace_add("write", ...)` 重绘；销毁时移除 trace；禁用时不切换变量。

在 `ui_theme.py` 输出精确令牌：

```python
CONTROL_COLORS = {
    "primary": ("#159447", "#117A3B", "#FFFFFF"),
    "secondary": ("#FFFFFF", "#F2F4F7", "#20262E"),
    "stop": ("#FFF4E5", "#FFE7C2", "#D97706"),
    "danger": ("#D92D20", "#B42318", "#FFFFFF"),
    "clear": ("#FFF5F4", "#FEE4E2", "#B42318"),
}
```

- [ ] **Step 4: Verify widget tests**

Run: `python -m unittest test_cases.test_modern_widgets -v`

Expected: 按钮、键盘、禁用和复选框测试全部通过，无 Tcl 告警。

- [ ] **Step 5: Commit widget unit**

```powershell
git add -- voltage_current_tester/modern_widgets.py voltage_current_tester/ui_theme.py test_cases/test_modern_widgets.py
git commit -m "feat: add modern rounded tkinter controls"
```

---

### Task 3: Add Dual Emergency Entrypoints and Apply Button Hierarchy

**Files:**
- Modify: `voltage_current_tester/app_v3.py:325-342, 672-786, 966-1012, 1322-1338`
- Modify: `test_cases/test_app_v3.py`

**Interfaces:**
- Consumes: `RoundedButton` and existing `AppV3.disable_output()`.
- Produces: `AppV3.global_emergency_button` and existing `AppV3.disable_output_button`, both bound to the identical bound method.

- [ ] **Step 1: Write failing dual-entry safety tests**

```python
def test_global_and_left_emergency_buttons_share_callback(self) -> None:
    app = AppV3()
    try:
        self.assertIs(app.global_emergency_button.command.__self__, app)
        self.assertIs(app.disable_output_button.command.__self__, app)
        self.assertEqual(app.global_emergency_button.command.__func__, app.disable_output_button.command.__func__)
    finally:
        app.destroy()

def test_emergency_buttons_stay_enabled_on_communication_loss(self) -> None:
    app = AppV3()
    try:
        app.mode_var.set(app.MODE_SIMULATOR); app.connect_backend()
        app._comm_lost = True; app._refresh_button_states()
        self.assertEqual(app.global_emergency_button.cget("state"), "normal")
        self.assertEqual(app.disable_output_button.cget("state"), "normal")
    finally:
        app.destroy()
```

- [ ] **Step 2: Run tests and verify RED**

Run: `python -m unittest test_cases.test_app_v3.AppV3Test.test_global_and_left_emergency_buttons_share_callback test_cases.test_app_v3.AppV3Test.test_emergency_buttons_stay_enabled_on_communication_loss -v`

Expected: 首项因 `global_emergency_button` 不存在失败。

- [ ] **Step 3: Replace main-window buttons only**

顶部按 `全局紧急停止 → 设置 → 关于` 装配圆角按钮；左侧连接/断开/刷新/开始/停止/紧急关断和右侧数据操作使用 `RoundedButton`。设置对话框内按钮暂保留 ttk，避免本任务扩大 Toplevel 范围。

将 `_refresh_button_states()` 改为只设置 `state`，删除对 `start_button` 的 Tk `bg/fg` 直接写入；两个急停状态统一为：

```python
emergency_state = "normal" if self.backend is not None else "disabled"
self.global_emergency_button.configure(state=emergency_state)
self.disable_output_button.configure(state=emergency_state)
```

- [ ] **Step 4: Run safety and app tests**

Run: `python -m unittest test_cases.test_app_v3.AppV3Test.test_global_and_left_emergency_buttons_share_callback test_cases.test_app_v3.AppV3Test.test_emergency_buttons_stay_enabled_on_communication_loss test_cases.test_app_v3.AppV3Test.test_disable_output_button_sends_command test_cases.test_app_v3 -v`

Expected: 全部通过；重复急停仍由 coordinator 的现有幂等逻辑处理。

- [ ] **Step 5: Commit exact UI assembly files**

```powershell
git add -- voltage_current_tester/app_v3.py test_cases/test_app_v3.py
git commit -m "feat: add global emergency stop and modern actions"
```

---

### Task 4: Replace Checkboxes and Normalize Data Action Spacing

**Files:**
- Modify: `voltage_current_tester/app_v3.py:788-906`
- Modify: `test_cases/test_app_v3.py`

**Interfaces:**
- Consumes: `RoundedCheckbutton`, `RoundedButton`.
- Produces: `_live_check` as a modern check control; export buttons with identical requested height and grid spacing.

- [ ] **Step 1: Write failing visual-structure tests**

```python
def test_live_checkbox_is_modern_and_export_buttons_have_equal_geometry(self) -> None:
    app = AppV3()
    try:
        app.update()
        self.assertIsInstance(app._live_check, RoundedCheckbutton)
        buttons = [app.export_csv_button, app.export_report_button, app.discard_data_button]
        self.assertEqual(len({b.cget("height") for b in buttons}), 1)
        self.assertEqual(len({b.winfo_width() for b in buttons}), 1)
    finally:
        app.destroy()
```

- [ ] **Step 2: Run test and verify RED**

Run: `python -m unittest test_cases.test_app_v3.AppV3Test.test_live_checkbox_is_modern_and_export_buttons_have_equal_geometry -v`

Expected: FAIL because `_live_check` is a `ttk.Checkbutton`.

- [ ] **Step 3: Implement modern checks and equal data action grid**

将“实时”替换为 `RoundedCheckbutton`；把导出区改成单列 grid，每个按钮 `sticky="ew"`、`height=38`、行间 `pady=4`，丢弃按钮使用 `variant="clear"`，不再给最后一项额外的 8px 顶距。

- [ ] **Step 4: Verify layout tests**

Run: `python -m unittest test_cases.test_app_v3.AppV3Test.test_live_checkbox_is_modern_and_export_buttons_have_equal_geometry test_cases.test_app_v3 -v`

Expected: 全部通过。

- [ ] **Step 5: Commit checkbox/data layout**

```powershell
git add -- voltage_current_tester/app_v3.py test_cases/test_app_v3.py
git commit -m "style: modernize checks and data actions"
```

---

### Task 5: Enlarge and Realign Bottom Information Panel

**Files:**
- Modify: `voltage_current_tester/settings.py:42-47, 64-72`
- Modify: `voltage_current_tester/app_v3.py:122, 413-660`
- Modify: `test_cases/test_v31_foundation.py`
- Modify: `test_cases/test_app_v3.py`

**Interfaces:**
- Produces: `UiSettings.log_height` default `190`.
- Produces: `_desired_default_sash() -> int`，默认不遮挡紧急关断并使底部信息区约 190px。

- [ ] **Step 1: Write failing default-height and toolbar tests**

```python
def test_ui_default_log_height_is_190(self):
    self.assertEqual(UiSettings().log_height, 190)

def test_bottom_panel_starts_below_emergency_and_tools_are_visible(self):
    app = AppV3()
    try:
        app.geometry("1360x860+20+20"); app.update(); app._init_pane_sizes(); app.update()
        emergency_bottom = app.disable_output_button.winfo_rooty() + app.disable_output_button.winfo_height()
        panel_top = app._bottom_host.winfo_rooty()
        self.assertGreaterEqual(panel_top, emergency_bottom - 4)
        for button in (app._log_copy_btn, app._log_clear_btn, app._bottom_toggle_btn):
            self.assertTrue(button.winfo_ismapped())
            self.assertGreater(button.winfo_width(), 40)
    finally:
        app.destroy()
```

- [ ] **Step 2: Run tests and verify RED**

Run: `python -m unittest test_cases.test_v31_foundation.PathsSettingsTest.test_ui_default_log_height_is_190 test_cases.test_app_v3.AppV3Test.test_bottom_panel_starts_below_emergency_and_tools_are_visible -v`

Expected: 当前默认值 220/运行上限 130，且日志按钮为窄竖条，测试失败。

- [ ] **Step 3: Implement the header toolbar and sash calculation**

设置 `BOTTOM_LOG_DEFAULT_PX = 190`、`UiSettings.log_height = 190`，并在默认设置字典写入 `window_geometry/log_height`。

移除 `_make_side_tool_button()` 和 `_sync_side_tool_sizes()`；在底部标题栏右侧依次放 `复制`、`清空`、`收起`。Notebook 切换时复制/清空按钮命令根据当前 tab 指向 `_copy_log/_clear_log` 或 `_copy_comm/_clear_comm`；诊断 tab 上复制按钮复制诊断文本，清空按钮禁用。

默认 sash 计算使用：

```python
desired_from_log = total_h - min(self.app_settings.ui.log_height, total_h - 80)
desired = max(desired_from_log, self._minimum_upper_pane_height())
self._lc_paned.sashpos(0, min(desired, total_h - 120))
```

- [ ] **Step 4: Verify settings and bottom-panel tests**

Run: `python -m unittest test_cases.test_v31_foundation test_cases.test_app_v3 -v`

Expected: 工具按钮在 1360×860、恢复和最大化下可见，安全按钮不被日志遮挡。

- [ ] **Step 5: Commit bottom-panel unit**

```powershell
git add -- voltage_current_tester/settings.py voltage_current_tester/app_v3.py test_cases/test_v31_foundation.py test_cases/test_app_v3.py
git commit -m "fix: enlarge and stabilize bottom information panel"
```

---

### Task 6: Add Collision-Free Chart Legend and Labels

**Files:**
- Create: `voltage_current_tester/chart_labels.py`
- Create: `test_cases/test_chart_labels.py`
- Modify: `voltage_current_tester/app_v3.py:2098-2205`

**Interfaces:**
- Produces: `Rect(left, top, right, bottom)`.
- Produces: `place_label(anchor_x, anchor_y, width, height, bounds, occupied, preferred) -> tuple[Rect, str]`.

- [ ] **Step 1: Write failing pure layout tests**

```python
def test_right_edge_label_moves_left_and_does_not_overlap(self):
    bounds = Rect(70, 30, 900, 500)
    first, _ = place_label(895, 40, 120, 20, bounds, [], "right")
    second, _ = place_label(895, 40, 120, 20, bounds, [first], "right")
    self.assertLessEqual(first.right, bounds.right)
    self.assertFalse(first.intersects(second))

def test_legend_card_stays_inside_plot(self):
    rect, _ = place_label(80, 40, 150, 48, Rect(70, 30, 900, 500), [], "right")
    self.assertGreaterEqual(rect.left, 70)
    self.assertGreaterEqual(rect.top, 30)
```

- [ ] **Step 2: Run tests and verify RED**

Run: `python -m unittest test_cases.test_chart_labels -v`

Expected: FAIL with missing module.

- [ ] **Step 3: Implement deterministic candidate placement**

候选顺序为 preferred、相反方向、上移 24/48/72px、下移 24/48/72px；每个候选先夹取到 bounds，再选择第一个不与 `occupied` 相交的矩形；全部碰撞时选择总重叠面积最小者。`Rect.intersects()` 使用严格面积相交，边缘相接不算碰撞。

- [ ] **Step 4: Integrate into chart rendering**

在 `draw_chart()` 中先绘制曲线，再绘制带白底和浅灰边框的图例卡；为阈值、U1mA、0.75U1mA、I75 依次调用 `place_label()`，将返回矩形加入 occupied；标签离数据点超过 10px 时绘制短引导线。不得改变数据点坐标和计算值。

- [ ] **Step 5: Run chart and app suites**

Run: `python -m unittest test_cases.test_chart_labels test_cases.test_chart_view test_cases.test_app_v3 -v`

Expected: 纯布局和现有图表标注测试全部通过。

- [ ] **Step 6: Commit chart-label unit**

```powershell
git add -- voltage_current_tester/chart_labels.py voltage_current_tester/app_v3.py test_cases/test_chart_labels.py
git commit -m "fix: avoid chart legend and annotation overlap"
```

---

### Task 7: Diagnose and Fix Maximize Black Flash with Latest-Only Rendering

**Files:**
- Create: `voltage_current_tester/ui_resize.py`
- Create: `test_cases/test_ui_resize.py`
- Create: `tools/ui_maximize_probe.py`
- Modify: `voltage_current_tester/app_v3.py:134-155, 301-310, 864, 2055-2097`

**Interfaces:**
- Produces: `ResizeTelemetry.record(width, height, timestamp)`, `.configure_count`, `.draw_count`, `.coalesced_count`.
- Produces: `LatestOnlyGate.request(key) -> int` and `LatestOnlyGate.is_current(token) -> bool`.

- [ ] **Step 1: Write failing coalescing tests**

```python
def test_latest_only_gate_invalidates_older_resize_work(self):
    gate = LatestOnlyGate()
    first = gate.request((1360, 860))
    second = gate.request((1920, 1080))
    self.assertFalse(gate.is_current(first))
    self.assertTrue(gate.is_current(second))

def test_same_size_requests_are_counted_as_coalesced(self):
    telemetry = ResizeTelemetry()
    telemetry.record_configure(1920, 1080, 1.0)
    telemetry.record_configure(1920, 1080, 1.001)
    self.assertEqual(telemetry.configure_count, 2)
    self.assertEqual(telemetry.unique_size_count, 1)
```

- [ ] **Step 2: Run tests and verify RED**

Run: `python -m unittest test_cases.test_ui_resize -v`

Expected: FAIL with missing module.

- [ ] **Step 3: Implement diagnostics and establish root-cause evidence**

实现无 Tk 的 gate/telemetry。`AppV3` 根窗口和 chart Canvas 的 Configure 只调用 `_on_resize_event(width, height)`，记录事件并让已有 `_schedule_draw()` 复用同一个 pending draw；禁止每个事件创建新的未登记回调。

`tools/ui_maximize_probe.py` 创建 AppV3、模拟器完成一轮后，使用 `state("zoomed")`/`state("normal")` 各 20 次，每次等待窗口尺寸达到目标而不是固定长 sleep，最终输出 JSON：循环次数、Configure 数、draw 数、合并数、最大 draw ms、线程数、pending after 数。

执行三组对照并保存输出：

```powershell
python tools/ui_maximize_probe.py --cycles 20 --chart normal
python tools/ui_maximize_probe.py --cycles 20 --chart hidden
python tools/ui_maximize_probe.py --cycles 20 --chart static
```

根据差异只选一个根因分支：

- hidden 无黑闪且 normal 有：修复同步 chart redraw 阻塞，保留最后一次尺寸绘制。
- hidden 仍黑闪：检查根/ttk/Panedwindow 未覆盖区域，统一 `#F4F7FA` 背景并在最大化前后记录 Expose。
- static 无黑闪但 normal 有：数据扫描或 Canvas item 构造为瓶颈，继续使用缓存并减少重复 Tk item 创建。

- [ ] **Step 4: Write a regression assertion for the confirmed root cause**

若确认是重绘堆积，测试断言 100 次 Configure 只留下一个有效 token 且 `draw_count <= 2`；若确认是容器露底，测试断言 root、shell、Panedwindow host、bottom host 和 Canvas 的背景均不是 `#000000` 且相等。测试名称必须写明确认的根因，不使用模糊 `test_no_flicker`。

- [ ] **Step 5: Implement the minimal confirmed fix and verify 20 cycles**

Run: `python -m unittest test_cases.test_ui_resize test_cases.test_app_v3 -v`

Then run all three probe commands again. Expected: 20 次循环完成、pending after 为 0 或 1、draw 次数显著低于 Configure 次数，连续捕获不出现黑色客户区。

- [ ] **Step 6: Commit diagnostic and confirmed fix**

```powershell
git add -- voltage_current_tester/ui_resize.py voltage_current_tester/app_v3.py test_cases/test_ui_resize.py tools/ui_maximize_probe.py
git commit -m "fix: coalesce resize rendering and remove maximize flicker"
```

---

### Task 8: Full UI, Performance, and Safety Verification

**Files:**
- Modify only when a fresh failing regression identifies a specific defect.

**Interfaces:**
- Consumes: all tasks above.
- Produces: verification evidence only; no new runtime feature.

- [ ] **Step 1: Run focused safety regressions**

Run:

```powershell
python -m unittest test_cases.test_coordinator.CoordinatorTest.test_start_timeout_queues_emergency_disable test_cases.test_coordinator.CoordinatorTest.test_stop_ack_requires_both_disable_confirmations test_cases.test_coordinator.CoordinatorTest.test_target_reached_below_limit_never_sends_higher_set test_cases.test_app_v3.AppV3Test.test_disable_output_button_sends_command test_cases.test_app_v3.AppV3Test.test_emergency_buttons_stay_enabled_on_communication_loss -v
```

Expected: 全部通过，双入口未改变协议或状态机行为。

- [ ] **Step 2: Run complete suite twice**

Run twice:

```powershell
$env:U1MA_TEST='1'; $env:U1MA_MUTE='1'; python -m unittest discover -s test_cases -v
```

Expected: 两次均退出码 0，stderr 无 `Variable.__del__`、`invalid command name`、线程异常或 Tcl 告警。

- [ ] **Step 3: Compile all Python sources**

Run: `python -m compileall -q voltage_current_tester test_cases tools`

Expected: 退出码 0。

- [ ] **Step 4: Benchmark chart and resize performance**

复用 `ChartViewCache` 对 1k/5k/10k/50k 点各运行 5 次，记录 miss/hit/Canvas 中位数和峰值内存；运行 `ui_maximize_probe.py --cycles 20 --chart normal`，记录 Configure 合并率和最大 draw ms。

Success criteria: 50k 缓存命中不重扫数据、Canvas 绘制约在 16.7ms 帧预算附近；若超出，报告实测值和机器环境，不写“已优化完成”。

- [ ] **Step 5: Inspect restored, maximized, and DPI layouts**

实际启动 `.\启动软件V3.pyw`，分别检查：1360×860、最大化、DPI 125%/150%；确认顶部全局急停、左侧急停、V/I、右侧等距导出、底部复制/清空/收起、图例和四个图表标注均可见且不重叠。

- [ ] **Step 6: Inspect exact worktree scope**

Run:

```powershell
git status --short
git diff --check
git diff --name-only HEAD~7..HEAD
```

确认未改计算语义和协议常量；列出仍需 MCU、低压硬件、真实高压验证的边界。
