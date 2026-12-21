# VaristorPro 协作总后台（Docker Compose 自部署手册）

本目录包含 **VaristorPro（氧化锌压敏电阻 U1mA 智能测试系统，原名 HV-VI-Tector）** 的 Docker 化总后台全栈代码、无损增量迁移与数据库初始化脚本。

> **说明**：桌面客户端默认离线运行，不内置任何服务器地址。如需多人协作、网页端质量分析与内网更新分发，请按本手册在您自己的 Linux/Windows Docker 宿主机上部署后，在客户端「登录后台」或「设置 → 云端」中填写自建地址。

## 快速开始（自部署）

1. 进入 `server/` 目录并从模板创建 `.env`：

```bash
cd server
cp .env.example .env
```

2. 编辑 `.env`，将**全部** `CHANGE_ME_*` 替换为高强度随机密码与密钥（切勿提交 `.env` 到 Git）：
   - `MYSQL_PASSWORD` / `MYSQL_ROOT_PASSWORD` / `REDIS_PASSWORD`
   - `APP_SECRET_KEY` / `DESKTOP_API_KEY`
   - `ADMIN_INIT_PASSWORD`（**首次空库启动必填**，用于初始化管理员 `admin` 账号；留空或保留 `CHANGE_ME_*` 占位符将被拒绝初始化）
   - `ENGINEER_INIT_PASSWORD`（可选；填写后首次空库启动会额外创建 4 个示例工程师账号，留空则仅创建管理员账号）
   - 按需调整 `WEB_HOST_PORT`（默认 `18080`）、`MYSQL_HOST_PORT`（默认 `13306`）、`REDIS_HOST_PORT`（默认 `16379`）

3. 构建并启动 4 个容器：

```bash
mkdir -p data/mysql data/redis downloads backups
docker compose up -d --build
```

4. 验证服务健康并访问总后台：

```bash
docker compose ps
curl -s http://127.0.0.1:18080/api/v1/health
```

浏览器打开 `http://<你的服务器IP或域名>:18080`，使用 `admin` 和你在 `.env` 中设置的 `ADMIN_INIT_PASSWORD` 登录；并在 VaristorPro 桌面端「登录后台」中填写相同地址即可接入。

## 容器架构（4 容器隔离网络 `hv-vi-tector-net`）

| 服务名 | 镜像 | 容器内端口 | 宿主机默认端口 | 相对挂载目录 | 说明 |
| --- | --- | --- | --- | --- | --- |
| `hv-mysql` | `mysql:8.0` | `3306` | `13306` | `./data/mysql` | InnoDB + `utf8mb4_0900_ai_ci`，主库 `hv_vi_tector` |
| `hv-redis` | `redis:7-alpine` | `6379` | `16379` | `./data/redis` | AOF 持久化 + 密码鉴权：会话令牌、热点缓存、幂等锁、登录防暴破限流 |
| `hv-api` | `hv-vi-tector-api:3.1.0` | `8000` | 仅容器网暴露 | — | FastAPI + SQLAlchemy 2.0 + PyMySQL + Redis + openpyxl + 纯 Decimal α 引擎 |
| `hv-web` | `hv-vi-tector-web:3.1.0` | `80` | `18080` | `./downloads`（只读挂载） | Nginx Gzip + 安全响应头 + 反向代理 `/api/`、`/docs`、`/downloads/` 与 Fluent 深/浅色后台 SPA |

## 数据库表结构（`hv_vi_tector`，10 张表 + 13 条外键约束）

1. `sys_engineers`：工程师与后台账号表（`PK: id`，`UK: emp_code, username`；PBKDF2-SHA256 哈希，角色 `ADMIN/ENGINEER/VIEWER`）
2. `test_devices`：测试机台/高压源设备台账表（`PK: id`，`UK: device_code`，`FK: owner_engineer_id -> sys_engineers.id`，`KEY: idx_devices_status_calib(status, next_calib_date)`；记录序列号、固件、工位、校准日期与到期倒计时预警）
3. `test_records`：测试记录主表（`PK: id`，`UK: record_uid`，`FK: owner_engineer_id -> sys_engineers.id ON DELETE RESTRICT`，`FK: device_id -> test_devices.id ON DELETE SET NULL`；含覆盖/复合索引 `idx_records_batch_date`、`idx_records_mode_state_time`；`u1ma_v / u01ma_v / alpha_val / v75_v / i75_ua / limit_ua` 严格 `DECIMAL`，未达阈值存 `NULL`）
4. `test_record_curves`：V-I 曲线采样点表（与主表 1:1 垂直拆表，`PK & FK: record_id -> test_records.id ON DELETE CASCADE`，避免列表查询扫描大 JSON）
5. `record_shares`：数据分享流转表（`PK: id`，`UK: share_uid`，关联发起人与接收人，支持批量多接收人分享，独立 `share_note` 不污染记录备注）
6. `record_note_history`：数据备注修改审计表（`PK: id`，关联记录与修改人）
7. `feedback_items`：数据工程反馈与软件建议表（`PK: id`，`UK: feedback_uid`，含 `attachment_data MEDIUMTEXT` 可选 Base64 现场截图附件，支持 `mine_only=true` 个人工单与回复回查）
8. `app_releases`：客户端版本发布与「检查更新」数据源（`PK: id`，`UK: version`，配合 `/downloads/` 提供直链下载；**客户端要求 `sha256` 非空，否则拒绝安装**）
9. `audit_logs`：系统操作审计日志表（`PK: id`，`FK: actor_engineer_id -> sys_engineers.id`，记录登录、登录失败、SSO 签发/换取、上传、分享、导出、设备/规格变更等）
10. `product_specs`：产品工艺规格上下限表（`PK: id`，`UK: spec_code`，`KEY: idx_specs_active_prefix`，含 `u1ma_min_v / u1ma_max_v / i75_max_ua / alpha_min`，用于按批次自动统计 PASS/FAIL 良率、Cpk 与规格合格框；**增改删限管理员**）

