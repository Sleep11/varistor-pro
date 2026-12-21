# V3.1 首页信息、Excel、报告与声音增强 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在不改变协议、计算、Coordinator 状态机和高压安全语义的前提下，实现已确认的首页区域 1/2/3、桌面 Excel 导出、新版 HTML 报告和增强 A 组音频。

**Architecture:** 首页只增加只读状态卡和稳定的 Tk 变量绑定；导出逻辑从 `app_v3.py` 提取到独立 `exporting.py`，以 Coordinator 快照生成 Excel 与 HTML，不参与测试状态机。声音继续由现有队列服务播放，只替换仓库正式 WAV，并增加设置页试听入口。

**Tech Stack:** Python 3.10+、Tkinter/ttk、openpyxl、标准库 HTML/SVG/WAV、unittest、PyInstaller、Inno Setup。

**执行状态（2026-08-14）：** Tasks 1–5 已落地并完成自动化回归与正式构建；Task 6 的 DPI、打印预览、安装/卸载等人工项以 `release/ACCEPTANCE.md` 的未勾选项为准。

## Global Constraints

- 不修改 U1mA、0.75U1mA、I75 的 Decimal 计算。
- 不修改 `TARGET_REACHED`、`OUTPUT_COMMAND_DISABLED`、`HV_DISABLE_FEEDBACK` 和残压安全语义。
- 不修改 CRC、SESSION、SEQ、OUT、SAMPLE_ID 的协议含义和校验顺序。
- UI、声音和报告均不得成为安全判断来源。
- 状态字段缺失或未知时显示未知/禁止接触，不推断为安全。
- 不重新引入可拖动日志区，不重构 Coordinator 核心状态机。
- 工作区已有用户改动，本计划不执行提交、重置、清理或覆盖旧产物。

---

### Task 1: 桌面目录与 Excel 工作簿

**Files:**
- Create: `voltage_current_tester/exporting.py`
- Modify: `requirements.txt`
- Modify: `voltage_current_tester/app_v3.py`
- Test: `test_cases/test_exporting.py`
- Test: `test_cases/test_app_v3.py`

**Interfaces:**
- Produces: `ExportContext`、`desktop_directory()`、`safe_export_stem()`、`build_excel_workbook()`、`save_excel_workbook()`。
- Consumes: `TestCoordinator` 只读字段、当前 SESSION 的 `events`、本地带时区时间。

- [ ] **Step 1: 写桌面目录和工作簿失败测试**

```python
def test_workbook_has_three_formatted_sheets(self):
    workbook = build_excel_workbook(coordinator, context)
    self.assertEqual(workbook.sheetnames, ["测试概要", "采样数据", "通信事件"])
    self.assertEqual(workbook["采样数据"].freeze_panes, "A2")
    self.assertEqual(workbook["采样数据"].auto_filter.ref, "A1:I3")
    self.assertEqual(workbook["采样数据"].column_dimensions["I"].width, 80)

def test_export_dialog_defaults_to_desktop_and_xlsx(self):
    with patch("voltage_current_tester.app_v3.desktop_directory", return_value=desktop), \
         patch("voltage_current_tester.app_v3.filedialog.asksaveasfilename", return_value="") as dialog:
        app.export_excel()
    self.assertEqual(dialog.call_args.kwargs["initialdir"], str(desktop))
    self.assertEqual(dialog.call_args.kwargs["defaultextension"], ".xlsx")
```

- [ ] **Step 2: 运行新测试并确认因接口不存在而失败**

Run: `python -m unittest test_cases.test_exporting test_cases.test_app_v3.AppV3Test.test_export_dialog_defaults_to_desktop_and_xlsx -v`

- [ ] **Step 3: 实现最小 Excel 导出**

```python
@dataclass(frozen=True)
class ExportContext:
    product_id: str
    batch_id: str
    mode: str
    port: str
    baud: str
    parameter_mode: str
    profile_id: str
    exported_at: datetime
    events: tuple[dict[str, object], ...]
    operation_log: str = ""
    communication_log: str = ""

def save_excel_workbook(path: Path, coordinator: TestCoordinator, context: ExportContext) -> None:
    workbook = build_excel_workbook(coordinator, context)
    workbook.save(path)
```

工作簿严格包含“测试概要/采样数据/通信事件”，设置微软雅黑字体、冻结首行、筛选、指定列宽、数字格式、自动换行和低饱和交替行；不使用公式，避免导出值与已确认计算结果产生第二套逻辑。

- [ ] **Step 4: 把首页按钮和对话框改为 Excel**

保留兼容入口 `export_csv()`，内部调用 `export_excel()`；按钮文案改为“导出 Excel”。保存对话框默认使用 `desktop_directory()`，一次只写一个 `.xlsx`。

- [ ] **Step 5: 运行 Excel 定向测试**

Run: `python -m unittest test_cases.test_exporting test_cases.test_app_v3.AppV3Test.test_export_dialog_defaults_to_desktop_and_xlsx test_cases.test_app_v3.AppV3Test.test_excel_export_creates_one_formatted_workbook -v`

