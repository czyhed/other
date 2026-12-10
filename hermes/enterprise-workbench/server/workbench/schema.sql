CREATE TABLE IF NOT EXISTS realm (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    app_id VARCHAR(256) NOT NULL,
    corp_id VARCHAR(256) NOT NULL
);
CREATE TABLE IF NOT EXISTS employee (
    workspace_id VARCHAR(36) PRIMARY KEY,
    union_id VARCHAR(256) NOT NULL UNIQUE,
    display_name VARCHAR(256) NOT NULL
);
CREATE TABLE IF NOT EXISTS assigned_skill (
    workspace_id VARCHAR(36) NOT NULL REFERENCES employee ON DELETE CASCADE,
    name VARCHAR(64) NOT NULL,
    content TEXT NOT NULL,
    PRIMARY KEY (workspace_id, name)
);
CREATE TABLE IF NOT EXISTS login_flow (
    digest CHAR(64) PRIMARY KEY,
    browser CHAR(64) NOT NULL,
    challenge CHAR(43) NOT NULL,
    port INTEGER NOT NULL CHECK (port BETWEEN 1024 AND 65535),
    desktop_state VARCHAR(256) NOT NULL,
    expires BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS upstream_code (
    digest CHAR(64) PRIMARY KEY,
    expires BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS login_grant (
    digest CHAR(64) PRIMARY KEY,
    workspace_id VARCHAR(36) NOT NULL REFERENCES employee ON DELETE CASCADE,
    challenge CHAR(43) NOT NULL,
    expires BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS desktop_session (
    digest CHAR(64) PRIMARY KEY,
    workspace_id VARCHAR(36) NOT NULL REFERENCES employee ON DELETE CASCADE,
    expires BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS model_session (
    digest CHAR(64) PRIMARY KEY,
    parent CHAR(64) NOT NULL REFERENCES desktop_session(digest) ON DELETE CASCADE,
    expires BIGINT NOT NULL
);
CREATE INDEX IF NOT EXISTS model_session_parent ON model_session(parent);
CREATE INDEX IF NOT EXISTS flow_expiry ON login_flow(expires);
CREATE INDEX IF NOT EXISTS upstream_expiry ON upstream_code(expires);
CREATE INDEX IF NOT EXISTS grant_expiry ON login_grant(expires);
CREATE INDEX IF NOT EXISTS session_expiry ON desktop_session(expires);
CREATE INDEX IF NOT EXISTS grant_workspace ON login_grant(workspace_id);
CREATE INDEX IF NOT EXISTS session_workspace ON desktop_session(workspace_id);
