from .fixtures import FIXTURES
from .pager import PageBudgetExceeded, ShadowPager
from .recipe import recipe_set
from .station import RecipeStation
from .sync_scenario import run_station

CONFIG = {
    "title": "拌料站配方增量同步与交接",
    "team": "岑砾道料 · 工段拌料站交接小组",
    "description": "断网时沿用手头整版配方；按签核顺序接收只含变动行的增量，乱序缺前版就等待，接齐后整版启用。",
    "direction": "版本化增量、缺口缓冲、整版原子切换与幂等回执",
    "mechanism": "站端记录在用版本、等待缺口、投递回执和版本栅栏；缺失增量清理后用整版快照追上，旧增量不得回退版本。",
    "modules": ["断网沿用", "签核增量", "乱序重演", "交接页面"],
    "unit": "配方同步演练单",
    "max_parameter": 128,
    "parameter_label": "演练参数（1–128）",
    "default_parameter": 5,
    "facts": ["断网沿用", "乱序等待", "整版启用", "回执幂等", "整版追上", "交接版本"],
    "palette": 9,
    "fixture": "BR-K7-1124 / K7 工段 / B-01 站",
}

PAGER_PHASES = {"volatile": "刷盘前", "flushed": "刷盘后换根前", "published": "换根成功"}
PHASES = PAGER_PHASES


def normalize(payload):
    """旧版影子页演练输入；新拌料站输入由 normalize_station/run_station 校验。"""
    if not isinstance(payload, dict):
        raise ValueError("输入需为对象")
    initial = recipe_set(payload.get("initial"), "initial")
    keep = payload.get("keep_baseline")
    if type(keep) is not bool:
        raise ValueError("keep_baseline 须为布尔值")
    events = payload.get("events")
    if not isinstance(events, list) or not 1 <= len(events) <= 64:
        raise ValueError("events 须有 1 至 64 个操作")
    normalized = []
    for event in events:
        if not isinstance(event, dict):
            raise ValueError("events 各项必须是对象")
        if event.get("op") == "release_baseline":
            normalized.append(("release_baseline", []))
            continue
        phase = event.get("phase")
        if event.get("op") != "revise" or not isinstance(phase, str) or phase not in PAGER_PHASES:
            raise ValueError("revise 需提供 volatile、flushed 或 published 阶段")
        normalized.append((phase, recipe_set(event.get("changes"), "changes")))
    return initial, keep, normalized


def normalize_station(payload):
    # run_station 本身是纯函数；登记资料时先完整演练一次，确保 JSON 可执行。
    return run_station(payload, CONFIG["default_parameter"])


def _is_pager_payload(payload):
    if not isinstance(payload, dict):
        return False
    if "keep_baseline" in payload:
        return True
    events = payload.get("events")
    return isinstance(events, list) and any(
        isinstance(event, dict) and (
            event.get("op") == "release_baseline"
            or (event.get("op") == "revise" and event.get("phase") in PAGER_PHASES)
        )
        for event in events
    )


def validate(payload):
    if _is_pager_payload(payload):
        normalize(payload)
    else:
        normalize_station(payload)


def page_list(page_ids):
    return "、".join(str(page_id) for page_id in page_ids) or "—"


def run_pager(payload, parameter):
    initial, keep, events = normalize(payload)
    if parameter < len(initial):
        raise ValueError("物理页预算放不下初始配方根")
    pager = ShadowPager(initial, parameter, keep)
    denied = recovered = reused = 0
    rows = []
    for index, (phase, changes) in enumerate(events, 1):
        assigned = recycled = released = []
        if phase == "release_baseline":
            released = pager.release()
            label = "释放基准快照"
        else:
            try:
                assigned, recycled, released, label = pager.replace(changes, phase)
            except PageBudgetExceeded as exc:
                denied += 1
                label = str(exc)
        recovered += len(released)
        reused += len(recycled)
        rows.append({
            "记录": f"步骤 {index}", "阶段": PAGER_PHASES.get(phase, "解封基准"),
            "当前根": pager.root.number, "影子页": page_list(assigned),
            "回收页": page_list(released), "复用页": page_list(recycled),
            "结论": label,
        })
    for code, page_id in sorted(pager.root.pointers.items()):
        recipe = pager.pages[page_id]
        rows.append({
            "记录": code, "阶段": "生效配方", "当前根": pager.root.number,
            "影子页": str(page_id), "回收页": "—", "复用页": "—",
            "结论": f"细料 {recipe.fine} 基点 / 粗料 {recipe.coarse} 基点",
        })
    return {
        "summary": f"生效根 R{pager.root.number}，回收 {recovered} 页次，预算拒绝 {denied} 次。",
        "metrics": {"已发布根次": pager.root.number, "回收页次": recovered,
                    "预算拒绝": denied, "复用页次": reused, "占用物理页": len(pager.pages)},
        "rows": rows,
    }


def run(payload, parameter, db=None):
    if _is_pager_payload(payload):
        return run_pager(payload, parameter)
    return run_station(payload, parameter)


run_sync = run_station
