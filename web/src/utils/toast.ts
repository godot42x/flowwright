export function showToast(message: string, tone: "success" | "error" = "success"): void {
  const stack = document.getElementById("toast-stack");
  if (!stack) return;
  const node = document.createElement("div");
  node.className = `toast${tone === "error" ? " error" : ""}`;
  node.textContent = message;
  node.setAttribute("role", tone === "error" ? "alert" : "status");
  stack.append(node);
  window.setTimeout(() => node.remove(), 7000);
}
