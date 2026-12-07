import { api } from "./api.js";
import { signOut } from "./common.js";
import { applyStatic, getLang, initI18n, setLang, t } from "./i18n.js";
import { caseRoom } from "./case.js";
import { adminHome, adminCase, auditLogsPage, logManagement, permissionList,
         permissionMatrix, revisionCalendarPage, revisionPage, roleManagement, superAdminPanel,
         userDetail, userDirectory } from "./staff.js";
import { lawyerCase, lawyerHome } from "./lawyer.js";
import { can, isAdmin, moduleOn, state } from "./state.js";
import { dashboard, newRequest, notifications, requestDetail, settings } from "./user.js";
import { legalHelp } from "./legal.js";
import { portalFrame, usesPortal } from "./layout.js";
import { kbChat, kbDocsPage, kbListPage } from "./kb.js";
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
  [/^\/kb$/, kbListPage, true, null, ["knowledge_base", "view"]],
  [/^\/kb\/(\d+)$/, kbDocsPage, true, null, ["knowledge_base", "view"]],
  [/^\/kb-chat$/, kbChat, true, null, ["knowledge_base", "view"]],
  [/^\/kb-chat\/(\d+)$/, kbChat, true, null, ["knowledge_base", "view"]],
  [/^\/lawyer$/, lawyerHome, true], [/^\/lawyer-case\/([A-Za-z0-9-]+)$/, lawyerCase, true, ["lawyer"]],
  [/^\/admin$/, adminHome, true, ["admin", "super_admin"]],
  [/^\/admin\/case\/([A-Za-z0-9-]+)$/, adminCase, true, ["admin", "super_admin"], ["requests", "view"]],
  [/^\/admin\/users$/, userDetail, true],
  [/^\/admin\/user-directory$/, userDirectory, true, ["admin", "super_admin"], ["users", "view"]],
  [/^\/admin\/roles$/, roleManagement, true, ["admin", "super_admin"], ["roles_permissions", "view"], "roles_permissions"],
  [/^\/admin\/permissions$/, permissionMatrix, true, ["admin", "super_admin"], ["roles_permissions", "view"], "roles_permissions"],
  [/^\/admin\/permission-list$/, permissionList, true, ["admin", "super_admin"], ["roles_permissions", "view"], "roles_permissions"],
  [/^\/admin\/logs$/, logManagement, true, ["admin", "super_admin"], ["login_logs", "view"], "login_logs"],
  [/^\/admin\/revisions$/, revisionPage, true, ["admin", "super_admin"], ["roles_permissions", "view"], "roles_permissions"],
  [/^\/admin\/revisions\/calendar$/, revisionCalendarPage, true, ["admin", "super_admin"], ["roles_permissions", "view"], "roles_permissions"],
  [/^\/admin\/audit$/, auditLogsPage, true, ["admin", "super_admin"], ["users", "view"]],
  [/^\/super-admin$/, superAdminPanel, true, ["super_admin"]],
];

function backTarget(path) {
  if (["/", "/login", "/signup", "/2fa", "/dashboard", "/legal", "/scam", "/emergency"].includes(path)) return null;
  if (path.startsWith("/lawyer-case/")) return "#/lawyer";
  if (path.startsWith("/kb/")) return "#/kb";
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
  if (can("knowledge_base", "view")) items.push(["#/kb", "nav_kb"], ["#/kb-chat", "nav_ai_chat"]);
  items.push(["#/scam", "nav_scam"], ["#/notifications", "nav_notifications"], ["#/settings", "nav_settings"], ["#/lawyer", "nav_lawyer"]);
  if (isAdmin()) items.push(["#/admin", "nav_admin"]);
  if (state.user.role === "super_admin") items.push(["#/super-admin", "nav_super"]);
  items.push(["#/admin/users", "nav_user_detail"]);
  if (isAdmin() && can("users", "view")) items.push(["#/admin/user-directory", "nav_user_directory"]);
  if (can("roles_permissions", "view")) items.push(["#/admin/roles", "nav_role_management"]);
  if (can("roles_permissions", "view")) items.push(["#/admin/permissions", "nav_roles_perms"]);
  if (can("roles_permissions", "view")) items.push(["#/admin/permission-list", "nav_perm_list"]);
  if (can("login_logs", "view")) items.push(["#/admin/logs", "nav_logs"]);
  if (can("roles_permissions", "view")) items.push(["#/admin/revisions", "nav_revision"]);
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
  const portal = usesPortal(path);
  document.body.classList.toggle("ai-mode", aiMode);
  document.body.classList.toggle("dash-mode", portal);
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
    // Dashboard apna shell khud banata hai; baqi admin/KB screens bhi wahi sidebar use karti hain.
    const body = portal && path !== "/dashboard" ? portalFrame(path, viewEl) : viewEl;
    const back = portal ? null : backTarget(path);
    main.replaceChildren(...(back ? [backBar(back)] : []), body);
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
  window.addEventListener("modules-changed", async () => {
    const mods = await api("GET", "/api/modules");
    if (!mods.ok) return;
    state.modules = mods.data.modules;  // nav aur route guard foran naye module set par
    renderNav(location.hash.replace(/^#/, ""));
  });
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
