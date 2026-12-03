-- NetWatch database. All "ts" columns are Unix seconds marking the START of the
-- bucket (minute / local hour / local midnight).

CREATE TABLE IF NOT EXISTS apps (
    id          INTEGER PRIMARY KEY,
    -- Path with version numbers blanked out, so "Discord\app-1.0.1" and
    -- "Discord\app-1.0.2" stay one app after an update.
    identity    TEXT NOT NULL UNIQUE,
    exe_name    TEXT NOT NULL,
    path        TEXT,
    description TEXT,
    first_seen  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS destinations (
    ip            TEXT PRIMARY KEY,
    domain        TEXT,
    domain_source TEXT,               -- 'dns' (what the app asked for) or 'rdns' (guess)
    country       TEXT,               -- ISO code, e.g. 'US'
    asn_org       TEXT,               -- provider, e.g. 'GOOGLE'
    is_local      INTEGER NOT NULL DEFAULT 0   -- 1 = home network, not internet
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS networks (
    id     INTEGER PRIMARY KEY,
    name   TEXT NOT NULL,
    type   TEXT NOT NULL,             -- 'wifi', 'ethernet', 'other'
    counts INTEGER NOT NULL DEFAULT 1, -- does it count toward the data plan?
    UNIQUE (name, type)
);

-- Raw records, one per connection per second. Only the last few minutes are
-- kept: they feed the live chart and the "Active connections" table.
CREATE TABLE IF NOT EXISTS traffic_live (
    ts          INTEGER NOT NULL,
    pid         INTEGER NOT NULL,
    app_id      INTEGER NOT NULL,
    dest_ip     TEXT    NOT NULL,
    network_id  INTEGER NOT NULL,
    protocol    TEXT    NOT NULL,
    remote_port INTEGER NOT NULL,
    bytes_down  INTEGER NOT NULL,
    bytes_up    INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_live_ts ON traffic_live (ts);

-- The primary key starts with ts, so it doubles as the index on ts.
CREATE TABLE IF NOT EXISTS traffic_minute (
    ts INTEGER NOT NULL, app_id INTEGER NOT NULL, dest_ip TEXT NOT NULL,
    network_id INTEGER NOT NULL, protocol TEXT NOT NULL, remote_port INTEGER NOT NULL,
    bytes_down INTEGER NOT NULL, bytes_up INTEGER NOT NULL,
    PRIMARY KEY (ts, app_id, dest_ip, network_id, protocol, remote_port)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ix_minute_app  ON traffic_minute (app_id, ts);
CREATE INDEX IF NOT EXISTS ix_minute_dest ON traffic_minute (dest_ip, ts);

CREATE TABLE IF NOT EXISTS traffic_hourly (
    ts INTEGER NOT NULL, app_id INTEGER NOT NULL, dest_ip TEXT NOT NULL,
    network_id INTEGER NOT NULL, protocol TEXT NOT NULL, remote_port INTEGER NOT NULL,
    bytes_down INTEGER NOT NULL, bytes_up INTEGER NOT NULL,
    PRIMARY KEY (ts, app_id, dest_ip, network_id, protocol, remote_port)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ix_hourly_app  ON traffic_hourly (app_id, ts);
CREATE INDEX IF NOT EXISTS ix_hourly_dest ON traffic_hourly (dest_ip, ts);

CREATE TABLE IF NOT EXISTS traffic_daily (
    ts INTEGER NOT NULL, app_id INTEGER NOT NULL, dest_ip TEXT NOT NULL,
    network_id INTEGER NOT NULL, protocol TEXT NOT NULL, remote_port INTEGER NOT NULL,
    bytes_down INTEGER NOT NULL, bytes_up INTEGER NOT NULL,
    PRIMARY KEY (ts, app_id, dest_ip, network_id, protocol, remote_port)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ix_daily_app  ON traffic_daily (app_id, ts);
CREATE INDEX IF NOT EXISTS ix_daily_dest ON traffic_daily (dest_ip, ts);

-- Internet bytes per hour without destinations. Small, so it is kept forever. The
-- reports, the data plan and the alerts read this table.
CREATE TABLE IF NOT EXISTS usage_hourly (
    ts INTEGER NOT NULL, app_id INTEGER NOT NULL, network_id INTEGER NOT NULL,
    bytes_down INTEGER NOT NULL, bytes_up INTEGER NOT NULL,
    PRIMARY KEY (ts, app_id, network_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ix_usage_app ON usage_hourly (app_id, ts);

-- "Set app limit" on the Apps screen.
CREATE TABLE IF NOT EXISTS app_limits (
    app_id      INTEGER PRIMARY KEY,
    limit_bytes INTEGER NOT NULL,
    period      TEXT NOT NULL          -- 'day' or 'cycle'
);

-- Highest speed of each day in bytes/second ("today's peak" on the dashboard).
CREATE TABLE IF NOT EXISTS daily_peaks (
    ts        INTEGER PRIMARY KEY,
    peak_down INTEGER NOT NULL DEFAULT 0,
    peak_up   INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS alerts_log (
    id      INTEGER PRIMARY KEY,
    ts      INTEGER NOT NULL,
    kind    TEXT NOT NULL,
    app_id  INTEGER,
    message TEXT NOT NULL,
    seen    INTEGER NOT NULL DEFAULT 0, -- 1 = shown as a Windows notification
    key     TEXT                        -- stops the same alert from repeating
);
CREATE INDEX IF NOT EXISTS ix_alerts_ts ON alerts_log (ts);

-- Your preferences, plus "status.*" rows the collector uses to report its health.
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT
) WITHOUT ROWID;
