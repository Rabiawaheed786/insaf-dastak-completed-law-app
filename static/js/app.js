import { api } from "./api.js";
import { signOut } from "./common.js";
import { applyStatic, getLang, initI18n, setLang, t } from "./i18n.js";
import { caseRoom } from "./case.js";
import { adminHome, auditLogsPage, coordCase, coordHome, loginLogsPage, permissionList,
         permissionMatrix, superAdminPanel, usersManagement } from "./staff.js";
import { lawyerCase, lawyerHome } from "./lawyer.js";
import { can, isAdmin, moduleOn, state } from "./state.js";
import { dashboard, newRequest, notifications, requestDetail, settings } from "./user.js";
import { legalHelp } from "./legal.js";
import { kbChat } from "./kb.js";
import { scamHelp } from "./scam.js";
import * as views from "./views.js";

const main = document.getElementById("main"), nav = document.getElementById("nav");
// [pattern, view, login zaroori?, roles (khali = sab), permission [module, action], module key]
const ROUTES = [
  [/^\/?$/, views.home], [/^\/login$/, views.login], [/^\/signup$/, views.signup], [/^\/2fa$/, views.twoFactor], [/^\/emergency$/, views.emergency],
  [/^\/dashboard$/, dashboard, true], [/^\/new$/, newRequest, true, null, ["requests", "create"]],
  [/^\/request\/(\d+)$/, requestDetail, true],
  [/^\/notifications$/, notifications, true], [/^\/settings$/, settings, true], [/^\/case\/([A-Za-z0-9-]+)$/, caseRoom, true],
  [/^\/legal$/, legalHelp, true], [/^\/scam$/, scamHelp, true],
  [/^\/kb-chat$/, kbChat, true, null, ["knowledge_base", "view"]],
  [/^\/kb-chat\/(\d+)$/, kbChat, true, null, ["knowledge_base", "view"]],
  [/^\/lawyer$/, lawyerHome, true], [/^\/lawyer-case\/([A-Za-z0-9-]+)$/, lawyerCase, true, ["lawyer"]],
  [/^\/coord$/, coordHome, true, ["coordinator", "admin", "super_admin"]],
  [/^\/coord-case\/([A-Za-z0-9-]+)$/, coordCase, true, ["coordinator", "admin", "super_admin"]],
  [/^\/admin$/, adminHome, true, ["admin", "super_admin"]],
  [/^\/admin\/users$/, usersManagement, true, ["admin", "super_admin"], ["users", "view"]],
  [/^\/admin\/permissions$/, permissionMatrix, true, ["admin", "super_admin"], ["roles_permissions", "view"], "roles_permissions"],
  [/^\/admin\/permission-list$/, permissionList, true, ["admin", "super_admin"], ["roles_permissions", "view"], "roles_permissions"],
  [/^\/admin\/login-logs$/, loginLogsPage, true, ["admin", "super_admin"], null, "login_logs"],
  [/^\/admin\/audit$/, auditLogsPage, true, ["admin", "super_admin"], ["users", "view"]],
  [/^\/super-admin$/, superAdminPanel, true, ["super_admin"]],
];

function backTarget(path) {
  if (["/", "/login", "/signup", "/2fa", "/dashboard", "/legal", "/scam", "/emergency"].includes(path)) return null;
  if (path.startsWith("/lawyer-case/")) return "#/lawyer";
  if (path.startsWith("/coord-case/")) return "#/coord";
  return "#/dashboard";
}

function backBar(href) {
  const a = document.createElement("a");
  a.href = href;
  a.className = "back-link page-back";
  a.textContent = t("nav_back");
  return a;
}

