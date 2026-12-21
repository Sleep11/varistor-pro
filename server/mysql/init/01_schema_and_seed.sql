-- ============================================================================
-- HV-VI-Tector（氧化锌电阻片 U1mA 测试系统）总后台数据库初始化脚本
-- MySQL 8.0 / InnoDB / utf8mb4_0900_ai_ci / +08:00
-- ============================================================================

CREATE DATABASE IF NOT EXISTS `hv_vi_tector`
  DEFAULT CHARACTER SET utf8mb4
  DEFAULT COLLATE utf8mb4_0900_ai_ci;

USE `hv_vi_tector`;

-- ----------------------------------------------------------------------------
-- 1. 工程师/用户表 (sys_engineers)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `sys_engineers` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  `emp_code` VARCHAR(32) NOT NULL COMMENT '工号（唯一）',
  `username` VARCHAR(64) NOT NULL COMMENT '登录账号（唯一）',
  `display_name` VARCHAR(64) NOT NULL COMMENT '显示姓名（与桌面端人员列表对应，如张工）',
  `password_hash` VARCHAR(255) NOT NULL COMMENT 'PBKDF2-SHA256 密码哈希',
  `role` ENUM('ADMIN', 'ENGINEER', 'VIEWER') NOT NULL DEFAULT 'ENGINEER' COMMENT '角色权限',
  `department` VARCHAR(64) NOT NULL DEFAULT '高压测试组' COMMENT '所属部门/班组',
  `email` VARCHAR(128) NULL DEFAULT NULL COMMENT '邮箱',
  `phone` VARCHAR(32) NULL DEFAULT NULL COMMENT '联系电话',
  `is_active` TINYINT(1) NOT NULL DEFAULT 1 COMMENT '是否启用：1启用 0停用',
  `last_login_at` DATETIME NULL DEFAULT NULL COMMENT '最近登录时间',
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_engineers_emp_code` (`emp_code`),
  UNIQUE KEY `uk_engineers_username` (`username`),
  KEY `idx_engineers_display_name` (`display_name`),
  KEY `idx_engineers_active_role` (`is_active`, `role`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='工程师与后台账号表';

-- ----------------------------------------------------------------------------
-- 1.5 测试机台/设备台账表 (test_devices) —— 关联“人 + 机 + 料”溯源与校准提醒
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `test_devices` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  `device_code` VARCHAR(64) NOT NULL COMMENT '机台编号（唯一），如 DEV-01',
  `device_name` VARCHAR(128) NOT NULL COMMENT '机台名称',
  `model` VARCHAR(64) NOT NULL DEFAULT '' COMMENT '设备型号/高压源型号',
  `serial_no` VARCHAR(64) NOT NULL DEFAULT '' COMMENT '设备序列号',
  `firmware_version` VARCHAR(32) NOT NULL DEFAULT '' COMMENT '控制板固件版本',
  `location` VARCHAR(128) NOT NULL DEFAULT '' COMMENT '实验室/工位',
  `owner_engineer_id` BIGINT UNSIGNED NULL DEFAULT NULL COMMENT '设备责任工程师ID',
  `last_calib_date` DATE NULL DEFAULT NULL COMMENT '最近校准日期',
  `next_calib_date` DATE NULL DEFAULT NULL COMMENT '下次校准到期日',
  `calib_cert_no` VARCHAR(64) NOT NULL DEFAULT '' COMMENT '校准证书编号',
  `status` ENUM('ACTIVE', 'MAINTENANCE', 'CALIB_DUE', 'RETIRED') NOT NULL DEFAULT 'ACTIVE' COMMENT '机台状态',
  `note` VARCHAR(500) NOT NULL DEFAULT '' COMMENT '设备备注',
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_devices_code` (`device_code`),
  KEY `idx_devices_status_calib` (`status`, `next_calib_date`),
  KEY `idx_devices_owner` (`owner_engineer_id`),
  CONSTRAINT `fk_devices_owner_engineer`
    FOREIGN KEY (`owner_engineer_id`) REFERENCES `sys_engineers` (`id`)
    ON DELETE SET NULL ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='测试机台设备台账与校准周期表';

