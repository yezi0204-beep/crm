-- Run against the CRM MySQL database before starting the updated backend.
CREATE TABLE IF NOT EXISTS user_menu_grants (
    username VARCHAR(191) NOT NULL,
    menu_key VARCHAR(96) NOT NULL,
    data_scope VARCHAR(64) NOT NULL DEFAULT 'self',
    granted_by VARCHAR(191) NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (username, menu_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS project_external_costs (
    id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    contract_id BIGINT NOT NULL,
    cost_type VARCHAR(32) NOT NULL,
    title TEXT NOT NULL,
    counterparty TEXT,
    amount DECIMAL(18,2) NOT NULL,
    paid_amount DECIMAL(18,2) NOT NULL DEFAULT 0,
    occur_date DATE,
    remark TEXT,
    created_by VARCHAR(191) NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_external_contract_type (contract_id, cost_type)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
