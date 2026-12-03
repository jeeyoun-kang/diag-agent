CREATE TABLE IF NOT EXISTS incidents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    triggered_at TEXT NOT NULL,
    trigger_metric TEXT NOT NULL,
    trigger_value REAL NOT NULL,
    diagnosis TEXT,
    tool_calls_json TEXT,
    action_proposed TEXT,
    action_approved INTEGER,
    action_taken TEXT,
    action_taken_at TEXT,
    post_check_value REAL,
    diagnosis_correct INTEGER,
    resolved_at TEXT,
    api_calls INTEGER,
    input_tokens INTEGER,
    output_tokens INTEGER
);

-- 기준선(평소 상태) 데이터: 매 측정마다 한 줄. 임계값을 데이터 근거로 정하는 데 쓴다
CREATE TABLE IF NOT EXISTS metric_samples (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sampled_at TEXT NOT NULL,
    cpu_percent REAL,
    memory_available_percent REAL,
    commit_percent REAL,
    swap_percent REAL,
    disk_percent REAL
);
