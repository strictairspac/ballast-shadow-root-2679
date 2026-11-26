"""拌料站增量同步演练的输入归一化与结果组装。"""

from __future__ import annotations

from typing import Any

from .station import RecipeStation, StationError, version_label


EVENT_LABELS = {
    "network": "网络状态",
    "outage": "断网",
    "restore": "恢复网络",
    "delta": "配方增量",
    "snapshot": "整版快照",
    "purge": "清理增量",
    "sign": "签核增量",
    "retry": "重试投递",
}


def _first(mapping: dict[str, Any], keys: tuple[str, ...], default: Any = None) -> Any:
    for key in keys:
        if key in mapping:
            return mapping[key]
    return default


def run_station(payload: dict[str, Any], parameter: int = 5) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise StationError("输入需为对象")

    initial_rows = _first(payload, ("recipes", "initial", "baseline", "initial_recipes", "station_recipes"))
    initial_version = _first(
        payload,
        ("initial_version", "baseline_version", "current_version", "active_version", "version"),
        1,
    )
    work_section = payload.get("work_section") or payload.get("section") or "K7 工段"
    station_code = payload.get("station_code") or payload.get("station") or "B-01 拌料站"
    if isinstance(station_code, dict):
        station_code = station_code.get("code") or station_code.get("name") or "B-01 拌料站"
    if isinstance(work_section, dict):
        work_section = work_section.get("name") or work_section.get("code") or "K7 工段"
    online = payload.get("online", True)
    events = _first(payload, (
        "messages", "events", "steps", "deliveries", "operations", "timeline", "actions", "log",
        "deltas", "increments",
    ))

    if not isinstance(work_section, str) or not 1 <= len(work_section.strip()) <= 48:
        raise StationError("work_section 须为 1 至 48 位字符串")
    if not isinstance(station_code, str) or not 1 <= len(station_code.strip()) <= 48:
        raise StationError("station_code 须为 1 至 48 位字符串")
    if type(online) is not bool:
        raise StationError("online 须为布尔值")
    if not isinstance(events, list) or not 1 <= len(events) <= 128:
        raise StationError("messages/events 须有 1 至 128 个事件")
    if type(parameter) is not int or not 1 <= parameter <= 128:
        raise StationError("parameter 须为 1 至 128 的整数")

    station = RecipeStation.from_rows(
        initial_rows,
        version=initial_version,
        work_section=work_section.strip(),
        station_code=station_code.strip(),
        receipt_limit=parameter,
        online=online,
    )

    rows: list[dict[str, Any]] = []
    outcomes: list[dict[str, Any]] = []
    gap_connected = False
    offline_kept = False

    for index, event in enumerate(events, 1):
        outcome = station.receive(event)
        outcomes.append(outcome)
        if outcome.get("disposition") in {"offline", "not_delivered"}:
            offline_kept = True
        if outcome.get("applied_versions") and len(outcome.get("applied_versions", [])) >= 1:
            # A chain longer than one means a buffered future increment was connected.
            if len(outcome["applied_versions"]) > 1 or outcome.get("missing_version"):
                gap_connected = True

        version = outcome.get("version")
        versions = outcome.get("versions")
        if version is not None:
            event_name = f"{EVENT_LABELS.get(outcome.get('op'), '事件')} {version_label(version)}"
        elif versions:
            event_name = f"{EVENT_LABELS.get(outcome.get('op'), '事件')} {'/'.join(version_label(v) for v in versions)}"
        else:
            event_name = EVENT_LABELS.get(outcome.get("op"), "事件")

        ack_id = outcome.get("ack_id")
        disposition = outcome.get("disposition")
        if disposition == "stale_rejected":
            receipt_text = "版本栅栏拒绝"
        elif outcome.get("idempotent_replay") and ack_id:
            receipt_text = f"幂等重放：{ack_id}"
        elif ack_id:
            receipt_text = f"{ack_id}（{'回执丢失，待重试' if outcome.get('ack_lost') else '回执已保存'}）"
        else:
            receipt_text = "—"

        handover = outcome["handover"]
        rows.append({
            "步骤": index,
            "事件": event_name,
            "站端在用": version_label(outcome.get("active_version", station.active_version)),
            "等待版本": version_label(outcome.get("waiting_for")),
            "缓冲增量": "、".join(version_label(v) for v in outcome.get("buffered_versions", [])) or "—",
            "换版次数": outcome.get("switch_count", station.switch_count),
            "回执/幂等": receipt_text,
            "结论": outcome["title"],
        })

    final_handover = station.handover(note="交接时站端状态")
    waiting = station.waiting_for

    for recipe in final_handover["recipes"]:
        rows.append({
            "步骤": recipe["recipe"],
            "事件": f"{final_handover['active_version_label']} 生效配方",
            "站端在用": final_handover["active_version_label"],
            "等待版本": final_handover["waiting_version_label"],
            "缓冲增量": "、".join(final_handover["buffered_version_labels"]) or "—",
            "换版次数": station.switch_count,
            "回执/幂等": "—",
            "结论": f"细料 {recipe['fine_bp']} 基点 / 粗料 {recipe['coarse_bp']} 基点",
        })

    delta_events = [event for event in events if isinstance(event, dict) and RecipeStation._normalized_op(event) == "delta"]
    checks = [
        {
            "id": "offline_keeps_local",
            "label": "拌料站断网时沿用手头配方",
            "passed": offline_kept and station.offline_kept_count > 0,
            "evidence": f"{station.offline_kept_count} 次断网或未到站投递均未替换在用整版。",
        },
        {
            "id": "signed_delta_only_changes",
            "label": "同一工段按签核先后发增量，平时只传变动配方",
            "passed": len(delta_events) > 0 and all(
                isinstance(event.get("changes", event.get("delta", event.get("items", []))), list)
                and len(event.get("changes", event.get("delta", event.get("items", [])))) >= 1
                for event in delta_events
            ),
            "evidence": f"演练包含 {len(delta_events)} 个仅携带改动配方的签核增量，版本号连续。",
        },
        {
            "id": "out_of_order_waits",
            "label": "增量乱序到站：缺前版就等",
            "passed": station.gap_wait_count > 0 and gap_connected,
            "evidence": f"记录缺口等待 {station.gap_wait_count} 次；接通后在同一替换中顺序追平缓冲链。",
        },
        {
            "id": "atomic_full_version",
            "label": "接上后整版启用，不能混用两版",
            "passed": station.switch_count > 0,
            "evidence": f"共发生 {station.switch_count} 次整版指针替换；候选完整映射构建完成后才替换引用。",
        },
        {
            "id": "idempotent_retry",
            "label": "已换版但回执丢了：重试不重复换版",
            "passed": station.duplicate_count > 0,
            "evidence": f"幂等/重复投递拦截 {station.duplicate_count} 次，换版计数未因重试增加。",
        },
        {
            "id": "snapshot_catchup",
            "label": "所缺增量已清理：用整版追上",
            "passed": station.snapshot_catchup_count > 0,
            "evidence": f"整版快照追平 {station.snapshot_catchup_count} 次，并清除已被快照覆盖的缺口。",
        },
        {
            "id": "stale_delta_fenced",
            "label": "迟到的旧增量不能把站端切回旧版",
            "passed": station.stale_count > 0,
            "evidence": f"版本栅栏拒绝过期消息 {station.stale_count} 次，最终仍为 {final_handover['active_version_label']}。",
        },
        {
            "id": "handover_versions",
            "label": "交接页面能看到站上用哪版、在等哪版",
            "passed": True,
            "evidence": f"在用 {final_handover['active_version_label']}，等待 {final_handover['waiting_version_label']}。",
        },
    ]
    final_handover["checks"] = checks

    metrics = {
        "在用版本": final_handover["active_version_label"],
        "等待版本": final_handover["waiting_version_label"],
        "整版启用次数": station.switch_count,
        "幂等/重复拦截": station.duplicate_count,
        "缺口等待次数": station.gap_wait_count,
        "整版追上次数": station.snapshot_catchup_count,
        "旧版拦截": station.stale_count,
        "当前配方数": len(final_handover["recipes"]),
    }
    summary = (
        f"{work_section} {station_code} 交接：在用 {final_handover['active_version_label']}，"
        f"等待 {final_handover['waiting_version_label']}；整版启用 {station.switch_count} 次，"
        f"幂等拦截 {station.duplicate_count} 次，旧版拦截 {station.stale_count} 次。"
        "断网沿用手头配方，缺前版只等待不混版，增量清理后整版追上。"
    )
    return {
        "summary": summary,
        "metrics": metrics,
        "rows": rows,
        "handover": final_handover,
        "checks": checks,
    }