function renderNav(path) {
  const u = state.user;
  if (!u) { nav.replaceChildren(); return; }
  const items = [["#/dashboard", "nav_home"]];
  if (can("requests", "create")) items.push(["#/new", "nav_new"]);
  items.push(["#/legal", "nav_legal"]);
  if (can("knowledge_base", "view")) items.push(["#/kb-chat", "nav_kb"]);
  items.push(["#/scam", "nav_scam"], ["#/notifications", "nav_notifications"], ["#/settings", "nav_settings"], ["#/lawyer", "nav_lawyer"]);
  if (["coordinator", "admin", "super_admin"].includes(u.role)) items.push(["#/coord", "nav_coord"]);
  if (isAdmin()) items.push(["#/admin", "nav_admin"]);
  if (isAdmin() && can("users", "view")) items.push(["#/admin/users", "nav_users"]);
  if (isAdmin() && can("roles_permissions", "view")) items.push(["#/admin/permissions", "nav_roles_perms"]);
  if (isAdmin() && can("roles_permissions", "view")) items.push(["#/admin/permission-list", "nav_perm_list"]);
  if (isAdmin() && moduleOn("login_logs")) items.push(["#/admin/login-logs", "nav_login_logs"]);
  if (isAdmin() && can("users", "view")) items.push(["#/admin/audit", "nav_audit"]);
  const links = items.map(([href, key]) => {
    const a = document.createElement("a");
    a.href = href; a.textContent = t(key);
    if (path && href === "#" + path) a.setAttribute("aria-current", "page");
    return a;
  });
  const out = document.createElement("a");
  out.href = "#/"; out.textContent = t("btn_logout");
  out.className = "nav-logout";
  out.addEventListener("click", (e) => { e.preventDefault(); signOut(); });
  nav.replaceChildren(...links, out);
}

async function render() {
  clearInterval(state.timer);
  const path = location.hash.replace(/^#/, "");
  const aiMode = path === "/legal";
  document.body.classList.toggle("ai-mode", aiMode);
  document.body.classList.toggle("dash-mode", path === "/dashboard");
  if (state.user && (path === "/login" || path === "/signup")) { location.replace("#/dashboard"); return; }
  for (const [rx, view, needLogin, roles, permission, module] of ROUTES) {
    const m = path.match(rx);
    if (!m) continue;
    if (needLogin && !state.user) {
      document.body.classList.remove("ai-mode");
      state.next = path === "/legal" ? "#/legal" : null;
      location.hash = "#/login";
      return;
    }
    if (roles && !roles.includes(state.user.role)) { document.body.classList.remove("ai-mode"); location.hash = "#/dashboard"; return; }
    if ((permission && !can(permission[0], permission[1])) || (module && !moduleOn(module))) {
      document.body.classList.remove("ai-mode");
      location.hash = "#/dashboard";
      return;
    }
    renderNav(path);
    const viewEl = await view(...m.slice(1));
    const back = backTarget(path);
    main.replaceChildren(...(back ? [backBar(back)] : []), viewEl);
    window.scrollTo(0, 0);
    return;
  }
  renderNav(path);
  main.replaceChildren(views.notFound());
}

// Screen chhupayein (quick exit): screen foran saaf, tab ka title badal, phir aam website par (history ki entry badal jati hai).
// Yeh browser ki purani history nahi mitata; yeh baat screen par bhi likhi hai.
export function quickExit() {
  clearInterval(state.timer);
  document.body.classList.remove("ai-mode", "dash-mode");
  main.replaceChildren();
  nav.replaceChildren();
  document.title = "Google";
  state.user = null;
  state.next = null;
  location.replace("https://www.google.com/");
}

function wire() {
  document.getElementById("btn-quickexit").addEventListener("click", quickExit);
  document.getElementById("btn-emergency").addEventListener("click", () => { location.hash = "#/emergency"; render(); });
  document.querySelectorAll("[data-lang]").forEach((b) => b.addEventListener("click", async () => {
    setLang(b.dataset.lang);
    if (state.user) api("PUT", "/api/auth/me/language", { language: getLang() });  // login ho to server par bhi yaad rahe
    render();
  }));
  let escapes = [];  // Escape teen baar jaldi dabane se bhi quick exit
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    const now = Date.now();
    escapes = [...escapes.filter((x) => now - x < 1200), now];
    if (escapes.length >= 3) quickExit();
  });
  window.addEventListener("hashchange", render);
}

async function boot() {
  await initI18n();
  applyStatic();
  wire();
  // Session aur enabled modules sath le aao: band module ka nav/route dono chhup jate hain.
  const [me, mods] = await Promise.all([api("GET", "/api/auth/me"), api("GET", "/api/modules")]);
  if (mods.ok && mods.data) state.modules = mods.data.modules;
  if (me.ok) { state.user = me.data; if (me.data.language !== getLang()) setLang(me.data.language); }
  await render();
}
boot();
