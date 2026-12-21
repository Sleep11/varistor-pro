# VaristorPro 交叉验证缺陷清单（Cursor · 2026-11-24）

> **基线文档**：[CURSOR_CROSS_VALIDATION_GUIDE.md](./CURSOR_CROSS_VALIDATION_GUIDE.md)  
> **代码仓库**：`Sleep11/varistor-pro`（仓库根目录）  
> **审查范围**：模块 A（桌面）/ B（网页与 API）/ C（双链路协议）/ D（硬件与 STM32 C99）  
> **修复执行**：Cursor 本地已按 P0→P1→高价值 P2 落地（2026-11-24），详见下方状态。  
> **回归**：安全加固当时 Python **204/204 OK**。2026-11-25 协议边界收紧后为 **209/209 OK**；C99 主机套件 **3/3 PASS**；`charts.js` syntax OK。边界细则见 [协议边界收紧_2026-11-25.md](./协议边界收紧_2026-11-25.md)。  
> **非缺陷（指南第五节）**：实板 HAL 占位、厂家 Modbus 寄存器表未回填、无 EV 代码签名、无 0.75U1mA 二次稳压 —— 勿当 Bug 修。

---

## P0（阻断）

### P0-1 · A10 · 通信日志 / 导出泄露 ARM_TOKEN
- **状态**：已修复
- **修复说明**：新增 `voltage_current_tester/sensitivity.py`；`app_v3._append_comm` / `_record_event` / DATA 操作日志、`exporting` 原始帧与通信事件、诊断包通信日志均走 `redact_sensitive_frame/text`。
- **测试**：`test_cases/test_sensitivity.py`

### P0-2 · A10 · 诊断包打入明文 auth_token / api_key
- **状态**：已修复
- **修复说明**：`diagnostics.py` 仅写入 `config/app.sanitized.json`（掩码 `auth_token`/`api_key`），磁盘日志同样脱敏后入 ZIP。
- **测试**：`test_sensitivity.test_diagnostics_bundle_excludes_plaintext_secrets`

### P0-3 · B4 · 测试记录 upsert 无归属校验（越权覆写）
- **状态**：已修复
- **修复说明**：`server/api/app/main.py` upsert 更新分支增加 owner/ADMIN 校验（与 delete 对齐）。

---

## P1（高危）

### P1-1 · A8 · 更新包 SHA-256 为空仍允许安装
- **状态**：已修复
- **修复说明**：`cloud_client.download_file_with_progress` 在 `expected_sha256` 为空时硬失败并删除临时文件。
- **测试**：`test_cloud_client` 增补空 SHA 用例

### P1-2 · A10 · 诊断包磁盘日志未脱敏
- **状态**：已修复
- **修复说明**：随 P0-2，`logs/{app,serial,fault,audit}` 写入前 `redact_sensitive_text`。

### P1-3 · B4 · 工艺规格 POST/PATCH 非管理员可写
- **状态**：已修复
- **修复说明**：`create_spec` / `update_spec` 改为 `Depends(require_admin)`；schema/序列化补 `alpha_min`。

### P1-4 · B4 · 任意用户可改任意记录备注
- **状态**：已修复
- **修复说明**：`update_record_note` 增加 owner/ADMIN 校验。

---

## P2（中危）

### P2-1 · A2 · 非标准阈值 Excel 仍伪装「U1mA」标签
- **状态**：已修复
- **修复说明**：`exporting._summary_pairs` 与 HTML 对齐调试标签；`app_v3.export_excel` 默认文件名使用 `调试阈值{N}uA测试数据`。

### P2-2 · A9 · 导出期间可丢弃数据；HTML 导出堵 UI 线程
- **状态**：部分修复
- **修复说明**：`discard_test_data` 增加 `_export_in_progress` 硬守卫。HTML 改后台线程未做（避免大改 UI 流程，可下轮）。

### P2-3 · B4 · 分享已读 / 反馈处理 / 机台台账写权限过宽
- **状态**：已修复
- **修复说明**：分享状态限接收方/发送方/ADMIN/`ALL_COLLEAGUES`；反馈处理改 `require_admin`；机台创建改 admin，更新限责任人/ADMIN。

### P2-4 · B5 · 服务端 α 与桌面 Decimal 不完全等价
- **状态**：已修复
- **修复说明**：`alpha_calc.calculate_alpha` / U0.1mA 去掉返回值 quantize，与桌面全精度对齐（归档点仍无 v/i_status 时无法做 OK 点过滤，属数据契约限制）。

### P2-5 · B1/B2 · 图表工具栏可能换行跳动；α 参考线写死 28
- **状态**：部分修复
- **修复说明**：`charts.js` α 参考线改为读 `active_spec.alpha_min`（无则不画）。工具栏 `flex-wrap` 未改（需实机测布局）。

### P2-6 · D3 · gateway_tick 无条件喂外部看门狗
- **状态**：已修复
- **修复说明**：`gateway_fsm.c` 在 `FAULT_LOCKED` 时不调用 `feed_ext_watchdog`；C99 主机测试仍 3/3 PASS。

---

## P3（低危）剩余

| ID | 状态 | 说明 |
| --- | --- | --- |
| P3-1 | 未改 | 顶栏 124px vs 指南 120px，属规格漂移 |
| P3-2 | 未改 | 种子 release URL/SHA、nginx 缓存策略 |
| P3-3 | 未改 | 工程师列表未登录可读 |
| P3-4 | 未改 | 反馈图前端再校验（服务端已限 data:image） |
| P3-5 | 未改 | 指南 C5 与协议 DISCHARGING 表述统一（改文档即可） |
| P3-6 | 已修复 | `test_startup_imports` 子进程强制 `encoding=utf-8, errors=replace` |

---

## 验证命令

```powershell
$env:U1MA_TEST='1'; $env:U1MA_MUTE='1'; $env:PYTHONIOENCODING='utf-8'
.\.venv\Scripts\python.exe -m unittest discover -s test_cases -q

Set-Location firmware\stm32_gateway
gcc -std=c99 -Wall -Wextra -Werror -O2 -Iinclude src/protocol_v3.c src/modbus_rtu.c src/gateway_fsm.c tests/test_gateway_host.c -o build/test_gateway_host.exe
.\build\test_gateway_host.exe
Set-Location ..\..

node --check server\web\dist\charts.js
```

## 主要改动文件

- `voltage_current_tester/sensitivity.py`（新）
- `voltage_current_tester/diagnostics.py`
- `voltage_current_tester/app_v3.py`
- `voltage_current_tester/exporting.py`
- `voltage_current_tester/cloud_client.py`
- `server/api/app/main.py`
- `server/api/app/schemas.py`
- `server/api/app/services/alpha_calc.py`
- `server/web/dist/charts.js`
- `firmware/stm32_gateway/src/gateway_fsm.c`
- `test_cases/test_sensitivity.py`（新）
- `test_cases/test_cloud_client.py`
- `test_cases/test_startup_imports.py`