-- ----------------------------------------------------------------------------
-- 2. 测试记录主表 (test_records)
--    所有电压/电流结果严格采用 DECIMAL(12,4)，未达阈值时为 NULL，绝不写末点替代
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `test_records` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  `record_uid` VARCHAR(36) NOT NULL COMMENT '全局唯一记录单号（用于客户端幂等同步）',
  `owner_engineer_id` BIGINT UNSIGNED NOT NULL COMMENT '归属工程师ID',
  `product_id` VARCHAR(128) NOT NULL DEFAULT '' COMMENT '产品编号',
  `batch_id` VARCHAR(128) NOT NULL DEFAULT '' COMMENT '批次号',
  `note` VARCHAR(1000) NOT NULL DEFAULT '' COMMENT '数据备注（与反馈独立，直接关联测试记录）',
  `u1ma_v` DECIMAL(12, 4) NULL DEFAULT NULL COMMENT 'U1mA 结果(V)，未达阈值时为NULL',
  `u01ma_v` DECIMAL(12, 4) NULL DEFAULT NULL COMMENT '0.1mA(100µA)插值电压(V)，未跨越时为NULL',
  `alpha_val` DECIMAL(10, 4) NULL DEFAULT NULL COMMENT '非线性系数 α = 1 / log10(U1mA / U0.1mA)',
  `v75_v` DECIMAL(12, 4) NULL DEFAULT NULL COMMENT '0.75*U1mA 电压(V)',
  `i75_ua` DECIMAL(12, 4) NULL DEFAULT NULL COMMENT '0.75U1mA 对应漏电流 I75(µA)',
  `device_id` BIGINT UNSIGNED NULL DEFAULT NULL COMMENT '测试机台设备ID（关联 test_devices.id）',
  `limit_ua` DECIMAL(12, 4) NOT NULL DEFAULT 1000.0000 COMMENT '目标阈值电流(µA)',
  `standard_run` TINYINT(1) NOT NULL DEFAULT 1 COMMENT '是否标准 1000µA 测试',
  `result_state` VARCHAR(32) NOT NULL DEFAULT 'INVALID' COMMENT '协议判定态：VALID/INVALID/STOPPED/FAULT/EST_ONLY等',
  `result_display` VARCHAR(64) NOT NULL DEFAULT '' COMMENT '中文结果展示文案',
  `stop_reason` VARCHAR(128) NOT NULL DEFAULT '' COMMENT '停止原因（原始码/中文）',
  `safety_state` VARCHAR(32) NOT NULL DEFAULT '' COMMENT '安全/残压状态码',
  `session_code` VARCHAR(64) NOT NULL DEFAULT '-' COMMENT '协议 0.3 SESSION 标识',
  `protocol_version` VARCHAR(16) NOT NULL DEFAULT '0.3' COMMENT '串口协议版本',
  `software_version` VARCHAR(32) NOT NULL DEFAULT '3.1.0' COMMENT '客户端软件版本',
  `run_mode` VARCHAR(32) NOT NULL DEFAULT '真实串口' COMMENT '运行模式：真实串口 / 模拟器',
  `axis_mode` VARCHAR(32) NOT NULL DEFAULT '电流-电压' COMMENT '坐标轴模式',
  `sample_count` INT UNSIGNED NOT NULL DEFAULT 0 COMMENT '原始采样点总数',
  `uploaded_to_hub` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否已上传总后台（全员可查）',
  `tested_at` DATETIME NOT NULL COMMENT '测试完成时间',
  `tested_date` DATE NOT NULL COMMENT '测试日期（按日索引加速）',
  `is_deleted` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '软删除标记：0正常 1已删除',
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '入库时间',
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_records_uid` (`record_uid`),
  KEY `idx_records_owner_date` (`owner_engineer_id`, `tested_date`, `is_deleted`),
  KEY `idx_records_hub_date` (`uploaded_to_hub`, `tested_date`, `is_deleted`),
  KEY `idx_records_product_batch` (`product_id`, `batch_id`),
  KEY `idx_records_tested_at` (`tested_at`),
  KEY `idx_records_state_mode` (`result_state`, `run_mode`),
  KEY `idx_records_device_date` (`device_id`, `tested_date`, `is_deleted`),
  KEY `idx_records_batch_date` (`batch_id`, `tested_date`, `is_deleted`),
  KEY `idx_records_mode_state_time` (`is_deleted`, `run_mode`, `result_state`, `tested_at`),
  CONSTRAINT `fk_records_owner_engineer`
    FOREIGN KEY (`owner_engineer_id`) REFERENCES `sys_engineers` (`id`)
    ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT `fk_records_device`
    FOREIGN KEY (`device_id`) REFERENCES `test_devices` (`id`)
    ON DELETE SET NULL ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='氧化锌电阻片 U1mA 测试记录主表';

-- ----------------------------------------------------------------------------
-- 3. 测试曲线归档点表 (test_record_curves) —— 与主表 1:1 垂直拆表，避免列表回表扫描大 JSON
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `test_record_curves` (
  `record_id` BIGINT UNSIGNED NOT NULL COMMENT '主键且外键关联 test_records.id',
  `point_count` INT UNSIGNED NOT NULL DEFAULT 0 COMMENT '归档曲线点数（最多 600 点）',
  `max_voltage_v` DECIMAL(12, 4) NULL DEFAULT NULL COMMENT '曲线最大电压(V)',
  `max_current_ua` DECIMAL(12, 4) NULL DEFAULT NULL COMMENT '曲线最大电流(µA)',
  `samples_json` JSON NOT NULL COMMENT '压缩采样点数组 [[voltage_v, current_ua, out, seq], ...]',
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  PRIMARY KEY (`record_id`),
  CONSTRAINT `fk_curves_record`
    FOREIGN KEY (`record_id`) REFERENCES `test_records` (`id`)
    ON DELETE CASCADE ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='测试记录 V-I 曲线采样点归档表（垂直拆表）';

-- ----------------------------------------------------------------------------
-- 4. 数据分享流转表 (record_shares)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `record_shares` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  `share_uid` VARCHAR(36) NOT NULL COMMENT '分享单号（客户端幂等去重）',
  `record_id` BIGINT UNSIGNED NOT NULL COMMENT '被分享的测试记录ID',
  `sender_engineer_id` BIGINT UNSIGNED NOT NULL COMMENT '发起分享的工程师ID',
  `target_type` ENUM('ENGINEER', 'ALL_COLLEAGUES', 'HUB') NOT NULL COMMENT '分享目标类型',
  `recipient_engineer_id` BIGINT UNSIGNED NULL DEFAULT NULL COMMENT '目标工程师ID（target_type=ENGINEER 时必填）',
  `share_note` VARCHAR(1000) NOT NULL DEFAULT '' COMMENT '分享附言/备注快照',
  `read_status` ENUM('UNREAD', 'READ', 'ACKNOWLEDGED') NOT NULL DEFAULT 'UNREAD' COMMENT '接收状态',
  `read_at` DATETIME NULL DEFAULT NULL COMMENT '已读/确认时间',
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '分享时间',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_shares_uid` (`share_uid`),
  KEY `idx_shares_recipient_status` (`recipient_engineer_id`, `read_status`, `created_at`),
  KEY `idx_shares_sender_time` (`sender_engineer_id`, `created_at`),
  KEY `idx_shares_record` (`record_id`),
  KEY `idx_shares_target_time` (`target_type`, `created_at`),
  CONSTRAINT `fk_shares_record`
    FOREIGN KEY (`record_id`) REFERENCES `test_records` (`id`)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT `fk_shares_sender`
    FOREIGN KEY (`sender_engineer_id`) REFERENCES `sys_engineers` (`id`)
    ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT `fk_shares_recipient`
    FOREIGN KEY (`recipient_engineer_id`) REFERENCES `sys_engineers` (`id`)
    ON DELETE RESTRICT ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='测试数据分享流转记录表';