---

### Task 2: 正式 HTML 报告与矢量 V-I 曲线

**Files:**
- Modify: `voltage_current_tester/exporting.py`
- Modify: `voltage_current_tester/app_v3.py`
- Test: `test_cases/test_exporting.py`
- Test: `test_cases/test_app_v3.py`

**Interfaces:**
- Produces: `build_vi_svg()`、`build_report_html()`。
- Consumes: Task 1 的 `ExportContext` 与 Coordinator 只读快照。

- [ ] **Step 1: 写报告结构失败测试**

```python
def test_report_is_summary_first_and_raw_logs_are_screen_only(self):
    text = build_report_html(coordinator, context)
    self.assertIn("<section class='result-grid'>", text)
    self.assertIn("<svg", text)
    self.assertIn("安全证据", text)
    self.assertIn("<details class='screen-only'>", text)
    self.assertIn("@page{size:A4 portrait", text)
    self.assertNotIn("<th>raw</th>", text)
```

- [ ] **Step 2: 运行测试并确认旧报告结构失败**

Run: `python -m unittest test_cases.test_exporting.ExportingTest.test_report_is_summary_first_and_raw_logs_are_screen_only -v`

- [ ] **Step 3: 实现纯函数报告生成器**

`build_vi_svg()` 只读取有效采样，固定 SVG viewBox 并对零跨度坐标提供安全退化；`build_report_html()` 输出结论卡、V-I 曲线、参数/设备、安全证据、通信统计、精简采样表和屏幕附录。打印 CSS 隐藏 `details.screen-only`，长字段换行且禁止横向溢出。

- [ ] **Step 4: 改造应用报告导出路径**

`AppV3._build_report_html()` 仅创建 `ExportContext` 并委托纯函数；报告保存对话框默认打开桌面，仍输出单个 `.html`。

- [ ] **Step 5: 运行报告定向测试**

Run: `python -m unittest test_cases.test_exporting test_cases.test_app_v3.AppV3Test.test_export_report_generates_html test_cases.test_app_v3.AppV3Test.test_report_uses_local_time_with_utc_offset -v`

---

### Task 3: 首页区域 1/2/3

**Files:**
- Modify: `voltage_current_tester/ui_theme.py`
- Modify: `voltage_current_tester/app_v3.py`
- Test: `test_cases/test_app_v3.py`

**Interfaces:**
- Produces: `_build_status_card()`、`_update_readiness_card()`、`_update_run_safety_card()`。
- Consumes: 现有 `_status_ui_signature()`、Coordinator 状态、通信计数和最新采样。

- [ ] **Step 1: 写布局和安全显示失败测试**

```python
def test_home_has_readiness_and_safety_evidence_cards(self):
    app.update()
    self.assertTrue(app._readiness_card.winfo_ismapped())
    self.assertTrue(app._run_safety_card.winfo_ismapped())
    self.assertEqual(app._digit_title_labels[0].cget("anchor"), "center")

def test_unknown_safety_never_reports_confirmed_safe(self):
    app._update_status_ui()
    self.assertNotEqual(app.software_residual_conclusion_var.get(), "已确认安全")
```

- [ ] **Step 2: 运行布局测试并确认控件不存在而失败**

Run: `python -m unittest test_cases.test_app_v3.AppV3Test.test_home_has_readiness_and_safety_evidence_cards test_cases.test_app_v3.AppV3Test.test_unknown_safety_never_reports_confirmed_safe -v`

- [ ] **Step 3: 实现区域 1**

标题样式改为微软雅黑 11pt、粗体、`#111827`；两张仪表卡用 grid 居中标题、数字和单位，OUT/SEQ/本轮元信息在下方整体居中。数字字号固定，不绑定窗口尺寸重建控件。

- [ ] **Step 4: 实现区域 2/3**

紧急关断下方增加只读“测试准备”；右侧数据操作下方增加“本轮运行/安全确认”。未知高压、残压或通信中断必须显示危险/未知状态；“软件残压结论：已确认安全”只在 `POST_TEST_SAFE + RESIDUAL_SAFE` 且关断证据完整时显示。

- [ ] **Step 5: 复用状态签名并运行 UI 定向测试**

新卡片只在 `_update_status_ui()` 的现有签名变化后更新，不增加新的 `after()` 循环。

Run: `python -m unittest test_cases.test_app_v3.AppV3Test.test_home_has_readiness_and_safety_evidence_cards test_cases.test_app_v3.AppV3Test.test_unknown_safety_never_reports_confirmed_safe test_cases.test_app_v3.AppV3Test.test_unchanged_status_does_not_rewrite_footer -v`

---

### Task 4: A 组音频增强与设置页试听

**Files:**
- Modify: `voltage_current_tester/sound_service.py`
- Modify: `voltage_current_tester/app_v3.py`
- Modify: `sounds/*.wav`
- Test: `test_cases/test_sound_service.py`
- Test: `test_cases/test_app_v3.py`

