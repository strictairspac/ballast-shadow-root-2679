const routes = ["overview", "cases", "runs", "handover"];

export function activeRoute() {
  const [name, id] = (location.hash.slice(1) || "overview").split("/");
  // “交接页面”是第四栏；保留 #evidence 旧链接作为同一页面的别名。
  const normalized = name === "evidence" ? "handover" : name;
  return {
    name: routes.includes(normalized) ? normalized : "overview",
    id: /^\d+$/.test(id || "") ? Number(id) : null,
  };
}

export function navigate(route) {
  location.hash = route;
}

export { routes };
