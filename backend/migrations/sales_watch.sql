CREATE TABLE IF NOT EXISTS sales_watch (
    username VARCHAR(191) NOT NULL,
    customer_id BIGINT NOT NULL,
    PRIMARY KEY (username, customer_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