**Interfaces:**
- Produces: `wav_levels()` 测试辅助行为、设置页“播放测试音”按钮。
- Consumes: 现有 `SoundService.play()`，不改变队列、去重、优先级和故障抢占。

- [ ] **Step 1: 写音频峰值和试听失败测试**

```python
def test_shipped_wavs_are_loud_without_clipping(self):
    for event, filename in EVENT_FILES.items():
        peak = pcm_peak_dbfs(project_sounds / filename)
        target = -1.5 if event in {"warning", "fault", "hv_off"} else -3.0
        self.assertLessEqual(peak, target + 0.3)
        self.assertGreaterEqual(peak, target - 0.8)
        self.assertLess(absolute_peak, 32767)
```

- [ ] **Step 2: 运行测试并确认当前低电平素材失败**

Run: `python -m unittest test_cases.test_sound_service.SoundServiceTest.test_shipped_wavs_are_loud_without_clipping -v`

- [ ] **Step 3: 增强仓库正式 WAV**

对普通音频归一化至约 `-3 dBFS`，对 warning/fault/hv_off 归一化至约 `-1.5 dBFS`；使用峰值限幅，保持采样率、位深、时长和波形节奏，不覆盖运行目录中的外部自定义文件。

- [ ] **Step 4: 增加设置页试听**

按钮只调用 `self.sound.play("start")`，复用现有后台队列；不使用 `sleep()`，不直接调用 `winsound`。

- [ ] **Step 5: 运行声音定向测试**

Run: `python -m unittest test_cases.test_sound_service test_cases.test_app_v3.AppV3Test.test_settings_sound_test_uses_sound_queue -v`

---

### Task 5: 依赖、打包与文档落地

**Files:**
- Modify: `requirements.txt`
- Modify: `build_v31.bat`
- Modify: `README.md`
- Modify: `项目说明.md`
- Modify: `使用说明.md`
- Modify: `docs/使用说明.md`
- Modify: `docs/release/ACCEPTANCE.md`
- Modify: `docs/release/README.md`
- Test: `test_cases/test_docs.py`

**Interfaces:**
- Consumes: Tasks 1–4 的真实按钮名、文件格式和验收结果。

- [ ] **Step 1: 写依赖/文档一致性失败测试**

```python
def test_current_docs_name_excel_export(self):
    self.assertIn("导出 Excel", README.read_text(encoding="utf-8"))
    self.assertIn("openpyxl", REQUIREMENTS.read_text(encoding="utf-8"))
```

- [ ] **Step 2: 运行测试并确认当前仍描述规划/CSV而失败**

Run: `python -m unittest test_cases.test_docs -v`

- [ ] **Step 3: 更新运行与构建依赖**

在 `requirements.txt` 固定兼容范围 `openpyxl>=3.1,<4`；PyInstaller 继续通过源码 import 自动收集 openpyxl，构建后检查归档模块。

- [ ] **Step 4: 把文档从规划状态切换为已实现状态**

只在功能测试通过后更新当前能力、操作步骤、Excel 三工作表、桌面默认路径、报告结构和声音说明；验收清单未人工验证的项目仍保持未勾选。

- [ ] **Step 5: 运行文档测试**

Run: `python -m unittest test_cases.test_docs -v`

---

### Task 6: 全量验证与构建检查

**Files:**
- Verify only; do not delete or overwrite historical artifacts.

**Interfaces:**
- Consumes: Tasks 1–5 全部产物。

- [ ] **Step 1: 编译检查**

Run: `python -m py_compile voltage_current_tester/app_v3.py voltage_current_tester/exporting.py voltage_current_tester/sound_service.py voltage_current_tester/ui_theme.py`

- [ ] **Step 2: 全量单元测试**

Run: `$env:U1MA_TEST='1'; $env:U1MA_MUTE='1'; python -m unittest discover -s test_cases -v`

- [ ] **Step 3: 生成并重新打开代表性 Excel**

通过模拟器完成一次测试，导出到临时目录；使用 `openpyxl.load_workbook()` 验证 ZIP/工作表/行数/列宽/筛选/冻结窗格。工作簿不含公式，不需要 LibreOffice 重算。

- [ ] **Step 4: 验证 HTML 与资源**

检查报告包含 SVG、A4 CSS、无 RAW 主表；逐个读取正式 WAV，核对声道、采样率、位深、峰值和时长。

- [ ] **Step 5: 构建正式 EXE 与安装版**

Run: `cmd /c build_v31.bat`

Run: `& 'C:\Program Files (x86)\Inno Setup 6\ISCC.exe' '.\installer\installer.iss'`

构建失败时保留现有历史产物并如实报告；构建成功后只同步脚本既定的正式路径，不清理旧 EXE。

- [ ] **Step 6: 最终差异审查**

确认 `coordinator.py`、`calculations.py`、`protocol.py` 未因本次需求修改；检查用户原有未提交改动仍在。