-- ----------------------------------------------------------------------------
-- 5. 数据备注变更历史表 (record_note_history)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `record_note_history` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  `record_id` BIGINT UNSIGNED NOT NULL COMMENT '关联测试记录ID',
  `editor_engineer_id` BIGINT UNSIGNED NOT NULL COMMENT '修改人工程师ID',
  `old_note` VARCHAR(1000) NOT NULL DEFAULT '' COMMENT '修改前备注',
  `new_note` VARCHAR(1000) NOT NULL DEFAULT '' COMMENT '修改后备注',
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '修改时间',
  PRIMARY KEY (`id`),
  KEY `idx_note_hist_record_time` (`record_id`, `created_at`),
  KEY `idx_note_hist_editor` (`editor_engineer_id`),
  CONSTRAINT `fk_note_hist_record`
    FOREIGN KEY (`record_id`) REFERENCES `test_records` (`id`)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT `fk_note_hist_editor`
    FOREIGN KEY (`editor_engineer_id`) REFERENCES `sys_engineers` (`id`)
    ON DELETE RESTRICT ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='测试数据备注修改审计历史表';

-- ----------------------------------------------------------------------------
-- 6. 反馈与建议表 (feedback_items) —— 覆盖「数据工程反馈」与「软件意见建议」
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `feedback_items` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  `feedback_uid` VARCHAR(36) NOT NULL COMMENT '反馈单号（幂等去重）',
  `category` ENUM('data_feedback', 'software_feedback') NOT NULL COMMENT '反馈分类',
  `record_id` BIGINT UNSIGNED NULL DEFAULT NULL COMMENT '关联测试记录ID（数据工程反馈可选）',
  `submitter_engineer_id` BIGINT UNSIGNED NULL DEFAULT NULL COMMENT '提交工程师ID',
  `tags_json` JSON NOT NULL COMMENT '勾选标签数组，如 ["需复测","数据异常"]',
  `content` TEXT NOT NULL COMMENT '反馈正文',
  `contact` VARCHAR(128) NOT NULL DEFAULT '' COMMENT '联系方式（可选）',
  `session_summary_json` JSON NULL DEFAULT NULL COMMENT '提交时附带的测试会话摘要快照',
  `attachment_data` MEDIUMTEXT NULL COMMENT '可选现场截图附件(Base64 DataURL)',
  `status` ENUM('OPEN', 'IN_REVIEW', 'RESOLVED', 'CLOSED') NOT NULL DEFAULT 'OPEN' COMMENT '处理状态',
  `handler_engineer_id` BIGINT UNSIGNED NULL DEFAULT NULL COMMENT '处理人ID',
  `reply_note` TEXT NULL COMMENT '处理回复/结论',
  `resolved_at` DATETIME NULL DEFAULT NULL COMMENT '解决时间',
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '提交时间',
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_feedback_uid` (`feedback_uid`),
  KEY `idx_feedback_cat_status_time` (`category`, `status`, `created_at`),
  KEY `idx_feedback_record` (`record_id`),
  KEY `idx_feedback_submitter` (`submitter_engineer_id`),
  KEY `idx_feedback_handler` (`handler_engineer_id`),
  CONSTRAINT `fk_feedback_record`
    FOREIGN KEY (`record_id`) REFERENCES `test_records` (`id`)
    ON DELETE SET NULL ON UPDATE CASCADE,
  CONSTRAINT `fk_feedback_submitter`
    FOREIGN KEY (`submitter_engineer_id`) REFERENCES `sys_engineers` (`id`)
    ON DELETE SET NULL ON UPDATE CASCADE,
  CONSTRAINT `fk_feedback_handler`
    FOREIGN KEY (`handler_engineer_id`) REFERENCES `sys_engineers` (`id`)
    ON DELETE SET NULL ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='数据工程反馈与软件意见建议表';

-- ----------------------------------------------------------------------------
-- 7. 软件版本发布表 (app_releases) —— 供客户端「检查更新」使用
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `app_releases` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  `version` VARCHAR(32) NOT NULL COMMENT '软件版本号，如 3.1.0',
  `protocol_version` VARCHAR(16) NOT NULL DEFAULT '0.3' COMMENT '配套串口协议版本',
  `channel` ENUM('stable', 'beta') NOT NULL DEFAULT 'stable' COMMENT '发布通道',
  `force_update` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否强制更新',
  `download_url` VARCHAR(512) NOT NULL DEFAULT '' COMMENT '安装包下载地址',
  `sha256` VARCHAR(64) NOT NULL DEFAULT '' COMMENT '安装包 SHA-256 校验值',
  `changelog` TEXT NOT NULL COMMENT '更新日志',
  `is_active` TINYINT(1) NOT NULL DEFAULT 1 COMMENT '是否生效',
  `published_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '发布时间',
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_releases_version` (`version`),
  KEY `idx_releases_channel_active` (`channel`, `is_active`, `published_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='客户端版本发布与检查更新表';

