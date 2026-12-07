import { signOut } from "./common.js";
import { h } from "./dom.js";
import { t } from "./i18n.js";
import { can, isAdmin, state } from "./state.js";

// Ek hi navigation shell dashboard aur admin/knowledge-base screens ke liye.
// Purana top-grid menu aur dashboard sidebar dono yahi use karte hain.
export const ICONS = {
  dashboard: ["M4 4h7v7H4Z", "M13 4h7v4h-7Z", "M13 10h7v10h-7Z", "M4 13h7v7H4Z"],
  how: ["M4 6h10", "M4 12h8", "M4 18h6", "M15 15l3 3 4-5"],
  chat: ["M21 11.5a8.4 8.4 0 0 1-9 8.5 9.6 9.6 0 0 1-3-.5L4 21l1.4-4.1A8.5 8.5 0 1 1 21 11.5Z"],
  kb: ["M4 5.5A2.5 2.5 0 0 1 6.5 3H20v18H6.5A2.5 2.5 0 0 1 4 18.5Z", "M4 18.5A2.5 2.5 0 0 1 6.5 16H20", "M9 7h7"],
  embed: ["M8 8l-4 4 4 4", "M16 8l4 4-4 4", "M13.5 5l-3 14"],
  profile: ["M20 21a8 8 0 0 0-16 0", "M12 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8Z"],
  audit: ["M9 4h6l1 3h4v14H4V7h4Z", "M9 12h6", "M9 16h6"],
  search: ["M11 17a6 6 0 1 0 0-12 6 6 0 0 0 0 12Z", "M20 20l-4.3-4.3"],
  doc: ["M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8Z", "M14 3v5h5", "M9 13h6", "M9 17h4"],
  upload: ["M12 15V4", "M8 8l4-4 4 4", "M5 15v3a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-3"],
  ocr: ["M8 3H5a2 2 0 0 0-2 2v3", "M16 3h3a2 2 0 0 1 2 2v3", "M8 21H5a2 2 0 0 1-2-2v-3", "M16 21h3a2 2 0 0 0 2-2v-3", "M8 9h8", "M8 12h5", "M8 15h7"],
  layers: ["M12 3 3 8l9 5 9-5-9-5Z", "M3 12.5l9 5 9-5", "M3 17l9 5 9-5"],
  shield: ["M12 3l8 3v6c0 5-3.4 8.2-8 9-4.6-.8-8-4-8-9V6Z", "M9 12l2 2 4-4"],
  scales: ["M12 4v16", "M8 20h8", "M12 7l-5 3h10l-5-3Z", "M3 10h18", "M6 10l-3 6h6l-3-6Z", "M18 10l-3 6h6l-3-6Z"],
  calendar: ["M8 2v4", "M16 2v4", "M3 10h18", "M5 4h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2Z"],
  logout: ["M15 12H4", "M8 8l-4 4 4 4", "M14 4h4a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-4"],
};

export function icon(paths, size = 18) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("width", size);
  svg.setAttribute("height", size);
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "1.7");
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");
  svg.setAttribute("aria-hidden", "true");
  for (const d of paths) {
    const path = document.createElementNS(ns, "path");
    path.setAttribute("d", d);
    svg.append(path);
  }
  return svg;
}

export function sideItem(label, iconKey, tag) {
  const parts = [icon(ICONS[iconKey], 16), h("span", { class: "dash-link-label" }, label)];
  if (tag) parts.push(h("span", { class: "dash-link-tag" + (tag === "BYOK" ? " is-byok" : "") }, tag));
  return parts;
}

export function groupHead(label, tag) {
  return h("div", { class: "dash-group-head" },
    h("span", { class: "dash-group-label" }, label),
    tag ? h("span", { class: "dash-group-tag" }, tag) : null);
}

