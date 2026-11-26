"""版本化配方增量的站端状态机。

规则对应拌料站交接口径：

* 断网或消息未到站时，站端继续使用当前完整版本；
* 增量按签核后的版本号连续应用，缺前版时缓存后续增量并报告缺口；
* 每个版本都由完整配方映射原子替换，绝不把两版配方行混在同一生效集合中；
* ``delivery_id`` 与版本号共同保证“回执丢失后重试”不会重复换版；
* 已清理的缺口增量可用整版快照追上，旧版本消息会被版本栅栏拒绝。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .recipe import Recipe, recipe_set


VERSION_KEYS = ("version", "to_version", "new_version", "revision", "v")
BASE_KEYS = ("base_version", "from_version", "prev_version", "parent_version")
CHANGES_KEYS = ("changes", "delta", "changed_recipes", "items", "rows")
FULL_KEYS = ("recipes", "full_recipes", "full", "recipe_rows", "rows")


class StationError(ValueError):
    """输入事件无法安全地应用到配方站端。"""


def version_label(version: int | None) -> str:
    return "—" if version is None else f"V{version}"


def _first(mapping: dict[str, Any], keys: tuple[str, ...], default: Any = None) -> Any:
    for key in keys:
        if key in mapping:
            return mapping[key]
    return default


def _strict_int(value: Any, name: str, *, minimum: int = 0) -> int:
    if type(value) is not int or isinstance(value, bool) or value < minimum:
        raise StationError(f"{name} 必须是不小于 {minimum} 的整数版本号")
    return value


def _parse_version(value: Any, name: str = "version", *, minimum: int = 1) -> int:
    if isinstance(value, str):
        match = re.fullmatch(r"\s*[Vv]?(\d+)\s*", value)
        if match is None:
            raise StationError(f"{name} 版本号须为整数或 V1 形式")
        value = int(match.group(1))
    return _strict_int(value, name, minimum=minimum)


def _recipe_fingerprint(recipes: dict[str, Recipe] | list[Recipe]) -> tuple:
    if isinstance(recipes, dict):
        values = recipes.values()
    else:
        values = recipes
    return tuple(sorted((item.code, item.fine, item.coarse) for item in values))


def _changes_fingerprint(changes: list[Recipe]) -> tuple:
    return tuple(sorted((item.code, item.fine, item.coarse) for item in changes))


@dataclass
class RecipeStation:
    """单个工段拌料站的权威版本指针、缺口缓冲和幂等回执。"""

    recipes: dict[str, Recipe]
    active_version: int = 1
    work_section: str = "默认工段"
    station_code: str = "拌料站"
    online: bool = True
    receipt_limit: int = 5

    buffered: dict[int, dict[str, Any]] = field(default_factory=dict)
    receipts: dict[str, dict[str, Any]] = field(default_factory=dict)
    version_kinds: dict[tuple[str, int], tuple] = field(default_factory=dict)
    cleaned_versions: set[int] = field(default_factory=set)

    switch_count: int = 0
    duplicate_count: int = 0
    stale_count: int = 0
    gap_wait_count: int = 0
    snapshot_catchup_count: int = 0
    offline_kept_count: int = 0

    @classmethod
    def from_rows(
        cls,
        rows: list[dict[str, Any]],
        *,
        version: int = 1,
        work_section: str = "默认工段",
        station_code: str = "拌料站",
        receipt_limit: int = 5,
        online: bool = True,
    ) -> "RecipeStation":
        recipes = recipe_set(rows, "初始整版配方")
        station = cls(
            recipes={item.code: item for item in recipes},
            active_version=_parse_version(version, "initial_version", minimum=0),
            work_section=str(work_section)[:48],
            station_code=str(station_code)[:48],
            online=bool(online),
            receipt_limit=receipt_limit,
        )
        station.version_kinds[("full", station.active_version)] = _recipe_fingerprint(station.recipes)
        return station

    @property
    def waiting_for(self) -> int | None:
        """只要缓存了更高版本，就明确报告当前缺少的连续前版。"""
        if any(version > self.active_version for version in self.buffered):
            return self.active_version + 1
        return None

    @property
    def buffered_versions(self) -> list[int]:
        return sorted(version for version in self.buffered if version > self.active_version)

    def handover(self, status: str | None = None, note: str = "") -> dict[str, Any]:
        waiting = self.waiting_for
        if status is None:
            if not self.online:
                status = "offline"
            elif waiting is not None:
                status = "waiting_delta"
            else:
                status = "up_to_date"
        status_labels = {
            "offline": "断网沿用手头配方",
            "waiting_delta": "等待缺失前版增量",
            "up_to_date": "已是连续最新整版",
            "catching_up": "整版快照追平中",
        }
        return {
            "work_section": self.work_section,
            "station_code": self.station_code,
            "online": self.online,
            "status": status,
            "status_label": status_labels.get(status, status),
            "active_version": self.active_version,
            "active_version_label": version_label(self.active_version),
            "waiting_for": waiting,
            "waiting_version": waiting,
            "waiting_version_label": version_label(waiting) if waiting is not None else "无缺口",
            "buffered_versions": self.buffered_versions,
            "buffered_version_labels": [version_label(v) for v in self.buffered_versions],
            "switch_count": self.switch_count,
            "duplicate_count": self.duplicate_count,
            "stale_count": self.stale_count,
            "snapshot_catchup_count": self.snapshot_catchup_count,
            "recipe_count": len(self.recipes),
            "recipes": [
                {"recipe": item.code, "fine_bp": item.fine, "coarse_bp": item.coarse}
                for item in sorted(self.recipes.values(), key=lambda recipe: recipe.code)
            ],
            "note": note,
        }

    def receive(self, event: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(event, dict):
            raise StationError("每个事件必须是对象")
        op = self._normalized_op(event)
        delivery_id = event.get("delivery_id") or event.get("message_id") or event.get("idempotency_key")
        if delivery_id is not None:
            if not isinstance(delivery_id, str) or not 1 <= len(delivery_id) <= 64:
                raise StationError("delivery_id 须为 1 至 64 位字符串")
            if delivery_id in self.receipts:
                return self._replay_receipt(delivery_id, event, op)

        if op == "network":
            outcome = self._network(event)
        elif op in {"outage", "offline"}:
            outcome = self._set_network(False, "网络中断，站端冻结并沿用手头整版配方")
        elif op in {"restore", "online"}:
            outcome = self._set_network(True, "网络恢复，开始按签核版本顺序收取配方增量")
        elif op == "purge":
            outcome = self._purge(event)
        elif op in {"sign", "approve"}:
            outcome = self._sign(event)
        elif op == "retry":
            outcome = self._retry_without_known_id(event)
        elif op == "delta":
            outcome = self._delta(event)
        elif op == "snapshot":
            outcome = self._snapshot(event)
        else:
            raise StationError(f"不支持的事件 op：{op}")

        if delivery_id is not None and outcome.get("remember_receipt", True):
            outcome["delivery_id"] = delivery_id
            self.receipts[delivery_id] = {
                "delivery_id": delivery_id,
                "ack_id": outcome.get("ack_id"),
                "op": op,
                "version": outcome.get("version"),
                "disposition": outcome.get("disposition"),
                "title": outcome.get("title"),
                "switch_count": self.switch_count,
            }
        outcome.pop("remember_receipt", None)
        outcome["handover"] = self.handover(note=outcome.get("title", ""))
        return outcome

    def deliver(self, event: dict[str, Any]) -> dict[str, Any]:
        """Semantic alias for feeding one arrival/action event."""
        return self.receive(event)

    def apply_delta(self, version, changes, *, base_version=None, delivery_id=None, **extra):
        return self.receive({
            "op": "delta", "version": version, "base_version": base_version,
            "changes": changes, "delivery_id": delivery_id, **extra,
        })

    apply_increment = apply_delta

    def apply_snapshot(self, version, recipes, *, delivery_id=None, **extra):
        return self.receive({
            "op": "snapshot", "version": version, "recipes": recipes,
            "delivery_id": delivery_id, **extra,
        })

    @property
    def current_version(self) -> int:
        return self.active_version

    @property
    def waiting_version(self) -> int | None:
        return self.waiting_for

    @staticmethod
    def _normalized_op(event: dict[str, Any]) -> str:
        raw = event.get("op") or event.get("type") or event.get("kind") or event.get("action")
        if not isinstance(raw, str) or not raw.strip():
            if event.get("retry") is True or event.get("redelivered") is True or event.get("attempt", 1) and event.get("delivery_id") and not any(k in event for k in CHANGES_KEYS + FULL_KEYS):
                return "retry"
            if any(key in event for key in FULL_KEYS):
                return "snapshot"
            if any(key in event for key in CHANGES_KEYS) or _first(event, VERSION_KEYS) is not None:
                return "delta"
            if "online" in event or "connected" in event or "status" in event:
                return "network"
            raise StationError("事件缺少 op/type/kind，且无法根据 version/changes/recipes 推断类型")
        raw = raw.strip()
        aliases = {
            "network": {"network", "link", "network_status", "网络", "网络状态"},
            "outage": {"outage", "offline", "断网", "网络中断"},
            "restore": {"restore", "online", "recover", "联网", "恢复网络"},
            "purge": {"purge", "cleanup", "clean", "清理", "清理增量"},
            "sign": {"sign", "approve", "approval", "签核", "签署"},
            "retry": {"retry", "redeliver", "redelivery", "重试", "重投"},
            "delta": {"delta", "increment", "revision", "revise", "增量", "配方增量", "增量到站"},
            "snapshot": {"snapshot", "full_snapshot", "full", "full_set", "整版", "整版配方", "快照", "整版追上"},
        }
        for canonical, names in aliases.items():
            if raw in names or raw.lower() in {name.lower() for name in names}:
                return canonical
        return raw

    def _base_outcome(self, op: str, disposition: str, title: str, **extra: Any) -> dict[str, Any]:
        return {
            "op": op,
            "disposition": disposition,
            "title": title,
            "active_version": self.active_version,
            "waiting_for": self.waiting_for,
            "buffered_versions": self.buffered_versions,
            "switch_count": self.switch_count,
            **extra,
        }

    def _replay_receipt(self, delivery_id: str, event: dict[str, Any], op: str) -> dict[str, Any]:
        self.duplicate_count += 1
        receipt = self.receipts[delivery_id]
        outcome = self._base_outcome(
            op,
            "idempotent_replay",
            f"重试命中 {delivery_id} 的已存回执 {receipt.get('ack_id') or '—'}；不重复换版，站端仍为 {version_label(self.active_version)}",
            delivery_id=delivery_id,
            ack_id=receipt.get("ack_id"),
            version=receipt.get("version"),
            idempotent_replay=True,
            original_disposition=receipt.get("disposition"),
            duplicate_count=self.duplicate_count,
            remember_receipt=False,
        )
        outcome["handover"] = self.handover(note=outcome["title"])
        return outcome

    def _retry_without_known_id(self, event: dict[str, Any]) -> dict[str, Any]:
        target = event.get("delivery_id") or event.get("retry_of") or event.get("message_id")
        if isinstance(target, str) and target in self.receipts:
            return self._replay_receipt(target, event, "retry")
        # A retry envelope may carry the original message inline.
        nested = event.get("message") or event.get("event") or event.get("payload")
        if isinstance(nested, dict):
            nested = {**nested, "op": nested.get("op", "delta")}
            if event.get("delivery_id") and not nested.get("delivery_id"):
                nested["delivery_id"] = event["delivery_id"]
            return self.receive(nested)
        version = event.get("version")
        if version is not None:
            version = _parse_version(version, "version", minimum=1)
            if version == self.active_version:
                self.duplicate_count += 1
                return self._base_outcome(
                    "retry", "idempotent_replay",
                    f"重试的 {version_label(version)} 已生效；按版本幂等返回，不重复换版",
                    version=version, idempotent_replay=True,
                )
        raise StationError("retry 事件必须提供已处理的 delivery_id，或内联原始消息")

    def _network(self, event: dict[str, Any]) -> dict[str, Any]:
        if "online" in event:
            online = event["online"]
        elif "connected" in event:
            online = event["connected"]
        elif "status" in event:
            status = event["status"]
            online = {"online": True, "connected": True, "恢复": True,
                      "offline": False, "disconnected": False, "断网": False}.get(status)
            if online is None:
                raise StationError("network.status 仅支持 online/offline")
        else:
            raise StationError("network 事件需要 online 或 status")
        if type(online) is not bool:
            raise StationError("network.online 须为布尔值")
        return self._set_network(online, "网络恢复" if online else "网络中断")

    def _set_network(self, online: bool, prefix: str) -> dict[str, Any]:
        changed = self.online != online
        self.online = online
        if online:
            title = f"{prefix}；当前在用 {version_label(self.active_version)}，缺口 {version_label(self.waiting_for)}"
            disposition = "online"
        else:
            self.offline_kept_count += 1
            title = f"{prefix}；继续使用手头 {version_label(self.active_version)} 整版配方"
            disposition = "offline"
        return self._base_outcome("network", disposition, title, changed=changed)

    def _arrived(self, event: dict[str, Any]) -> bool:
        if "delivered" in event:
            arrived = event["delivered"]
        elif "arrived" in event:
            arrived = event["arrived"]
        elif "received" in event:
            arrived = event["received"]
        else:
            arrived = self.online
        if type(arrived) is not bool:
            raise StationError("delivered/arrived/received 须为布尔值")
        return arrived

    def _parse_version_event(self, event: dict[str, Any]) -> tuple[int, int | None]:
        version = _parse_version(_first(event, VERSION_KEYS), "version", minimum=1)
        base_raw = _first(event, BASE_KEYS)
        base = None if base_raw is None else _parse_version(base_raw, "base_version", minimum=0)
        if base is not None and base != version - 1:
            # Signed increments are consecutive. Keeping this validation makes a wrong
            # out-of-order fixture fail instead of silently constructing a mixed version.
            raise StationError(f"{version_label(version)} 的签核前版应为 V{version - 1}")
        return version, base

    def _offline_outcome(self, op: str, version: int | None, kind_label: str) -> dict[str, Any]:
        self.offline_kept_count += 1
        return self._base_outcome(
            op,
            "not_delivered",
            f"{kind_label} {version_label(version)} 因断网/未到站未改动站端；继续沿用 {version_label(self.active_version)}",
            version=version,
            arrived=False,
            remember_receipt=False,
        )

    def _delta(self, event: dict[str, Any]) -> dict[str, Any]:
        version, base = self._parse_version_event(event)
        changes_raw = _first(event, CHANGES_KEYS)
        changes = recipe_set(changes_raw, f"{version_label(version)} 增量 changes")
        change_tuple = _changes_fingerprint(changes)

        if not self._arrived(event):
            return self._offline_outcome("delta", version, "配方增量")

        ack_lost = bool(event.get("ack_lost", event.get("ack") == "lost"))
        ack_id = event.get("ack_id") or f"ACK-V{version}"

        # Version fence / idempotent redelivery.
        if version <= self.active_version:
            same_delta = self.version_kinds.get(("delta", version)) == change_tuple
            self.duplicate_count += int(same_delta or version == self.active_version)
            self.stale_count += int(not same_delta and version < self.active_version)
            if same_delta or version == self.active_version:
                title = f"{version_label(version)} 已生效；重复投递只重发回执 {ack_id}，不重复换版"
                disposition = "duplicate_version"
            else:
                title = f"迟到的旧增量 {version_label(version)} 被版本栅栏拒绝；站端保持 {version_label(self.active_version)}，不切回旧版"
                disposition = "stale_rejected"
            return self._base_outcome(
                "delta", disposition, title, version=version, ack_id=ack_id,
                ack_lost=ack_lost, idempotent_replay=True,
            )

        if version > self.active_version + 1:
            self.buffered[version] = {
                "changes": changes, "base_version": base if base is not None else version - 1,
                "fingerprint": change_tuple, "delivery_id": event.get("delivery_id"),
            }
            self.gap_wait_count += 1
            waiting = self.active_version + 1
            return self._base_outcome(
                "delta", "buffered_wait_gap",
                f"{version_label(version)} 先到站，缺少前版 {version_label(waiting)}；已缓存且继续使用 {version_label(self.active_version)}，不混用版本",
                version=version, waiting_for=waiting, buffered_versions=self.buffered_versions,
                ack_id=None,
            )

        return self._apply_delta_chain(version, changes, ack_id, ack_lost, event.get("delivery_id"))

    def _apply_delta_chain(
        self,
        version: int,
        changes: list[Recipe],
        ack_id: str,
        ack_lost: bool,
        delivery_id: str | None,
    ) -> dict[str, Any]:
        applied: list[int] = []
        trigger_version = version
        trigger_changes = changes

        # Apply the triggering next version, then drain already-connected future increments.
        pending: tuple[int, list[Recipe], tuple] | None = (
            trigger_version, trigger_changes, _changes_fingerprint(trigger_changes)
        )
        while pending is not None:
            current_version, current_changes, fingerprint = pending
            expected = self.active_version + 1
            if current_version != expected:
                raise StationError(f"增量链断裂：当前 {version_label(self.active_version)}，不能应用 {version_label(current_version)}")
            candidate = dict(self.recipes)
            for recipe in current_changes:
                candidate[recipe.code] = recipe
            # Atomic reference replacement: observers see either the old complete map or
            # the new complete map, never a map with only part of an increment.
            self.recipes = candidate
            self.active_version = current_version
            self.switch_count += 1
            applied.append(current_version)
            self.version_kinds[("delta", current_version)] = fingerprint
            self.version_kinds[("full", current_version)] = _recipe_fingerprint(self.recipes)
            self.buffered.pop(current_version, None)

            next_version = self.active_version + 1
            buffered = self.buffered.get(next_version)
            if buffered:
                pending = (next_version, list(buffered["changes"]), buffered["fingerprint"])
            else:
                pending = None

        final_version = self.active_version
        if len(applied) == 1:
            title = f"前版已接上，{version_label(version)} 整版启用；回执 {ack_id}"
        else:
            labels = "、".join(version_label(item) for item in applied)
            title = f"缺口接通后按签核顺序整版启用 {labels}；站端最终为 {version_label(final_version)}，未混用两版；回执 {ack_id}"
        if ack_lost:
            title += "；本次回执标记为丢失，等待重试命中同一回执"
        return self._base_outcome(
            "delta", "applied_full_version", title, version=trigger_version,
            applied_versions=applied, final_version=final_version,
            ack_id=ack_id, ack_lost=ack_lost, delivery_id=delivery_id,
        )

    def _snapshot(self, event: dict[str, Any]) -> dict[str, Any]:
        version, _base = self._parse_version_event(event)
        recipes = recipe_set(_first(event, FULL_KEYS), f"{version_label(version)} 整版快照")
        full = {recipe.code: recipe for recipe in recipes}
        fingerprint = _recipe_fingerprint(full)

        if not self._arrived(event):
            return self._offline_outcome("snapshot", version, "整版快照")

        ack_lost = bool(event.get("ack_lost", event.get("ack") == "lost"))
        ack_id = event.get("ack_id") or f"ACK-S{version}"

        if version < self.active_version:
            self.stale_count += 1
            return self._base_outcome(
                "snapshot", "stale_rejected",
                f"迟到的旧整版 {version_label(version)} 被版本栅栏拒绝；保持 {version_label(self.active_version)}，不回退",
                version=version, ack_id=ack_id,
            )
        if version == self.active_version:
            same = self.version_kinds.get(("full", version)) == fingerprint
            if not same:
                raise StationError(f"{version_label(version)} 已生效，但整版快照内容与当前版本不一致")
            self.duplicate_count += 1
            return self._base_outcome(
                "snapshot", "idempotent_replay",
                f"整版 {version_label(version)} 已在用；重复快照只重发回执 {ack_id}，不重复换版",
                version=version, ack_id=ack_id, idempotent_replay=True,
            )

        missing = self.waiting_for
        # Full snapshot replaces the complete recipe map and supersedes all <= version gaps.
        self.recipes = full
        self.active_version = version
        self.switch_count += 1
        self.snapshot_catchup_count += 1
        self.version_kinds[("full", version)] = fingerprint
        for old_version in list(self.buffered):
            if old_version <= version:
                self.buffered.pop(old_version, None)

        applied = [version]
        next_version = version + 1
        while next_version in self.buffered:
            buffered = self.buffered.pop(next_version)
            candidate = dict(self.recipes)
            for recipe in buffered["changes"]:
                candidate[recipe.code] = recipe
            self.recipes = candidate
            self.active_version = next_version
            self.switch_count += 1
            applied.append(next_version)
            self.version_kinds[("delta", next_version)] = buffered["fingerprint"]
            self.version_kinds[("full", next_version)] = _recipe_fingerprint(self.recipes)
            next_version += 1

        if missing is not None:
            title = f"所缺 {version_label(missing)} 增量已清理，改用 {version_label(version)} 整版追上；原子替换完整配方，不补混增量"
        else:
            title = f"整版快照 {version_label(version)} 已原子启用"
        if len(applied) > 1:
            title += f"，并连续启用 {'、'.join(version_label(v) for v in applied[1:])}"
        if ack_lost:
            title += "；回执丢失时重试同一 delivery_id 即可"
        return self._base_outcome(
            "snapshot", "snapshot_catchup", title, version=version,
            applied_versions=applied, missing_version=missing,
            ack_id=ack_id, ack_lost=ack_lost,
        )

    def _purge(self, event: dict[str, Any]) -> dict[str, Any]:
        raw_versions = event.get("versions")
        if raw_versions is None:
            raw_versions = [event.get("version")] if event.get("version") is not None else []
        if not isinstance(raw_versions, list) or not raw_versions:
            raise StationError("purge 需要 version 或非空 versions 列表")
        versions = [_parse_version(value, "purge.version", minimum=1) for value in raw_versions]
        self.cleaned_versions.update(versions)
        labels = "、".join(version_label(v) for v in versions)
        return self._base_outcome(
            "purge", "delta_cleaned",
            f"签核增量 {labels} 已按保留/清理策略删除；缺该前版时不能重传，需用更高整版追上",
            versions=versions, remember_receipt=False,
        )

    def _sign(self, event: dict[str, Any]) -> dict[str, Any]:
        raw_versions = event.get("versions")
        if raw_versions is None:
            raw_versions = [event.get("version")] if event.get("version") is not None else []
        if not isinstance(raw_versions, list) or not raw_versions:
            raise StationError("sign 需要 version 或 versions")
        versions = [_parse_version(value, "sign.version", minimum=1) for value in raw_versions]
        labels = "、".join(version_label(v) for v in versions)
        signer = event.get("signed_by") or event.get("approver") or "签发主管"
        return self._base_outcome(
            "sign", "signed_in_order",
            f"{labels} 已由 {signer} 签核；同一工段按签核版本顺序发送增量",
            versions=versions, signer=str(signer)[:48], remember_receipt=False,
        )