## 网页总后台功能模块（`http://<your-host>:18080`）

- **登录与免登直达（SSO）**：支持账号/工号登录、防暴破限流，以及桌面客户端点击「我的数据」签发 **30 秒一次性 Redis 票据**（`POST /api/v1/auth/sso-ticket` -> `POST /api/v1/auth/sso-exchange`）自动换取独立浏览器会话并擦除 URL 票据。
- **总览仪表盘**：分色 KPI 卡片（含在用机台数与校准到期预警）、多周期（`14天/30天/90天`）与 3 样式交互式测试趋势图（`柱线组合 / 面积趋势 / 有效率占比` + 底部 5 格周期汇总条）、待处理反馈与最新入库记录；毛玻璃顶栏集成 14 节点阿里云/腾讯 NTP 权威时钟、深/浅主题切换与自助修改密码。
- **数据中心 · 我的数据**：支持按「全部记录 / 我的测试 / 收到分享 / 团队共享库」与机台/模式/近 90 天/隐藏模拟器筛选，交互式 V-I 曲线悬停读数、备注历史、分享流转、Excel/CSV 导出（含机台、U0.1mA 与 α）。
- **质量分析图表（默认近 90 天，全图固定双层顶栏防按钮跳动）**：4 张零外部依赖高清 Canvas 交互图（图 1 支持 `U1mA–I75 散点 / U1mA–α 散点 / 密度热力图` 三模式、图 2 SPC 控制图三指标切换 + ±3σ 控制带、图 3 U1mA 分布直方图与批次良率/Cpk、图 4 工程师/机台/异常帕累托图），支持点击散点直达曲线、导出高清 PNG 与一键生成 A4 质检报告（PDF/HTML）。
- **客户端下载中心（`http://<your-host>:18080/downloads/`）**：由 `dist/downloads-page.html` + Nginx 路由直出替代裸目录，自动同步深/浅主题、实时拉取 `/api/v1/releases/latest` 更新日志与 `/api/v1/health` 服务状态、实时探测安装包大小与时间，提供标准安装版 / 免安装单文件 / 便携压缩包与 `SHA256SUMS.txt` 一键复制校验；直链 `/downloads/<filename>` 关闭 `autoindex` 并保持完全兼容客户端「检查更新」。
- **批次良率与规格**：按批次自动匹配工艺规格并统计 PASS/FAIL、良率、Cpk、离散度与平均 α；规格模板增改删限管理员；α 散点参考线读取 `alpha_min`。
- **测试机台台账**：登记限管理员；编辑限机台责任人或管理员；更新校准日期与证书号、自动显示 `正常 / 即将到期 / 已超期` 徽章。
- **分享流转中心 / 反馈与建议（支持预览客户端自动抓取的现场截图；工单处理限管理员）/ 工程师名单 / 版本与审计**。

## 安全与运维建议

- **记录与权限**：`POST /api/v1/records` 更新已有 `record_uid` 时仅归属工程师或 `ADMIN` 可写；备注修改同归属校验；分享已读状态限接收方/发送方/管理员/`ALL_COLLEAGUES`。
- **登录防暴力破解**：Redis 限流保护（同一 IP + 账号连续失败 10 次锁定 300 秒并返回 `429`，同时写入 `LOGIN_FAILED` 审计日志）。
- **幂等增量迁移**：`hv-api` 启动时自动校验并无损补齐新增表、列、索引与外键，并对缺失 `alpha_val` 的历史曲线记录执行一次自动回填。
- **生产环境加固建议**：
  - 如需跨网段或公网访问，请在 `hv-web` 前置 **HTTPS（TLS）反向代理**，并限制 `13306` / `16379` 仅绑定 `127.0.0.1` 或由宿主机防火墙屏蔽外网访问；
  - 建议在宿主机 `/etc/docker/daemon.json` 配置 `"log-driver": "json-file"` 及 `max-size` / `max-file` 防止容器日志占满磁盘，并通过定时任务定期执行 MySQL 热备与 `gzip -t` 完整性校验；
  - 客户端安装包分发：将自行构建的 EXE/ZIP 放入 `./downloads/` 并刷新 `SHA256SUMS.txt`，在总后台「版本与审计」中填写完整 `download_url` 与 `sha256` 后即可供客户端「检查更新」使用。

## 常用运维命令（在 `server/` 部署目录执行）

```bash
# 查看 4 个容器健康状态
docker compose ps

# 查看后端 API 日志
docker compose logs -f --tail=100 hv-api

# 手动热备 MySQL 数据库（压缩保存，权限收紧为 0600）
set -a && source .env && set +a
docker exec -e MYSQL_PWD="$MYSQL_PASSWORD" hv-mysql \
  mysqldump -u"$MYSQL_USER" --single-transaction --routines --triggers "$MYSQL_DATABASE" \
  | gzip > "./backups/${MYSQL_DATABASE}_$(date +%Y%m%d_%H%M%S).sql.gz"

# 从备份还原数据库（谨慎操作，会覆盖现有数据）
set -a && source .env && set +a
gunzip -c ./backups/<备份文件名>.sql.gz \
  | docker exec -i -e MYSQL_PWD="$MYSQL_PASSWORD" hv-mysql mysql -u"$MYSQL_USER" "$MYSQL_DATABASE"

# 仅重建/重启应用层（保留数据库与 Redis 持久化数据）
docker compose build hv-api hv-web && docker compose up -d hv-api hv-web

# 安全停止（保留 ./data 持久化卷）
docker compose down
```