function isActive(href, path) {
  const target = href.replace(/^#/, "");
  if (target === "/admin") return path === "/admin";
  if (target === "/kb") return path === "/kb" || /^\/kb\/\d+$/.test(path);
  return path === target || path.startsWith(target + "/");
}

function navLink(href, key, iconKey, path) {
  const active = isActive(href, path);
  const props = { class: "dash-link" + (active ? " active" : ""), href };
  if (active) props["aria-current"] = "page";
  return h(active ? "span" : "a", props, sideItem(t(key), iconKey));
}

function navAction(key, iconKey, onClick, tag) {
  const btn = h("button", { class: "dash-link", type: "button" }, sideItem(t(key), iconKey, tag));
  btn.addEventListener("click", () => onClick(btn));
  return btn;
}

function adminItems(path) {
  const items = [];
  if (isAdmin()) items.push(navLink("#/admin", "nav_admin", "dashboard", path));
  // Apna User Detail har login user ke paas rehta hai (zero-permission role bhi).
  items.push(navLink("#/admin/users", "nav_user_detail", "profile", path));
  if (isAdmin() && can("users", "view")) {
    items.push(navLink("#/admin/user-directory", "nav_user_directory", "shield", path));
  }
  if (can("roles_permissions", "view")) {
    items.push(navLink("#/admin/roles", "nav_role_management", "doc", path));
    items.push(navLink("#/admin/permissions", "nav_roles_perms", "doc", path));
    items.push(navLink("#/admin/permission-list", "nav_perm_list", "doc", path));
  }
  if (can("login_logs", "view")) items.push(navLink("#/admin/logs", "nav_logs", "audit", path));
  if (can("roles_permissions", "view")) items.push(navLink("#/admin/revisions", "nav_revision", "audit", path));
  if (state.user && state.user.role === "super_admin") {
    items.push(navLink("#/super-admin", "nav_super", "shield", path));
  }
  return items;
}

export function portalSidebar(path, opts = {}) {
  const overview = [groupHead(t("dash_side_overview")), navLink("#/dashboard", "dash_nav_dashboard", "dashboard", path)];
  if (opts.onHow) overview.push(navAction("dash_nav_how", "how", opts.onHow));
  if (can("knowledge_base", "view")) overview.push(navLink("#/kb-chat", "dash_nav_chat", "chat", path));

  const ai = [];
  if (can("knowledge_base", "view")) {
    ai.push(opts.onKb ? navAction("dash_nav_kb", "kb", opts.onKb) : navLink("#/kb", "dash_nav_kb", "kb", path));
  }
  if (opts.onEmbed) ai.push(navAction("dash_nav_embed", "embed", opts.onEmbed));

  const legal = [];
  if (can("requests", "create")) legal.push(navLink("#/new", "nav_new", "doc", path));
  legal.push(navLink("#/legal", "nav_legal", "scales", path));
  legal.push(navLink("#/scam", "nav_scam", "shield", path));
  legal.push(navLink("#/notifications", "nav_notifications", "audit", path));
  legal.push(navLink("#/lawyer", "nav_lawyer", "profile", path));

  const workspace = [
    opts.onProfile
      ? navAction("dash_nav_profile", "profile", opts.onProfile, "BYOK")
      : navLink("#/settings", "dash_nav_profile", "profile", "BYOK"),
  ];
  const logout = h("button", { class: "dash-link dash-logout", type: "button" }, sideItem(t("btn_logout"), "logout"));
  logout.addEventListener("click", () => signOut());
  workspace.push(logout);

  const admin = adminItems(path);
  const groups = [
    h("div", { class: "dash-group" }, overview),
    h("div", { class: "dash-group" }, groupHead(t("dash_side_legal")), legal),
    ai.length ? h("div", { class: "dash-group" }, groupHead(t("dash_side_ai"), t("dash_side_links")), ai) : null,
    h("div", { class: "dash-group" }, groupHead(t("dash_side_workspace"), t("dash_side_links")), workspace),
    admin.length ? h("div", { class: "dash-group" }, groupHead(t("dash_side_admin")), admin) : null,
  ];

  const menuBtn = h("button", {
    class: "dash-side-toggle", type: "button", "aria-expanded": "true",
    "aria-controls": "dash-side-nav", "aria-label": t("dash_menu"),
  }, h("span", {}, t("dash_menu")), h("span", { class: "dash-menu-chev", "aria-hidden": "true" }, "\u25be"));

  const side = h("aside", { class: "dash-side", "aria-label": t("dash_nav_dashboard") },
    h("div", { class: "dash-side-brand" },
      h("span", { class: "dash-logo-wrap", "aria-hidden": "true" }, icon(ICONS.scales, 26)),
      h("div", { class: "dash-brand-text" },
        h("span", { class: "dash-brand-name" }, "INSAF DASTAK"),
        h("span", { class: "dash-brand-sub", lang: "ur", dir: "rtl" }, "وفاقی و صوبائی قانونی معاونت")),
      menuBtn),
    opts.search || null,
    h("div", { class: "dash-side-nav", id: "dash-side-nav" }, groups),
    opts.footer || null);

  if (window.matchMedia("(max-width: 1100px)").matches) {
    side.classList.add("collapsed");
    menuBtn.setAttribute("aria-expanded", "false");
  }
  menuBtn.addEventListener("click", () => {
    const collapsed = side.classList.toggle("collapsed");
    menuBtn.setAttribute("aria-expanded", String(!collapsed));
  });
  return side;
}

// Dashboard ke ilawa admin/knowledge-base screens bhi isi shell mein dikhte hain.
export function portalFrame(path, content, opts = {}) {
  return h("section", { class: "dash-layout" },
    portalSidebar(path, opts),
    h("div", { class: "dash-main" }, content));
}

export function usesPortal(path) {
  return /^\/dashboard$/.test(path) || /^\/admin(\/.*)?$/.test(path) || /^\/super-admin$/.test(path)
    || /^\/kb$/.test(path) || /^\/kb\/\d+$/.test(path) || /^\/kb-chat(\/\d+)?$/.test(path)
    || /^\/settings$/.test(path);
}
