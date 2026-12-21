# V3.1 Industrial Sound Policy Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 用 A 方案工业设备提示音替换正式资源，并确保一次连接或一次测试不会堆叠播放无关阶段音。

**Architecture:** 保留 `SoundService` 的后台队列、优先级和故障循环；在 `AppV3` 增加一次性安全完成提示门控，只改变 UI 触发策略。默认 WAV 生成器改为与 A 方案一致的固定音高脉冲，正式资源与构建产物同步。

**Tech Stack:** Python 3、Tkinter、winsound、wave、unittest、PyInstaller、Inno Setup。

## Global Constraints

- 不修改 U1mA、0.75U1mA、I75、TARGET_REACHED、SESSION、SEQ、OUT、CRC 和残压安全语义。
- 声音只作为辅助提示，不作为安全状态或测试成功依据。
- 不覆盖 `sounds/A_工业设备提示音_试听/`，保留用户试听样品。

---

### Task 1: 播放策略回归测试

**Files:**
- Modify: `test_cases/test_app_v3.py`
- Test: `test_cases/test_app_v3.py`

**Interfaces:**
- Consumes: `AppV3.connect_backend(play_sound: bool = True)`、`AppV3.start_test()`、`AppV3.disable_output()`。
- Produces: 连接、正常流程、自动连接和紧急关断的声音事件断言。

- [ ] 添加记录 `SoundService` 调用的测试替身和四条声音序列测试。
- [ ] 运行新增测试，确认当前实现因额外 `hv_off/safe/target/connect` 而失败。

### Task 2: 最小播放策略实现

**Files:**
- Modify: `voltage_current_tester/app_v3.py`
- Test: `test_cases/test_app_v3.py`

**Interfaces:**
- Consumes: 协调器现有 `safety` 与 `state`，不修改协调器。
- Produces: `_safe_sound_armed: bool` 一次性门控和可抑制连接音的 `connect_backend(play_sound=True)`。

- [ ] 仅在测试开始或紧急关断时置位安全完成提示。
- [ ] 删除正常完成的 `target` 提示和普通状态迁移的 `hv_off` 提示。
- [ ] 初始连接及开始按钮自动连接时抑制额外安全阶段音或连接音。
- [ ] 运行新增测试，确认全部通过。

### Task 3: A 方案正式资源与默认生成器

**Files:**
- Modify: `voltage_current_tester/sound_service.py`
- Modify: `test_cases/test_sound_service.py`
- Replace: `sounds/connect.wav`, `sounds/start.wav`, `sounds/target.wav`, `sounds/hv_off.wav`, `sounds/safe.wav`, `sounds/warning.wav`, `sounds/fault.wav`

**Interfaces:**
- Consumes: 现有 `EVENT_FILES` 文件名约定。
- Produces: 44.1 kHz、16-bit、单声道固定音高脉冲 WAV；缺失资源时可生成同类默认声音。

- [ ] 先修改测试，要求 44.1 kHz、16-bit、单声道和 A 方案时长。
- [ ] 运行测试，确认旧多音阶生成器失败。
- [ ] 将生成器改为固定频率脉冲，并用已试听文件覆盖正式 WAV。
- [ ] 运行声音专项测试并比对试听/正式文件内容。

### Task 4: 文档、全量回归与发布

**Files:**
- Modify: `README.md`
- Modify: `docs/使用说明.md`
- Modify: `docs/项目说明.md`
- Modify: `docs/release/README.md`
- Modify: `docs/release/ACCEPTANCE.md`

**Interfaces:**
- Consumes: 最终播放策略、测试结果和构建产物。
- Produces: 与实际实现一致的操作说明、项目状态、验收记录与发布包。

- [ ] 更新声音行为、辅助提示边界和验收步骤。
- [ ] 运行 `python -m unittest discover -s test_cases -v`。
- [ ] 运行 `cmd /d /c build_v31.bat` 并核对 EXE。
- [ ] 运行 Inno Setup 编译并核对安装包时间、大小和 SHA-256。
- [ ] 清理本轮构建缓存，但保留正式 EXE、安装包、数据目录、标定与试听目录。
