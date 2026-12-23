-- Empty, isolated MySQL 8 gateway schema. Derived from bisheng-gateway
-- 150ca6a06b: docker/db/init.sql, update_v_1.0.sql, update_v_2.5.sql,
-- update_v_iam_sync.sql. Apply only to the dedicated container's damox schema.
USE damox;
CREATE TABLE gt_group_resource (
    id INT AUTO_INCREMENT PRIMARY KEY, group_id INT NOT NULL,
    resource_id VARCHAR(256) NOT NULL, resource_limit INT DEFAULT 0 NOT NULL,
    resource_type TINYINT NOT NULL
);
CREATE TABLE gt_sensitive_words (
    id INT AUTO_INCREMENT PRIMARY KEY, resource_id VARCHAR(256) NOT NULL,
    resource_type TINYINT, auto_words TEXT, words TEXT, words_types VARCHAR(32),
    is_check TINYINT DEFAULT 0 NOT NULL, create_time DATETIME NOT NULL,
    update_time DATETIME NOT NULL, logic_delete TINYINT DEFAULT 0 NOT NULL, auto_reply VARCHAR(128)
);
CREATE TABLE gt_user_group (
    id INT AUTO_INCREMENT PRIMARY KEY, group_name VARCHAR(256) NOT NULL,
    admin_user VARCHAR(512), admin_user_id VARCHAR(512), group_limit INT DEFAULT 0 NOT NULL,
    create_time DATETIME NOT NULL, update_time DATETIME NOT NULL, logic_delete TINYINT DEFAULT 0 NOT NULL
);
CREATE TABLE gt_block_record (
    id INT AUTO_INCREMENT PRIMARY KEY, chat_id VARCHAR(64), user_input TEXT,
    system_out TEXT, block_words TEXT, create_time DATETIME NOT NULL,
    update_time DATETIME NOT NULL, resource_id VARCHAR(64)
);
CREATE TABLE gt_department (
    id INT NOT NULL PRIMARY KEY, dept_name VARCHAR(256) NOT NULL,
    dept_limit INT DEFAULT 0 NOT NULL, create_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    update_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
);
CREATE TABLE gt_department_resource (
    id INT AUTO_INCREMENT PRIMARY KEY, department_id INT NOT NULL,
    resource_id VARCHAR(256) NOT NULL, resource_limit INT DEFAULT 0 NOT NULL,
    resource_type TINYINT NOT NULL, INDEX idx_dept_resource (department_id, resource_id)
);
CREATE TABLE gt_iam_sync_cursor (
    id INT NOT NULL PRIMARY KEY, last_pulled_ts BIGINT, last_full_at BIGINT, update_time DATETIME NOT NULL
);
INSERT INTO gt_iam_sync_cursor (id, update_time) VALUES (1, CURRENT_TIMESTAMP);
CREATE TABLE gt_iam_sync_message (
    sn VARCHAR(64) NOT NULL PRIMARY KEY, data_type VARCHAR(32) NOT NULL,
    operate_type VARCHAR(32) NOT NULL, data_id VARCHAR(128) NOT NULL, seen_at DATETIME NOT NULL,
    INDEX idx_iam_msg_seen (seen_at)
);
