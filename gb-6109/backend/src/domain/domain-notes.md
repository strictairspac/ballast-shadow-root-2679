# 拌料站版本增量与交接

拌料站断网时继续使用手头完整配方。同一工段按签核版本顺序发送增量，增量通常只包含相对上一版变化的配方行。

站端维护：

- `recipes + active_version`：当前原子生效的完整配方映射和版本指针；
- `buffered`：提前到站、但缺少连续前版的更高版本增量；
- `waiting_for = active_version + 1`（存在更高缓冲时）：交接页“在等哪版”；
- `receipts`：`delivery_id -> ack`，保证 ACK 丢失后的重试幂等；
- `version_kinds`：已处理版本的内容指纹，用于无 delivery ID 时的版本去重和冲突识别；
- 版本栅栏：`version <= active_version` 的非重复旧消息一律拒绝，不能回退指针。

乱序增量不能直接套到当前版：例如当前 V1，V3 先到时只缓冲并等待 V2。V2 到达后先构造 V2 完整映射并替换，再连续应用已缓冲的 V3；每次引用替换都是完整配方集合，外部不会读到 V1/V3 行混用的映射。

如果缺少的 V5 增量已清理，而 V6 增量无法安全补链，则发送 V6 整版快照。快照原子替换完整映射、跳到 V6，并清除所有 `<= V6` 的缓冲。此后迟到的 V5 是过期消息，只返回 `stale_rejected`。

演练入口为 `src/domain/scenario.py:run`，纯状态机为 `src/domain/station.py:RecipeStation`，结果中的 `handover` 供前端「交接页面」渲染在用版本和等待版本。旧的影子分页演练仍由 `run_pager` 兼容。
