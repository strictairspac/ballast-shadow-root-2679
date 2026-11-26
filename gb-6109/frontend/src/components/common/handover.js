import { el } from "../../utils/dom.js";

function fact(label, value, testid) {
  return el("div", {}, el("dt", {}, label), el("dd", testid ? {"data-testid": testid} : {}, value));
}

export function handoverPanel(handover) {
  if (!handover) return null;

  const buffered = handover.buffered_version_labels?.length
    ? handover.buffered_version_labels.join("、")
    : "无";
  const waitingHint = handover.waiting_for
    ? `缺少该前版；已缓存更高版本：${buffered}`
    : "当前没有版本缺口";

  const checks = Array.isArray(handover.checks) ? handover.checks : [];

  return el("section", {
    class: "panel handover-panel",
    "data-testid": "station-handover",
    "aria-label": "拌料站交接版本状态",
  },
    el("div", {class: "handover-head"},
      el("div", {},
        el("p", {class: "overline"}, `${handover.work_section || "工段"} · ${handover.station_code || "拌料站"}`),
        el("h2", {}, "交接时站上版本"),
        el("p", {class: "handover-summary", "data-testid": "handover-version-summary"},
          `交接结论：站上使用 ${handover.active_version_label || "—"}；` +
          (handover.waiting_for ? `当前等待 ${handover.waiting_version_label}。` : "当前没有等待的缺口版本。"))),
      el("span", {class: `handover-state state-${handover.status}`, "data-testid": "station-status"},
        handover.status_label || "交接状态")),
    el("dl", {class: "handover-versions"},
      el("div", {class: "version-card active"},
        el("dt", {}, "站上在用版本（用哪版）"),
        el("dd", {
          "data-testid": "station-active-version",
          "data-version": handover.active_version ?? "",
        }, handover.active_version_label || "—"),
        el("p", {}, "完整配方映射；断网、乱序和重试期间保持可用。")),
      el("div", {class: "version-card waiting"},
        el("dt", {}, "站上等待版本（在等哪版）"),
        el("dd", {
          "data-testid": "station-waiting-version",
          "data-version": handover.waiting_for ?? "",
        }, handover.waiting_version_label || "—"),
        el("p", {"data-testid": "station-waiting-hint"}, waitingHint))),
    el("dl", {class: "handover-facts metrics"},
      fact("缓冲中的更高增量", buffered, "station-buffered"),
      fact("整版启用次数", handover.switch_count ?? 0, "station-switch-count"),
      fact("幂等/重复拦截", handover.duplicate_count ?? 0, "station-duplicate-count"),
      fact("旧版拦截", handover.stale_count ?? 0, "station-stale-count"),
      fact("整版追上次数", handover.snapshot_catchup_count ?? 0, "station-snapshot-count"),
      fact("当前配方数", handover.recipe_count ?? (handover.recipes?.length || 0))),
    checks.length ? el("div", {class: "handover-checks", "data-testid": "handover-checks"},
      el("h3", {}, "交接规则核对"),
      el("ul", {}, checks.map(check => el("li", {
        class: check.passed ? "check-pass" : "check-skip",
        "data-testid": "handover-check",
        "data-check": check.id,
        "data-passed": check.passed ? "true" : "false",
      },
        el("span", {class: "check-mark", "aria-hidden": "true"}, check.passed ? "✓" : "○"),
        el("div", {}, el("strong", {}, check.label), el("p", {}, check.evidence)))))) : null);
}