-- ----------------------------------------------------------------------------
-- 8. 操作审计日志表 (audit_logs)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `audit_logs` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  `actor_engineer_id` BIGINT UNSIGNED NULL DEFAULT NULL COMMENT '操作人ID',
  `action` VARCHAR(64) NOT NULL COMMENT '操作类型（LOGIN/UPLOAD_RECORD/SHARE_RECORD等）',
  `resource_type` VARCHAR(32) NOT NULL COMMENT '资源类型',
  `resource_id` VARCHAR(64) NOT NULL DEFAULT '' COMMENT '资源ID或单号',
  `client_ip` VARCHAR(64) NOT NULL DEFAULT '' COMMENT '来源IP',
  `detail_json` JSON NULL DEFAULT NULL COMMENT '详情JSON',
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '操作时间',
  PRIMARY KEY (`id`),
  KEY `idx_audit_time` (`created_at`),
  KEY `idx_audit_actor_time` (`actor_engineer_id`, `created_at`),
  KEY `idx_audit_action` (`action`),
  CONSTRAINT `fk_audit_actor`
    FOREIGN KEY (`actor_engineer_id`) REFERENCES `sys_engineers` (`id`)
    ON DELETE SET NULL ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='系统操作审计日志表';

-- ----------------------------------------------------------------------------
-- 9. 产品工艺规格模板表 (product_specs) —— 供批次良率与 PASS/FAIL 自动判定使用
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `product_specs` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  `spec_code` VARCHAR(64) NOT NULL COMMENT '规格编号（唯一），如 ZN-420V',
  `product_prefix` VARCHAR(64) NOT NULL DEFAULT '' COMMENT '匹配的产品编号前缀（留空表示手动指定或通用默认）',
  `u1ma_min_v` DECIMAL(12, 4) NOT NULL COMMENT 'U1mA 合格下限(V)',
  `u1ma_max_v` DECIMAL(12, 4) NOT NULL COMMENT 'U1mA 合格上限(V)',
  `i75_max_ua` DECIMAL(12, 4) NOT NULL COMMENT '0.75U1mA 漏电流 I75 合格上限(µA)',
  `alpha_min` DECIMAL(8, 4) NULL DEFAULT NULL COMMENT '非线性系数 alpha 合格下限',
  `description` VARCHAR(255) NOT NULL DEFAULT '' COMMENT '工艺规格说明',
  `is_active` TINYINT(1) NOT NULL DEFAULT 1 COMMENT '是否启用',
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_specs_code` (`spec_code`),
  KEY `idx_specs_prefix_active` (`product_prefix`, `is_active`),
  KEY `idx_specs_active_prefix` (`is_active`, `product_prefix`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='氧化锌电阻片产品工艺规格上下限表';

-- ----------------------------------------------------------------------------
-- 初始版本发布记录与默认规格模板（默认密码账号由后端启动时按环境变量安全哈希初始化）
-- ----------------------------------------------------------------------------
INSERT IGNORE INTO `product_specs`
  (`spec_code`, `product_prefix`, `u1ma_min_v`, `u1ma_max_v`, `i75_max_ua`, `description`, `is_active`)
VALUES
  ('ZN-420V', 'ZN-420', 400.0000, 440.0000, 25.0000, '常规 420V 压敏电阻片标准工艺窗口', 1),
  ('ZN-5000V', 'ZN-5K', 4750.0000, 5250.0000, 50.0000, '高压 5kV 氧化锌电阻片标准工艺窗口', 1);

INSERT IGNORE INTO `app_releases`
  (`version`, `protocol_version`, `channel`, `force_update`, `download_url`, `sha256`, `changelog`, `is_active`, `published_at`)
VALUES
  (
    '3.1.0',
    '0.3',
    'stable',
    0,
    '',
    '',
    'HV-VI-Tector V3.1.0 正式版：\n1. PySide6 + pyqtgraph Fluent 浅色/深色双主题工作台；\n2. 协议 0.3 单步轮询与纯 Decimal U1mA/I75 插值；\n3. 内置三栏「分享数据」工作台、数据备注独立关联与多维检索；\n4. 支持对接 Docker 协作总后台（MySQL 8.0 + Redis 7）。',
    1,
    NOW()
  );
