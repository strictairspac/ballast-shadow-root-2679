BASE = [
    {"recipe": "BR-051", "fine_bp": 2500, "coarse_bp": 7500},
    {"recipe": "BR-052", "fine_bp": 3000, "coarse_bp": 7000},
    {"recipe": "BR-053", "fine_bp": 2800, "coarse_bp": 7200},
]

# V2：只传 BR-051 的变动行。
V2_CHANGE = [
    {"recipe": "BR-051", "fine_bp": 2700, "coarse_bp": 7300},
]

# V3：只传 BR-052 的变动行；演示中故意让它先于 V2 到站。
V3_CHANGE = [
    {"recipe": "BR-052", "fine_bp": 3200, "coarse_bp": 6800},
]

# 兼容旧影子页测试中“一次提交多条修订”的常量名。
REVISION = V2_CHANGE + V3_CHANGE

# V4：回执丢失后重试。
V4_CHANGE = [
    {"recipe": "BR-053", "fine_bp": 3100, "coarse_bp": 6900},
]

# V5 增量后来被清理；迟到副本仍必须被版本栅栏拒绝。
V5_CHANGE = [
    {"recipe": "BR-051", "fine_bp": 2800, "coarse_bp": 7200},
]

# V6 只含 BR-053 相对 V5 的变化，但因 V5 已清理，用整版快照追上。
V6_CHANGE = [
    {"recipe": "BR-053", "fine_bp": 3200, "coarse_bp": 6800},
]

SNAPSHOT_V6 = [
    {"recipe": "BR-051", "fine_bp": 2800, "coarse_bp": 7200},
    {"recipe": "BR-052", "fine_bp": 3200, "coarse_bp": 6800},
    {"recipe": "BR-053", "fine_bp": 3200, "coarse_bp": 6800},
]

V8_EARLY_CHANGE = [
    {"recipe": "BR-051", "fine_bp": 2900, "coarse_bp": 7100},
]

SYNC_PAYLOAD = {
    "work_section": "K7 工段",
    "station_code": "B-01 拌料站",
    "initial_version": 1,
    "online": True,
    "recipes": BASE,
    "messages": [
        {"op": "network", "online": False},
        {
            "op": "delta", "delivery_id": "D-V2", "version": 2, "base_version": 1,
            "changes": V2_CHANGE, "delivered": False,
        },
        {"op": "network", "online": True},
        {
            "op": "delta", "delivery_id": "D-V3", "version": 3, "base_version": 2,
            "changes": V3_CHANGE,
        },
        {
            "op": "delta", "delivery_id": "D-V2", "version": 2, "base_version": 1,
            "changes": V2_CHANGE,
        },
        {
            "op": "delta", "delivery_id": "D-V4", "version": 4, "base_version": 3,
            "changes": V4_CHANGE, "ack_lost": True,
        },
        {"op": "retry", "delivery_id": "D-V4", "attempt": 2},
        {
            "op": "delta", "delivery_id": "D-V6-EARLY", "version": 6, "base_version": 5,
            "changes": V6_CHANGE,
        },
        {"op": "purge", "version": 5, "reason": "演示增量保留窗口到期"},
        {
            "op": "snapshot", "delivery_id": "S-V6", "version": 6,
            "recipes": SNAPSHOT_V6,
        },
        {
            "op": "delta", "delivery_id": "D-V5-LATE", "version": 5, "base_version": 4,
            "changes": V5_CHANGE,
        },
        {"op": "sign", "version": 7, "signed_by": "生产签发主管"},
        {
            "op": "delta", "delivery_id": "D-V8-EARLY", "version": 8, "base_version": 7,
            "changes": V8_EARLY_CHANGE,
        },
    ],
}

OFFLINE_PAYLOAD = {
    "work_section": "K9 工段",
    "station_code": "B-02 拌料站",
    "initial_version": 3,
    "online": False,
    "recipes": [
        {"recipe": "BR-101", "fine_bp": 4000, "coarse_bp": 6000},
        {"recipe": "BR-102", "fine_bp": 3500, "coarse_bp": 6500},
    ],
    "messages": [
        {
            "op": "delta", "delivery_id": "K9-V4-OFFLINE", "version": 4, "base_version": 3,
            "changes": [{"recipe": "BR-101", "fine_bp": 4200, "coarse_bp": 5800}],
            "delivered": False,
        },
        {"op": "network", "online": True},
        {
            "op": "delta", "delivery_id": "K9-V4", "version": 4, "base_version": 3,
            "changes": [{"recipe": "BR-101", "fine_bp": 4200, "coarse_bp": 5800}],
            "ack_lost": True,
        },
        {"op": "retry", "delivery_id": "K9-V4", "attempt": 2},
        {
            "op": "delta", "delivery_id": "K9-V6-EARLY", "version": 6, "base_version": 5,
            "changes": [{"recipe": "BR-101", "fine_bp": 4300, "coarse_bp": 5700}],
        },
        {"op": "purge", "version": 5},
        {
            "op": "snapshot", "delivery_id": "K9-S6", "version": 6,
            "recipes": [
                {"recipe": "BR-101", "fine_bp": 4300, "coarse_bp": 5700},
                {"recipe": "BR-102", "fine_bp": 3600, "coarse_bp": 6400},
            ],
        },
        {
            "op": "delta", "delivery_id": "K9-V5-LATE", "version": 5, "base_version": 4,
            "changes": [{"recipe": "BR-102", "fine_bp": 3600, "coarse_bp": 6400}],
        },
        {"op": "sign", "version": 7, "signed_by": "生产签发主管"},
        {
            "op": "delta", "delivery_id": "K9-V8-EARLY", "version": 8, "base_version": 7,
            "changes": [{"recipe": "BR-102", "fine_bp": 3700, "coarse_bp": 6300}],
        },
    ],
}

FIXTURES = [
    {
        "code": "BR-K7-1124",
        "title": "K7 段拌料站增量乱序与整版交接",
        "description": "演练断网沿用 V1、V3 先到等 V2、回执丢失重试、V5 清理后整版 V6 追上，以及迟到旧增量被拦截。",
        "payload": SYNC_PAYLOAD,
    },
    {
        "code": "BR-K9-1124",
        "title": "K9 段断网沿用、回执重试与整版追上",
        "description": "站端初始离线时继续使用 V3 手头配方；联网后 V4 只换版一次，并继续演练缺口、清理、整版快照和旧增量栅栏。",
        "payload": OFFLINE_PAYLOAD,
    },
]
