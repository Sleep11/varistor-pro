# V3.1 Final UI Freeze Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 用固定多页面替换可拖动日志区，并修复轴切换、单文件 CSV、报告时区和调试阈值显示问题。

**Architecture:** 保留 AppV3、Coordinator 和 Backend 边界；只把 View 容器改为预创建 Frame + `tkraise()`。导出行为在 AppV3 的展示/序列化层调整，核心协议和计算保持不变。

**Tech Stack:** Python 3、Tkinter/ttk、自定义 RoundedButton、unittest、标准库 csv/html/datetime。

## Global Constraints

- 不修改协议、CRC、SESSION、SEQ、OUT、SAMPLE_ID。
- 不修改 Coordinator 核心状态机和高压安全语义。
- 不修改 U1mA、0.75U1mA、I75 算法。
- 保留用户当前未提交改动，不执行破坏性 Git 操作。

---

### Task 1: 固定页面容器和导航

**Files:**
- Modify: `voltage_current_tester/app_v3.py`
- Test: `test_cases/test_app_v3.py`

**Interfaces:**
- Produces: `AppV3.show_page(name: str) -> None`
- Produces: `_current_page`、`_pages`、`_page_buttons`

- [ ] 写失败测试：不存在 PanedWindow，四个页面可循环切换，安全顶部始终映射。
- [ ] 运行相关测试确认因旧结构失败。
- [ ] 建立首页、操作日志、通信调试、诊断信息固定 Frame。
- [ ] 移除拖动、收起和日志高度持久化路径。
- [ ] 运行页面和窗口生命周期测试。

### Task 2: 轴切换和按钮稳定性

**Files:**
- Modify: `voltage_current_tester/app_v3.py`
- Modify: `voltage_current_tester/modern_widgets.py`
- Test: `test_cases/test_app_v3.py`
- Test: `test_cases/test_modern_widgets.py`

**Interfaces:**
- Consumes: `show_page("home")`
- Produces: 幂等 `RoundedButton.configure()` 和只调度曲线的轴事件。

- [ ] 写失败测试：连续切换两种轴时连接按钮 widget id、映射和状态保持不变。
- [ ] 写失败测试：相同配置不重画 RoundedButton。
- [ ] 运行测试确认失败。
- [ ] 删除轴事件中的强制按钮 `_draw()`，只在配置变化时重画按钮。
- [ ] 运行相关测试。

### Task 3: 单文件 CSV 与本地时区报告

**Files:**
- Modify: `voltage_current_tester/app_v3.py`
- Test: `test_cases/test_app_v3.py`

**Interfaces:**
- Produces: `_local_export_time() -> datetime`
- Produces: 单一 CSV 的 `# events` 区段。

- [ ] 写失败测试：导出目录只有一个 CSV，CSV同时包含样本和TX/RX事件。
- [ ] 写失败测试：报告显示本地时间和 UTC 偏移，不再标成仅UTC。
- [ ] 运行测试确认失败。
- [ ] 调整CSV和HTML生成逻辑。
- [ ] 运行导出测试。

### Task 4: 调试阈值数据展示

**Files:**
- Modify: `voltage_current_tester/app_v3.py`
- Test: `test_cases/test_app_v3.py`

**Interfaces:**
- Consumes: Coordinator现有 `config.limit` 和 `final_result`
- Produces: `result_heading_var`、调试结果说明，不改变数值计算。

- [ ] 写参数化回归测试：1、3、10、100、500、1000 µA均产生样本和可见结果。
- [ ] 运行测试确认当前显示语义/刷新失败。
- [ ] 区分标准U1mA与调试阈值结果标签，并确保结束时立即刷新数字和图表。
- [ ] 运行调试阈值测试。

### Task 5: 性能、文档和全量验证

**Files:**
- Modify: `README.md`
- Modify: `使用说明.md`
- Modify: `项目说明.md`
- Test: `test_cases/`

**Interfaces:**
- Produces: UI冻结基线与可重复验证命令。

- [ ] 增加状态变化更新测试与页面隐藏诊断节流测试。
- [ ] 更新页面结构、CSV、报告时区和UI冻结文档。
- [ ] 运行 `python -m unittest discover -s test_cases -v`。
- [ ] 运行页面切换、20次最大化/恢复、调试多阈值和空闲CPU专项验证。
- [ ] 检查 `git diff`，确认没有协议/计算/Coordinator语义改动。
