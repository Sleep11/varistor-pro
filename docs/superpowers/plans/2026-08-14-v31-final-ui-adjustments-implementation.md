# V3.1 Final UI Adjustments Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 固定主窗口并完成报告轴向、Windows 保存弹窗位置、信息页行距/颜色/行号的最后一轮 UI 调整。

**Architecture:** 保留 `AppV3` 的现有业务调用链，只在导出上下文中增加轴向快照；把 Windows 原生弹窗定位和 Text 行号绘制分别放入小型 UI 辅助模块。所有 Tk 更新仍在主线程，Windows 定位辅助线程只调用 Win32，并且有停止与回收边界。

**Tech Stack:** Python 3、Tkinter/ttk、Windows `ctypes`、现有 `unittest`、现有 HTML/SVG 导出。

## Global Constraints

- 不更换 Python/Tkinter，不引入大型 UI 框架或第三方主题库。
- 不修改 U1mA、0.75U1mA、I75、TARGET_REACHED、SESSION、SEQ、OUT、CRC、残压安全语义、串口协议字段、Coordinator 核心状态机和 MCU 本地高压关闭语义。
- 状态未知继续按危险状态显示。
- 不提交或推送；完成后先汇报 Git diff 和验证证据。
- 每项实现先新增失败测试，再写最小实现。

---

### Task 1: 固定主窗口并阻止最大化/拖拽缩放

**Files:**
- Modify: `voltage_current_tester/app_v3.py`
- Test: `test_cases/test_app_v3.py`

**Interfaces:**
- Consumes: `AppSettings.ui.window_geometry`
- Produces: `AppV3._fixed_window_geometry(saved: str) -> str`

- [ ] **Step 1: 写失败测试**

```python
def test_main_window_uses_fixed_default_size_and_disables_resize(self):
    app = AppV3()
    self.assertEqual((app.winfo_width(), app.winfo_height()), (1360, 860))
    self.assertEqual(tuple(bool(v) for v in app.resizable()), (False, False))
```

- [ ] **Step 2: 运行定向测试并确认失败**

Run: `python -m unittest test_cases.test_app_v3.AppV3Test.test_main_window_uses_fixed_default_size_and_disables_resize -v`

- [ ] **Step 3: 最小实现**

强制保存几何中的宽高为 `1360x860`，只保留合法的 `+x+y` 位置；调用 `self.resizable(False, False)`，保存设置时继续记录位置但不写入其他尺寸。

- [ ] **Step 4: 运行窗口相关测试**

Run: `python -m unittest test_cases.test_app_v3 -v`

### Task 2: 报告曲线跟随导出时的 XY 轴选择

**Files:**
- Modify: `voltage_current_tester/exporting.py`
- Modify: `voltage_current_tester/app_v3.py`
- Test: `test_cases/test_exporting.py`
- Test: `test_cases/test_app_v3.py`

**Interfaces:**
- Produces: `ExportContext.axis_mode: str = "电压-电流"`
- Produces: `build_vi_svg(samples: Iterable[object], axis_mode: str = "电压-电流") -> str`

- [ ] **Step 1: 写两种轴向的失败测试**

```python
def test_report_curve_uses_exported_axis_mode(self):
    current_x = replace(self._context(), axis_mode="电流-电压")
    voltage_x = replace(self._context(), axis_mode="电压-电流")
    self.assertIn("电流 (µA)", build_report_html(self._coordinator(), current_x))
    self.assertIn("电压 (V)", build_report_html(self._coordinator(), voltage_x))
```

- [ ] **Step 2: 确认测试先失败**

Run: `python -m unittest test_cases.test_exporting.ExportingTest.test_report_curve_uses_exported_axis_mode -v`

- [ ] **Step 3: 最小实现并保留默认兼容性**

把轴向放在不可变 `ExportContext` 尾部；`build_report_html()` 将快照传给 `build_vi_svg()`，SVG 的数据源、点坐标、轴标题和 aria-label 同步切换。Excel 工作表保持不变。

- [ ] **Step 4: 运行导出测试**

Run: `python -m unittest test_cases.test_exporting test_cases.test_app_v3 -v`

### Task 3: Windows 原生保存弹窗定位与尺寸限制

**Files:**
- Create: `voltage_current_tester/native_save_dialog.py`
- Modify: `voltage_current_tester/app_v3.py`
- Create: `test_cases/test_native_save_dialog.py`
- Modify: `test_cases/test_app_v3.py`

**Interfaces:**
- Produces: `DialogRect(x: int, y: int, width: int, height: int)`
- Produces: `calculate_dialog_rect(work_area, owner_rect, anchor_top, dpi_scale) -> DialogRect`
- Produces: `NativeSaveDialogPositioner.start() -> None`
- Produces: `NativeSaveDialogPositioner.stop(timeout: float = 0.25) -> None`

- [ ] **Step 1: 写位置计算、边界和 parent 参数失败测试**

```python
def test_dialog_aligns_right_and_stays_inside_work_area(self):
    rect = calculate_dialog_rect((0, 0, 1920, 1280), (0, 0, 1920, 1280), 711, 1.0)
    self.assertEqual(rect.x + rect.width, 1912)
    self.assertLessEqual(rect.y + rect.height, 703)
```

- [ ] **Step 2: 确认定向测试失败**

Run: `python -m unittest test_cases.test_native_save_dialog test_cases.test_app_v3 -v`

- [ ] **Step 3: 最小实现**

使用纯函数计算矩形；Windows 辅助线程只枚举当前进程的原生顶层对话框并调用 `SetWindowPos`，不读取或修改 Tk 控件。`AppV3` 在主线程提前捕获锚点和 owner 位置，调用 `asksaveasfilename(parent=self, ...)`，在返回后的 `finally` 中停止辅助线程。

- [ ] **Step 4: 运行定向测试**

Run: `python -m unittest test_cases.test_native_save_dialog test_cases.test_app_v3 -v`

### Task 4: 信息页行距、TX/RX 颜色和同步行号

**Files:**
- Create: `voltage_current_tester/text_line_numbers.py`
- Modify: `voltage_current_tester/app_v3.py`
- Create: `test_cases/test_text_line_numbers.py`
- Modify: `test_cases/test_app_v3.py`

**Interfaces:**
- Produces: `TextLineNumbers(parent, text, width=48)`
- Produces: `TextLineNumbers.add_removed_lines(count: int) -> None`
- Produces: `TextLineNumbers.reset() -> None`
- Produces: `TextLineNumbers.request_redraw() -> None`

- [ ] **Step 1: 写失败测试**

```python
def test_line_numbers_follow_trim_and_clear(self):
    gutter.add_removed_lines(10)
    self.assertEqual(gutter.display_number_for_text_line(1), 11)
    gutter.reset()
    self.assertEqual(gutter.display_number_for_text_line(1), 1)
```

另在 `test_app_v3.py` 断言三个 Text 的 `spacing1/spacing3`、通信前缀 tag、复制不含行号以及 clear 重置行号。

- [ ] **Step 2: 确认定向测试失败**

Run: `python -m unittest test_cases.test_text_line_numbers test_cases.test_app_v3 -v`

- [ ] **Step 3: 最小实现**

Canvas 只绘制 `Text.dlineinfo()` 返回的可见逻辑行；滚动、Configure、正文修改调用一次 `after_idle` 合并重画。`_append_comm()` 分段插入前缀 tag，正文和复制结果不变；日志裁剪时把删除行数交给 gutter，清空时重置。

- [ ] **Step 4: 运行定向测试并检查回调数量**

Run: `python -m unittest test_cases.test_text_line_numbers test_cases.test_app_v3 -v`

### Task 5: 完整回归和 UI 专项探针

**Files:**
- Modify if diagnostic-only fields are needed: `tools/ui_runtime_probe.py`

- [ ] **Step 1: 静态检查**

Run: `python -m compileall voltage_current_tester test_cases tools`

- [ ] **Step 2: 完整测试**

Run: `python -m unittest discover -s test_cases -v`

- [ ] **Step 3: UI 专项探针**

Run: `python tools/ui_runtime_probe.py`

记录默认尺寸、禁用最大化、四页切换、两种轴向、连接按钮、标注重叠、1000/5000/10000/50000 点准备耗时、after 回调、内存、空闲 CPU、关闭线程以及三个信息页行号状态。

- [ ] **Step 4: Git 范围检查**

Run: `git diff --check`

Run: `git status --short`

确认没有修改 Coordinator、协议、计算和安全语义文件，也没有加入 `build`、`dist`、`release`、`resource`、`data`、缓存或本机配置。

### Task 6: 标准测试 / 调试模式分段控件

**Files:**
- Modify: `voltage_current_tester/modern_widgets.py`
- Modify: `voltage_current_tester/app_v3.py:863-873`
- Modify: `test_cases/test_modern_widgets.py`
- Modify: `test_cases/test_app_v3.py`

**Interfaces:**
- Produces: `SegmentedRadioButton(parent, *, text, variable, value, accent, command, width, height)`
- Preserves: `AppV3.param_mode_var`, `AppV3.PARAM_STANDARD`, `AppV3.PARAM_DEBUG`, `AppV3._on_param_mode_changed()`

- [ ] **Step 1: 写失败测试**

在 `test_modern_widgets.py` 创建同一 `StringVar` 上的标准、调试两个控件，断言标准项默认选中且使用蓝色；调用调试项 `invoke()` 后变量变为 `调试模式`，调试项使用橙色且回调只执行一次。在 `test_app_v3.py` 断言首页使用两个 `SegmentedRadioButton`，而不是原生 `ttk.Radiobutton`。

- [ ] **Step 2: 确认定向测试失败**

Run: `python -m unittest test_cases.test_modern_widgets test_cases.test_app_v3.AppV3Test.test_parameter_mode_uses_colored_segmented_buttons -v`

Expected: FAIL，因为 `SegmentedRadioButton` 及首页分段控件属性尚不存在。

- [ ] **Step 3: 最小实现**

在 `modern_widgets.py` 增加仅负责显示与输入的 Canvas 控件：选中标准项时使用 `#EAF3FF/#0874C9/#075C9A`，选中调试项时使用 `#FFF3E8/#D97706/#A14F00`，未选中使用白底和中性边框；复用变量 trace，同步两个选项状态。鼠标、Enter、Space 调用 `invoke()`，只设置现有字符串变量并调用现有回调。首页用等宽两列替换两个 `ttk.Radiobutton`，不修改 `_on_param_mode_changed()`。

- [ ] **Step 4: 运行定向测试**

Run: `python -m unittest test_cases.test_modern_widgets test_cases.test_app_v3.AppV3Test.test_parameter_mode_uses_colored_segmented_buttons -v`

- [ ] **Step 5: 完整验证**

Run: `python -m compileall voltage_current_tester test_cases tools`

Run: `python -m unittest discover -s test_cases -v`

Run: `python tools/ui_runtime_probe.py`

Run: `git diff --check`

保持修改未暂存、未提交、未推送。
