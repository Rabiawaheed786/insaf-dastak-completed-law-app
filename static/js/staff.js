import { api, errorText, idemKey } from "./api.js";
import { alertBox, apiNode, ask, chip, empty, fill, link, noticeBox, when } from "./common.js";
import { h, withLoading } from "./dom.js";
import { bad, buildForm } from "./forms.js";
import { t } from "./i18n.js";
import { ICONS, icon } from "./layout.js";
import { can, isAdmin, state } from "./state.js";

const go = (hash) => { location.hash = hash; };

// Admin/super admin management screens: super_admin, admin aur user hierarchy.
function aiConfigCard() {
  const card = h("div", { class: "card", id: "ad_ai_card" });
  const load = () => fill(card, async () => {
    const r = await api("GET", "/api/admin/ai-config");
    if (!r.ok) return [h("h2", {}, t("ad_ai_title")), alertBox(errorText(r))];
    const c = r.data, defaults = c.default_models || {};
    const saved = c.configured
      ? `${t("ad_ai_saved")}: ${c.masked_key}${c.source === "environment" ? ` (${t("ad_ai_env")})` : ""}`
      : t("ad_ai_none");
    const f = buildForm([
      { id: "provider_name", label: t("ad_ai_provider"), type: "select", value: c.provider_name,
        options: [["gemini", "Gemini"], ["openai", "OpenAI"], ["deepseek", "DeepSeek"]] },
      { id: "model_name", label: t("ad_ai_model"), value: c.model_name, hint: t("ad_ai_model_hint") },
      { id: "api_key", label: t("ad_ai_key"), type: "password", hint: saved,
        attrs: { autocomplete: "off", maxlength: 500 } },
    ], "ad_ai_save", (v) => api("PUT", "/api/admin/ai-config", {
      provider_name: v.provider_name, model_name: v.model_name, api_key: v.api_key,
    }), { onDone: load });
    const sync = () => { f.inputs.model_name.placeholder = defaults[f.inputs.provider_name.value] || ""; };
    f.inputs.provider_name.addEventListener("change", sync);
    sync();
    return [h("h2", {}, t("ad_ai_title")), h("p", { class: "hint" }, t("ad_ai_hint")), f.el];
  });
  load();
  return card;
}

export function adminCase(tn) {
  const root = h("section"), box = h("div", { class: "stack" });
  root.append(box);
  const load = () => fill(box, async () => {
    const r = await api("GET", `/api/admin/requests/${tn}`);
    if (!r.ok) return alertBox(errorText(r));
    const c = r.data, parts = [
      h("div", { class: "page-head" },
        h("span", { class: "eyebrow" }, t("co_title")),
        h("h1", {}, c.tracking_no),
        h("p", { class: "meta" }, `${c.category_label} | ${c.city}${c.province ? " | " + c.province : ""}`),
        h("div", { class: "chips" }, chip(t(`st_${c.status}`)), chip(t(`ref_${c.referral_status}`)), chip(t(`law_${c.lawyer_status}`)), c.child_review !== "not_needed" ? chip(t(`cr_${c.child_review}`), "warn") : null)),
      h("div", { class: "card detail-card" }, h("h2", {}, t("req_summary")), c.summary ? h("p", {}, c.summary) : noticeBox(t("co_no_consent")))];
    if (c.referrals.length) parts.push(h("div", { class: "card detail-card" }, h("h2", {}, t("co_referrals")), h("ul", { class: "plain" }, c.referrals.map((x) => h("li", {}, `${x.target}: ${x.status}`, x.ack_ref ? ` (${x.ack_ref})` : "", x.failed_reason ? ` - ${x.failed_reason}` : "", h("div", { class: "hint" }, when(x.at)))))));
    if (c.assignment) {
      const rv = h("button", { class: "btn secondary", type: "button" }, t("co_revoke"));
      rv.addEventListener("click", () => ask("co_revoke_confirm") && withLoading(rv, t("loading"), async () => { await api("POST", `/api/admin/assignments/${c.assignment.id}/revoke`); load(); }));
      parts.push(h("div", { class: "card detail-card" }, h("h2", {}, t("co_assignment")), h("p", {}, `${c.assignment.status} | ${t("lv_expires")}: ${when(c.assignment.expires_at)}`), rv));
    } else if (c.status !== "closed") {
      const lw = await api("GET", "/api/admin/lawyers/verified");
      const opts = lw.ok ? lw.data.lawyers.map((l) => [String(l.lawyer_id), `${l.display_name} (${l.city}) - ${l.active_cases}`]) : [];
      const f = opts.length ? buildForm([
        { id: "lawyer_id", label: t("co_lawyer"), type: "select", options: opts },
        { id: "days", label: t("co_days_valid"), type: "number", value: 3, attrs: { min: 1, max: 14 } },
      ], "co_assign_btn", (v) => api("POST", `/api/admin/requests/${tn}/assign`, { lawyer_id: Number(v.lawyer_id), expires_in_days: v.days || 3 }), { onDone: load }) : null;
      parts.push(h("div", { class: "card detail-card" }, h("h2", {}, t("co_assign")), f ? f.el : empty("co_no_lawyers")));
    }
    if (c.status !== "closed") {
      const key = idemKey();
      const rf = buildForm([
        { id: "target", label: t("co_target"), attrs: { maxlength: 120 } },
        { id: "status", label: t("co_ref_status"), type: "select", options: [["attempted", "attempted"], ["delivered", "delivered"], ["failed", "failed"]] },
        { id: "ack_ref", label: t("co_ack"), hint: t("co_ack_hint") },
        { id: "failed_reason", label: t("co_reason") },
      ], "co_ref_btn", (v) => (v.target ? api("POST", `/api/admin/requests/${tn}/referrals`, { target: v.target, status: v.status, ack_ref: v.ack_ref || null, failed_reason: v.failed_reason || null }, { "Idempotency-Key": `${key}-${v.status}-${v.target}`.slice(0, 100) }) : bad()), { onDone: load });
      parts.push(h("div", { class: "card detail-card" }, h("h2", {}, t("co_record_ref")), c.referral_consent ? null : noticeBox(t("co_no_consent")), rf.el));
    }
    parts.push(link("#/admin", t("room_back"), "btn secondary"));
    return parts;
  });
  load();
  return root;
}

function statCard(label, value, tone) {
  return h("div", { class: "metric-card " + tone },
    h("div", { class: "metric-row" }, h("strong", { class: "metric-value" }, String(value))),
    h("span", { class: "metric-label" }, label));
}

function roleLabel(role) {
  if (role === "super_admin") return t("role_super_admin");
  if (role === "user") return t("role_user");
  const key = `role_${role}`, value = t(key);
  return value === key ? role.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase()) : value;
}

function roleTone(role) {
  if (role === "super_admin") return "ok";
  if (role === "admin") return "info";
  return "neutral";
}

function userRow(u, reload, canPromote) {
  const isSuper = u.role === "super_admin";
  const self = state.user && state.user.id === u.id;
  const note = h("p", { class: "hint sa-row-note" });
  const btn = canPromote ? h("button", { class: "btn small " + (isSuper ? "secondary" : ""), type: "button",
    disabled: self && isSuper }, isSuper ? t("sa_demote") : t("sa_promote")) : null;
  if (btn) btn.addEventListener("click", () => withLoading(btn, t("loading"), async () => {
    const r = await api("PATCH", `/api/admin/users/${u.id}/role`, { role: isSuper ? "user" : "super_admin" });
    if (!r.ok) { note.textContent = errorText(r); return; }
    reload();
  }));
  return h("tr", {},
    h("td", {}, u.display_name || "-", self ? h("span", { class: "sa-you" }, ` (${t("sa_you")})`) : null),
    h("td", {}, u.email),
    h("td", {}, chip(roleLabel(u.role), isSuper ? "ok" : "neutral")),
    h("td", {}, chip(u.status === "locked" ? t("sa_locked") : t("sa_active"), u.status === "locked" ? "warn" : "ok")),
    canPromote ? h("td", {}, h("div", { class: "sa-row-action" }, btn, note)) : null);
}

function usersCard(users, reload, canPromote) {
  const head = [t("sa_name"), t("sa_email"), t("sa_role"), t("sa_status")];
  if (canPromote) head.push(t("sa_actions"));
  return h("div", { class: "card sa-users-card" },
    h("div", { class: "card-head" }, h("h2", {}, t("sa_users"))),
    h("div", { class: "sa-table-wrap" },
      h("table", { class: "sa-table" },
        h("thead", {}, h("tr", {}, head.map((x) => h("th", {}, x)))),
        h("tbody", {}, users.map((u) => userRow(u, reload, canPromote))))));
}

function roleUsersCard(users, roles, editable, reload) {
  const options = roles.filter((r) => r.status === "active").map((r) => [r.role, roleLabel(r.role)]);
  const rows = users.map((u) => {
    const isSuper = u.role === "super_admin";
    const self = state.user && state.user.id === u.id;
    const note = h("p", { class: "hint sa-row-note" });
    const select = h("select", { class: "sa-role-select", "aria-label": t("sa_assign_role") },
      options.map(([value, label]) => h("option", { value }, label)));
    select.value = u.role;
    const save = h("button", { class: "btn small", type: "button", disabled: true }, t("perm_save"));
    const del = h("button", { class: "btn small secondary", type: "button" }, t("sa_delete"));
    const locked = !editable || self || (isSuper && (!state.user || state.user.role !== "super_admin"));
    select.disabled = locked;
    del.disabled = locked;
    select.addEventListener("change", () => {
      save.disabled = select.value === u.role;
      note.textContent = "";
    });
    save.addEventListener("click", () => withLoading(save, t("loading"), async () => {
      const r = await api("PATCH", `/api/admin/users/${u.id}/role`, { role: select.value });
      if (!r.ok) { note.textContent = errorText(r); return; }
      reload();
    }));
    del.addEventListener("click", async () => {
      if (!ask("sa_delete_confirm")) return;
      const r = await withLoading(del, t("loading"), () => api("DELETE", `/api/admin/users/${u.id}`));
      if (!r) return;
      if (!r.ok) { note.textContent = errorText(r); return; }
      reload();
    });
    return h("tr", {},
      h("td", {},
        h("div", { class: "sa-user-cell" },
          h("strong", {}, u.display_name || u.email),
          h("span", { class: "hint" }, `ID #${u.id}`)),
        self ? h("span", { class: "sa-you" }, t("sa_you")) : null),
      h("td", {}, chip(roleLabel(u.role), roleTone(u.role))),
      h("td", {}, select),
      h("td", {}, h("div", { class: "sa-row-action" }, save, del), note));
  });
  return h("div", { class: "card" },
    h("div", { class: "card-head" }, h("h2", {}, t("sa_system_users")), chip(String(users.length), "neutral")),
    h("div", { class: "sa-table-wrap" },
      h("table", { class: "sa-table" },
        h("thead", {}, h("tr", {}, [t("sa_user"), t("sa_role"), t("sa_assign_role"), t("sa_actions")]
          .map((x) => h("th", {}, x)))),
        h("tbody", {}, rows))));
}

// User Detail: sirf apna profile aur apni 2FA. Har login user (zero-permission role bhi) yeh dekh sakta hai.
export function userDetail() {
  const u = state.user;
  const root = h("section", {},
    h("div", { class: "page-head" },
      h("span", { class: "eyebrow" }, t("nav_user_detail")),
      h("h1", {}, t("nav_user_detail")),
      h("p", { class: "meta" }, t("ud_lead"))));
  const profile = buildForm([
    { id: "display_name", label: t("prof_display"), value: u.display_name || "",
      attrs: { maxlength: 80, autocomplete: "name" } },
    { id: "email", label: t("prof_email"), type: "email", value: u.email,
      attrs: { autocomplete: "email" } },
  ], "prof_update", (v) => api("PUT", "/api/auth/me", {
    display_name: v.display_name, email: v.email,
  }), { onDone: (r) => { state.user = r.data; } });
  const profileCard = h("div", { class: "card" },
    h("div", { class: "card-head" },
      h("h2", {}, t("prof_title")), chip(roleLabel(u.role), roleTone(u.role))),
    profile.el);

  const twofa = h("div", { class: "card" });
  const loadTwofa = () => fill(twofa, async () => {
    const r = await api("GET", "/api/auth/2fa/status");
    if (!r.ok) return [h("h2", {}, t("ud_2fa")), alertBox(errorText(r))];
    if (!r.data.enabled) {
      const setupBtn = h("button", { class: "btn", type: "button" }, t("ud_2fa_setup"));
      const note = h("div");
      setupBtn.addEventListener("click", () => withLoading(setupBtn, t("loading"), async () => {
        const res = await api("POST", "/api/auth/2fa/setup");
        if (!res.ok) { note.replaceChildren(alertBox(errorText(res))); return; }
        state.pending = res.data;
        go("#/2fa");
      }));
      return [h("div", { class: "card-head" },
        h("h2", {}, t("ud_2fa")), chip(t("ud_2fa_off"), "warn")),
        h("p", { class: "hint" }, t("ud_2fa_setup_hint")),
        h("div", { class: "row" }, setupBtn), note];
    }
    const reset = buildForm([
      { id: "password", label: t("ud_2fa_password"), type: "password",
        hint: t("ud_2fa_reset_hint"), attrs: { autocomplete: "current-password" } },
    ], "ud_2fa_reset", (v) => (v.password && ask("ud_2fa_reset_confirm")
      ? api("POST", "/api/auth/2fa/reset", { password: v.password }) : bad()),
    { reset: true, onDone: (res) => { state.pending = res.data; go("#/2fa"); } });
    return [h("div", { class: "card-head" },
      h("h2", {}, t("ud_2fa")), chip(t("ud_2fa_on"), "ok")),
      h("p", { class: "hint" }, `${t("ud_2fa_remaining")}: ${r.data.remaining_codes}`),
      reset.el];
  });
  loadTwofa();
  root.append(profileCard, twofa);
  return root;
}

// User Directory: privileged users list; yahan kisi bhi user (naye signup samet) ka role badla jata hai.
export function userDirectory() {
  const editable = can("users", "edit");
  const root = h("section", {},
    h("div", { class: "page-head" },
      h("span", { class: "eyebrow" }, t("nav_user_directory")),
      h("h1", {}, t("nav_user_directory")),
      h("p", { class: "meta" }, t("sa_roles_lead"))));
  const stats = h("div", { class: "sa-stats two" });
  const host = h("div");
  root.append(stats, host);
  const load = () => fill(host, async () => {
    const [users, roles] = await Promise.all([
      api("GET", "/api/admin/users"), api("GET", "/api/admin/roles"),
    ]);
    if (!users.ok) { stats.replaceChildren(); return [alertBox(errorText(users))]; }
    if (!roles.ok) { stats.replaceChildren(); return [alertBox(errorText(roles))]; }
    stats.replaceChildren(
      statCard(t("sa_total_users"), users.data.stats.users, "tone-1"),
      statCard(t("sa_available_roles"), roles.data.stats.roles, "tone-2"));
    return roleUsersCard(users.data.users, roles.data.roles, editable, load);
  });
  load();
  return root;
}

const MODULE_LABELS = {
  dashboard: "mod_dashboard", documents: "mod_documents", rag_chat: "mod_rag_chat",
  users: "mod_users", roles_permissions: "mod_roles_permissions",
  knowledge_base: "mod_knowledge_base", requests: "mod_requests",
  user_detail: "mod_user_detail", role_management: "mod_role_management",
  permission_matrix: "mod_permission_matrix", chatbot: "mod_chatbot",
  database: "mod_database", audit_logs: "mod_audit_logs", login_logs: "mod_login_logs",
};

const FLAG_LABELS = {
  can_view: "perm_view", can_create: "perm_insert", can_edit: "perm_edit", can_delete: "perm_delete",
};

function roleRank(role) {
  if (role === "user") return 0;
  if (role === "admin") return 1;
  if (role === "manager") return 2;
  if (role === "super_admin") return 99;
  return 50;
}

const BUILTIN_ROLES = ["user", "admin", "super_admin"];

function svgIcon(paths, size = 16) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("width", size);
  svg.setAttribute("height", size);
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "2");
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

const PENCIL_ICON = ["M12 20h9", "M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"];
const TRASH_ICON = ["M3 6h18", "M8 6V4a1 1 0 0 1 1-1h6a1 1 0 0 1 1 1v2",
                    "M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6", "M10 11v6", "M14 11v6"];

export function roleManagement() {
  const isSuper = state.user && state.user.role === "super_admin";
  const addBtn = isSuper ? h("button", { class: "btn small", type: "button", "aria-expanded": "false" }, t("rm_add")) : null;
  const root = h("section", {},
    h("div", { class: "page-head page-head-row" },
      h("div", {},
        h("span", { class: "eyebrow" }, t("nav_role_management")),
        h("h1", {}, t("rm_title")),
        h("p", { class: "meta" }, t("rm_lead"))),
      addBtn ? h("div", { class: "row" }, addBtn) : null));
  const createHost = h("div");
  const editor = h("div");
  const host = h("div");
  createHost.hidden = true;
  editor.hidden = true;
  root.append(createHost, editor, host);

  const closeEditor = () => { editor.hidden = true; editor.replaceChildren(); };
  const openEditor = (r) => {
    const builtin = BUILTIN_ROLES.includes(r.role);
    const f = buildForm([
      { id: "role", label: t("rm_role"), value: r.role, hint: builtin ? t("rm_builtin_locked") : t("sa_role_hint"),
        attrs: builtin ? { disabled: true } : { maxlength: 32 } },
      { id: "status", label: t("rm_status"), type: "select", value: r.status,
        options: [["active", t("rm_active")], ["inactive", t("rm_inactive")]] },
    ], "rm_update", (v) => api("PATCH", `/api/admin/roles/${r.id}`, {
      role: builtin ? undefined : v.role, status: v.status,
    }), { onDone: () => { closeEditor(); load(); } });
    editor.hidden = false;
    editor.replaceChildren(h("div", { class: "card" },
      h("div", { class: "card-head" }, h("h2", {}, t("rm_edit")), chip(roleLabel(r.role), roleTone(r.role))),
      f.el));
    editor.scrollIntoView({ behavior: "smooth", block: "nearest" });
  };

  const load = () => fill(host, async () => {
    const r = await api("GET", "/api/admin/roles");
    if (!r.ok) return alertBox(errorText(r));
    return rolesCard(r.data.roles, isSuper, load, openEditor);
  });

  if (addBtn) {
    addBtn.addEventListener("click", () => {
      const show = createHost.hidden;
      createHost.hidden = !show;
      addBtn.setAttribute("aria-expanded", String(show));
      if (!show) { createHost.replaceChildren(); return; }
      const f = buildForm([{ id: "role", label: t("sa_role_key"), hint: t("sa_role_hint") }],
        "rm_create", (v) => api("POST", "/api/admin/roles", { role: v.role }),
        { reset: true, onDone: () => { addBtn.setAttribute("aria-expanded", "false"); createHost.hidden = true; createHost.replaceChildren(); load(); } });
      createHost.replaceChildren(h("div", { class: "card" },
        h("div", { class: "card-head" }, h("h2", {}, t("rm_add"))),
        h("p", { class: "hint" }, t("sa_role_hint")), f.el));
      f.inputs.role.focus();
    });
  }
  load();
  return root;
}

function rolesCard(roles, editable, reload, onEdit) {
  const head = h("div", { class: "card-head" }, h("h2", {}, t("rm_title")), chip(String(roles.length), "neutral"));
  if (!roles.length) return h("div", { class: "card" }, head, empty("rm_empty"));
  const rows = roles.map((r) => {
    const builtin = BUILTIN_ROLES.includes(r.role);
    const note = h("p", { class: "hint sa-row-note" });
    const editBtn = editable ? h("button", {
      class: "btn ghost small icon-btn", type: "button", title: t("rm_edit"), "aria-label": `${t("rm_edit")} ${r.role}`,
    }, svgIcon(PENCIL_ICON)) : null;
    if (editBtn) editBtn.addEventListener("click", () => onEdit(r));
    const delBtn = editable ? h("button", {
      class: "btn ghost small danger-text icon-btn", type: "button", title: t("rm_delete"),
      "aria-label": `${t("rm_delete")} ${r.role}`, disabled: builtin,
    }, svgIcon(TRASH_ICON)) : null;
    if (delBtn) delBtn.addEventListener("click", async () => {
      if (delBtn.disabled || !ask("rm_delete_confirm")) return;
      delBtn.disabled = true;
      delBtn.setAttribute("aria-busy", "true");
      let res;
      try { res = await api("DELETE", `/api/admin/roles/${r.id}`); }
      finally { delBtn.disabled = builtin; delBtn.removeAttribute("aria-busy"); }
      if (!res || !res.ok) { note.textContent = res ? errorText(res) : ""; return; }
      reload();
    });
    return h("tr", {},
      h("td", {},
        h("div", { class: "sa-user-cell" },
          h("strong", {}, roleLabel(r.role)),
          h("code", { class: "sa-code" }, r.role)),
        builtin ? h("span", { class: "hint" }, t("rm_builtin")) : null),
      h("td", {}, chip(r.status === "active" ? t("rm_active") : t("rm_inactive"), r.status === "active" ? "ok" : "neutral")),
      h("td", {}, r.users),
      h("td", {}, when(r.created_at)),
      h("td", {}, when(r.updated_at)),
      h("td", {}, h("div", { class: "sa-row-action" }, editBtn, delBtn), note));
  });
  return h("div", { class: "card" }, head,
    h("div", { class: "sa-table-wrap" },
      h("table", { class: "sa-table" },
        h("thead", {}, h("tr", {}, [t("rm_role"), t("rm_status"), t("rm_users"), t("rm_created"),
                                    t("rm_updated"), t("sa_actions")].map((x) => h("th", {}, x)))),
        h("tbody", {}, rows))));
}

export function permissionMatrix() {
  const root = h("section", {},
    h("div", { class: "page-head" },
      h("span", { class: "eyebrow" }, t("nav_roles_perms")),
      h("h1", {}, t("perm_title")),
      h("p", { class: "meta" }, t("perm_lead")),
      can("roles_permissions", "view")
        ? h("div", { class: "row" }, link("#/admin/permission-list", t("pl_open"), "btn secondary small"))
        : null));
  const host = h("div");
  root.append(host);
  const editable = can("roles_permissions", "edit") && state.user && state.user.role === "super_admin";
  const load = () => fill(host, async () => {
    const r = await api("GET", "/api/admin/role-permissions");
    if (!r.ok) return alertBox(errorText(r));
    return matrixView(r.data, editable, load);
  });
  load();
  return root;
}

function matrixView(data, canEdit, reload) {
  const roles = data.roles.slice().sort((a, b) => roleRank(a.role) - roleRank(b.role));
  let current = roles.find((r) => r.role === "user") || roles[0];
  const tabs = h("div", { class: "tabs", role: "tablist", "aria-label": t("perm_title") });
  const body = h("div");
  const paint = () => {
    tabs.replaceChildren(...roles.map((role) => {
      const b = h("button", { type: "button", role: "tab", "aria-pressed": String(role.id === current.id) },
        roleLabel(role.role));
      b.addEventListener("click", () => { current = role; paint(); });
      return b;
    }));
    body.replaceChildren(matrixTable(current, data.modules, canEdit, reload));
  };
  paint();
  return h("div", { class: "stack" }, canEdit ? null : noticeBox(t("perm_no_edit")), tabs, body);
}

function matrixTable(role, modules, canEdit, reload) {
  const flags = ["can_view", "can_create", "can_edit", "can_delete"];
  const locked = role.role === "super_admin";
  const rows = modules.map((module) => {
    const values = role.permissions.find((row) => row.module === module) || {};
    const label = t(MODULE_LABELS[module] || module);
    const msg = h("div", { role: "status", "aria-live": "polite", class: "perm-msg" });
    const boxes = flags.map((flag) => h("input", {
      type: "checkbox", class: "perm-box", checked: locked || !!values[flag],
      disabled: !canEdit || locked, "aria-label": `${label} ${t(FLAG_LABELS[flag])}`,
    }));
    const save = canEdit && !locked ? h("button", { class: "btn small", type: "button" }, t("perm_save")) : null;
    if (save) save.addEventListener("click", () => withLoading(save, t("loading"), async () => {
      const body = Object.fromEntries(flags.map((flag, i) => [flag, boxes[i].checked]));
      const r = await api("PUT", `/api/admin/roles/${role.id}/permissions/${module}`, body);
      if (!r.ok) { msg.replaceChildren(alertBox(errorText(r))); return; }
      msg.replaceChildren(h("div", { class: "success" }, t("perm_saved")));
      reload();
    }));
    return h("tr", {},
      h("td", {}, label),
      ...boxes.map((box) => h("td", { class: "perm-cell" }, box)),
      h("td", {}, save, msg));
  });
  return h("div", { class: "card" },
    h("div", { class: "card-head" },
      h("h2", {}, roleLabel(role.role)),
      locked ? chip(t("perm_super_locked"), "ok") : chip(t("perm_role_editable"), "neutral")),
    h("div", { class: "sa-table-wrap" },
      h("table", { class: "sa-table perm-table" },
        h("thead", {}, h("tr", {}, [t("perm_module"), t("perm_view"), t("perm_insert"), t("perm_edit"),
                                    t("perm_delete"), t("sa_actions")].map((x) => h("th", {}, x)))),
        h("tbody", {}, rows))));
}

export function permissionList() {
  const isSuper = state.user && state.user.role === "super_admin";
  const addBtn = isSuper ? h("button", {
    class: "btn small secondary", type: "button", "aria-expanded": "false",
  }, t("pl_add")) : null;
  const root = h("section", {},
    h("div", { class: "page-head" },
      h("span", { class: "eyebrow" }, t("nav_perm_list")),
      h("h1", {}, t("pl_title")),
      h("p", { class: "meta" }, t("pl_lead")),
      addBtn ? h("div", { class: "row" }, addBtn) : null));
  const host = h("div");
  const formHost = h("div");
  formHost.hidden = true;
  root.append(host, formHost);
  const load = () => fill(host, async () => {
    const r = await api("GET", "/api/admin/modules");
    if (!r.ok) return alertBox(errorText(r));
    return modulesCard(r.data.modules, isSuper, load);
  });
  if (addBtn) addBtn.addEventListener("click", () => {
    const show = formHost.hidden;
    formHost.hidden = !show;
    addBtn.setAttribute("aria-expanded", String(show));
    formHost.replaceChildren(...(show ? [addModuleCard(() => {
      formHost.hidden = true;
      formHost.replaceChildren();
      addBtn.setAttribute("aria-expanded", "false");
      load();
    })] : []));
  });
  load();
  return root;
}

function modulesCard(modules, editable, reload) {
  const rows = modules.map((m) => {
    const msg = h("div", { role: "status", "aria-live": "polite", class: "perm-msg" });
    const required = m.key === "roles_permissions";
    const box = h("input", {
      type: "checkbox", class: "perm-box", checked: !!m.is_enabled,
      disabled: !editable || required, title: required ? t("pl_required") : null,
      "aria-label": `${m.label || m.key}: ${m.is_enabled ? t("pl_enabled") : t("pl_disabled")}`,
    });
    box.addEventListener("change", async () => {
      box.disabled = true;
      const r = await api("PATCH", `/api/admin/modules/${m.id}/toggle`);
      if (!r.ok) {
        box.checked = !box.checked;
        box.disabled = !editable || required;
        msg.replaceChildren(alertBox(errorText(r)));
        return;
      }
      window.dispatchEvent(new Event("modules-changed"));
      reload();
    });
    return h("tr", {},
      h("td", {}, m.label || m.key),
      h("td", {}, h("code", { class: "sa-code" }, m.key)),
      h("td", {}, chip(m.is_enabled ? t("pl_enabled") : t("pl_disabled"), m.is_enabled ? "ok" : "neutral")),
      h("td", { class: "perm-cell" }, box),
      h("td", {}, msg));
  });
  return h("div", { class: "card" },
    h("div", { class: "card-head" }, h("h2", {}, t("pl_title")),
      editable ? null : chip(t("perm_no_edit"))),
    h("div", { class: "sa-table-wrap" },
      h("table", { class: "sa-table" },
        h("thead", {}, h("tr", {}, [t("pl_resource"), t("pl_key"), t("sa_status"), t("pl_enabled"), ""]
          .map((x) => h("th", {}, x)))),
        h("tbody", {}, rows))));
}

function addModuleCard(onCreated) {
  const f = buildForm([
    { id: "key", label: t("pl_key"), hint: t("pl_key_hint") },
    { id: "label", label: t("pl_label") },
  ], "pl_add", (v) => api("POST", "/api/admin/modules", { key: v.key, label: v.label }),
  { reset: true, onDone: onCreated });
  return h("div", { class: "card" },
    h("div", { class: "card-head" }, h("h2", {}, t("pl_add"))),
    h("p", { class: "hint" }, t("pl_add_hint")), f.el);
}

const LOG_SECTIONS = [
  ["login", "logs_tab_login"],
  ["user_detail", "logs_tab_user"],
  ["knowledge_base", "logs_tab_kb"],
  ["role_management", "logs_tab_role"],
];

export function logManagement() {
  const root = h("section", {},
    h("div", { class: "page-head" },
      h("span", { class: "eyebrow" }, t("nav_logs")),
      h("h1", {}, t("logs_title")),
      h("p", { class: "meta" }, t("logs_lead"))));
  const tabs = h("div", { class: "tabs", role: "tablist", "aria-label": t("logs_title") });
  const body = h("div");
  let current = "login";
  const paint = () => {
    tabs.replaceChildren(...LOG_SECTIONS.map(([key, label]) => {
      const b = h("button", { type: "button", role: "tab", "aria-pressed": String(key === current) }, t(label));
      b.addEventListener("click", () => { current = key; paint(); });
      return b;
    }));
    body.replaceChildren(current === "login" ? loginLogsSection() : activitySection(current));
  };
  paint();
  root.append(tabs, body);
  return root;
}

function loginLogsSection() {
  const root = h("div", {});
  const stats = h("div", { class: "sa-stats two" });
  const search = h("input", {
    type: "search", class: "ll-search", placeholder: t("ll_search_ph"),
    "aria-label": t("ll_search_ph"), maxlength: "120",
  });
  const refresh = h("button", { class: "btn small secondary", type: "button" }, t("ll_refresh"));
  const exportBtn = h("a", {
    class: "btn secondary small", href: "/api/admin/login-logs/export", download: "login_logs.csv",
  }, t("ll_export"));
  const host = h("div");
  root.append(stats, h("div", { class: "ll-toolbar" }, search, refresh, exportBtn), host);
  let timer = null;
  const load = () => {
    const q = search.value.trim();
    const query = q ? "?search=" + encodeURIComponent(q) : "";
    exportBtn.setAttribute("href", "/api/admin/login-logs/export" + query);
    const path = "/api/admin/login-logs" + query;
    fill(host, async () => {
      const r = await api("GET", path);
      if (!r.ok) { stats.replaceChildren(); return alertBox(errorText(r)); }
      stats.replaceChildren(
        statCard(t("ll_stat_total"), r.data.stats.total, "tone-1"),
        statCard(t("ll_stat_success"), r.data.stats.success, "tone-2"));
      return loginLogsCard(r.data.logs);
    });
  };
  search.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(load, 300);
  });
  refresh.addEventListener("click", load);
  load();
  return root;
}

const ACTIVITY_TITLES = {
  user_detail: "logs_tab_user", knowledge_base: "logs_tab_kb", role_management: "logs_tab_role",
};

function activitySection(section) {
  const host = h("div");
  fill(host, async () => {
    const r = await api("GET", "/api/admin/activity-logs?section=" + section);
    if (!r.ok) return alertBox(errorText(r));
    return activityCard(section, r.data.logs);
  });
  return host;
}

function activityCard(section, logs) {
  const head = h("div", { class: "card-head" }, h("h2", {}, t(ACTIVITY_TITLES[section] || "logs_title")),
    chip(String(logs.length), "neutral"));
  if (!logs.length) return h("div", { class: "card" }, head, empty("logs_empty"));
  const rows = logs.map((l) => h("tr", {},
    h("td", {}, when(l.at)),
    h("td", {}, l.actor || "-"),
    h("td", {}, h("code", { class: "sa-code" }, l.action)),
    h("td", {}, l.detail || "-")));
  return h("div", { class: "card" }, head,
    h("div", { class: "sa-table-wrap" },
      h("table", { class: "sa-table" },
        h("thead", {}, h("tr", {}, [t("logs_time"), t("logs_actor"), t("logs_action"), t("logs_detail")]
          .map((x) => h("th", {}, x)))),
        h("tbody", {}, rows))));
}

const LOGIN_TONE = { success: "ok", locked: "warn", failed: "danger", "2fa_failed": "danger", "2fa_pending": "info" };

function loginLogsCard(logs) {
  const head = h("div", { class: "card-head" }, h("h2", {}, t("ll_title")),
    chip(String(logs.length), "neutral"));
  if (!logs.length) return h("div", { class: "card" }, head, empty("ll_empty"));
  const rows = logs.map((l) => h("tr", {},
    h("td", {}, l.user_email || "-"),
    h("td", {}, l.user_id ?? "-"),
    h("td", {}, when(l.login_time)),
    h("td", {}, chip(t(`ll_status_${l.status}`), LOGIN_TONE[l.status] || "neutral"))));
  return h("div", { class: "card" }, head,
    h("div", { class: "sa-table-wrap" },
      h("table", { class: "sa-table" },
        h("thead", {}, h("tr", {}, [t("sa_email"), t("ll_user_id"), t("ll_time"), t("sa_status")]
          .map((x) => h("th", {}, x)))),
        h("tbody", {}, rows))));
}

export function auditLogsPage() {
  const root = h("section", {},
    h("div", { class: "page-head" },
      h("span", { class: "eyebrow" }, t("dash_nav_audit")),
      h("h1", {}, t("sa_audit"))),
    h("div", { class: "hint" }, t("dash_audit_note")));
  const host = h("div");
  root.append(host);
  fill(host, async () => {
    const r = await api("GET", "/api/admin/audit-logs");
    return r.ok ? [auditTable(r.data.logs)] : [alertBox(errorText(r))];
  });
  return root;
}

function auditTable(logs) {
  const head = h("div", { class: "card-head" }, h("h2", {}, t("sa_audit")));
  if (!logs.length) return h("div", { class: "card" }, head, empty("sa_audit_empty"));
  const rows = logs.map((l) => h("tr", {},
    h("td", {}, l.actor),
    h("td", {}, h("code", { class: "sa-code" }, l.action)),
    h("td", {}, when(l.at))));
  return h("div", { class: "card" }, head,
    h("div", { class: "sa-table-wrap" },
      h("table", { class: "sa-table" },
        h("thead", {}, h("tr", {}, [t("sa_actor"), t("sa_action"), t("sa_when")].map((x) => h("th", {}, x)))),
        h("tbody", {}, rows))));
}

const REV_ACTIONS = {
  created: "rv_act_created", updated: "rv_act_updated", deleted: "rv_act_deleted",
  permissions_updated: "rv_act_permissions", reversed: "rv_act_reversed",
};
const REV_TONE = { created: "ok", updated: "info", deleted: "danger", permissions_updated: "info", reversed: "warn" };
const REV_FIELDS = {
  role: "rm_role", status: "rm_status", module: "perm_module",
  can_view: "perm_view", can_create: "perm_insert", can_edit: "perm_edit", can_delete: "perm_delete",
};
const REV_FLAGS = ["can_view", "can_create", "can_edit", "can_delete"];

function revValue(field, value) {
  if (value === undefined || value === null || value === "") return "-";
  if (field === "status") return value === "active" ? t("rm_active") : value === "inactive" ? t("rm_inactive") : String(value);
  if (typeof value === "boolean") return value ? t("rv_yes") : t("rv_no");
  if (Array.isArray(value)) {
    return value.map((row) => {
      const on = REV_FLAGS.filter((flag) => row[flag]).map((flag) => t(REV_FIELDS[flag]));
      return `${row.module}: ${on.length ? on.join(", ") : "-"}`;
    }).join("\n") || "-";
  }
  return String(value);
}

function revDiffRows(rev) {
  const before = rev.before || {}, after = rev.after || {};
  const keys = [...new Set([...Object.keys(before), ...Object.keys(after)])].filter((key) => key !== "permissions");
  if (before.permissions !== undefined || after.permissions !== undefined) keys.push("permissions");
  return keys.filter((key) => JSON.stringify(before[key]) !== JSON.stringify(after[key])).map((key) => h("tr", {},
    h("td", {}, t(REV_FIELDS[key] || key)),
    h("td", { class: "rv-v" }, revValue(key, before[key])),
    h("td", { class: "rv-v" }, revValue(key, after[key]))));
}

function rvCalendarTrigger(id) {
  return h("a", {
    class: "rv-cal-trigger", id, href: "#/admin/revisions/calendar",
    "aria-label": t("rv_cal_open"), title: t("rv_cal_open"),
  }, icon(ICONS.calendar, 14));
}

function revisionCard(rev, isSuper, reload) {
  const msg = h("div", { role: "status", "aria-live": "polite", class: "perm-msg" });
  const reverse = isSuper && rev.action !== "reversed"
    ? h("button", { class: "btn small secondary", type: "button" }, t("rv_reverse")) : null;
  if (reverse) reverse.addEventListener("click", () => {
    if (!ask("rv_reverse_confirm")) return;
    withLoading(reverse, t("loading"), async () => {
      const r = await api("POST", `/api/admin/revisions/${rev.id}/reverse`);
      if (!r.ok) { msg.replaceChildren(alertBox(errorText(r))); return; }
      reload();
    });
  });
  const rows = revDiffRows(rev);
  const base = rev.before.role || rev.after.role || `#${rev.entity_id}`;
  const moduleKey = rev.after.module || rev.before.module;
  const target = rev.action === "permissions_updated" && moduleKey
    ? `${base} · ${t(MODULE_LABELS[moduleKey] || moduleKey)}` : base;
  return h("div", { class: "card rv-card" },
    h("div", { class: "card-head rv-head" },
      h("div", { class: "rv-head-main" },
        chip(rev.label, "neutral"),
        h("strong", {}, target),
        chip(t(REV_ACTIONS[rev.action] || rev.action), REV_TONE[rev.action] || "neutral")),
      reverse),
    h("p", { class: "hint rv-meta" },
      h("span", {}, `${t("rv_date")}: ${rev.date}`),
      rvCalendarTrigger(),
      h("span", { class: "rv-meta-sep", "aria-hidden": "true" }, "|"),
      h("span", {}, `${t("rv_actor")}: ${rev.actor || "-"}`)),
    rows.length
      ? h("div", { class: "sa-table-wrap" },
          h("table", { class: "sa-table rv-diff" },
            h("thead", {}, h("tr", {}, [t("rv_field"), t("rv_before"), t("rv_after")].map((x) => h("th", {}, x)))),
            h("tbody", {}, rows)))
      : h("p", { class: "hint" }, t("rv_no_diff")),
    msg);
}

// Revision list aur alag Calendar page ke darmiyan chuna hua din (YYYY-MM-DD).
let rvFilterDate = "";

const rvPad = (n) => String(n).padStart(2, "0");
const rvIsoOf = (rev) => String(rev.at || "").slice(0, 10);
const rvPretty = (iso) => { const [y, m, d] = iso.split("-"); return `${d}-${m}-${y}`; };

export function revisionPage() {
  const isSuper = state.user && state.user.role === "super_admin";
  const value = h("span", { class: "rv-filter-value", id: "rv_filter_value" });
  const status = h("span", { class: "hint rv-filter-status", role: "status", "aria-live": "polite" });
  const clearBtn = h("button", { class: "btn ghost small", type: "button", id: "rv_clear_filter", disabled: true },
    t("rv_filter_clear"));
  const calLink = rvCalendarTrigger("rv_open_calendar");

  const root = h("section", {},
    h("div", { class: "page-head" },
      h("span", { class: "eyebrow" }, t("rv_eyebrow")),
      h("h1", {}, t("rv_title")),
      h("p", { class: "meta" }, t("rv_lead"))),
    h("div", { class: "card rv-filter" },
      h("span", { class: "rv-filter-label" }, t("rv_filter_label")),
      value, calLink, clearBtn, status));
  const host = h("div");
  root.append(host);
  let revisions = [];

  const clearFilter = () => { rvFilterDate = ""; paint(); };

  const renderList = () => {
    const shown = rvFilterDate ? revisions.filter((rev) => rvIsoOf(rev) === rvFilterDate) : revisions;
    const head = h("div", { class: "card-head" }, h("h2", {}, t("rv_title")), chip(String(shown.length), "neutral"));
    if (!revisions.length) { host.replaceChildren(h("div", { class: "card" }, head, empty("rv_empty"))); return; }
    if (!shown.length) {
      const reset = h("button", { class: "btn secondary small", type: "button" }, t("rv_filter_clear"));
      reset.addEventListener("click", clearFilter);
      host.replaceChildren(h("div", { class: "card" }, head,
        h("div", { class: "kb-empty-cta" }, h("p", { class: "empty" }, t("rv_filter_empty")), reset)));
      return;
    }
    host.replaceChildren(h("div", { class: "stack" }, shown.map((rev) => revisionCard(rev, isSuper, load))));
  };

  const paint = () => {
    const shown = rvFilterDate ? revisions.filter((rev) => rvIsoOf(rev) === rvFilterDate) : revisions;
    value.textContent = rvFilterDate ? rvPretty(rvFilterDate) : t("rv_filter_all");
    clearBtn.disabled = !rvFilterDate;
    status.textContent = rvFilterDate ? `${t("rv_filter_showing")}: ${shown.length} / ${revisions.length}` : "";
    renderList();
  };

  const load = async () => {
    host.replaceChildren(h("p", { class: "empty" }, t("loading")));
    const r = await api("GET", "/api/admin/revisions");
    if (!r.ok) { host.replaceChildren(alertBox(errorText(r))); return; }
    revisions = r.data.revisions;
    paint();
  };

  clearBtn.addEventListener("click", clearFilter);
  load();
  return root;
}

export function revisionCalendarPage() {
  const now = new Date();
  let viewYear = now.getFullYear();
  let viewMonth = now.getMonth();
  let revisions = [];
  let viewReady = false;

  const monthTitle = h("span", { class: "rv-cal-title", id: "rv_cal_title" });
  const grid = h("div", { class: "rv-cal-grid", id: "rv_cal_grid", "aria-live": "polite" });
  const status = h("p", { class: "hint rv-filter-status", role: "status", "aria-live": "polite" });
  const prevBtn = h("button", { class: "rv-cal-nav", type: "button", id: "rv_cal_prev",
    "aria-label": t("rv_cal_prev"), title: t("rv_cal_prev") }, "‹");
  const nextBtn = h("button", { class: "rv-cal-nav", type: "button", id: "rv_cal_next",
    "aria-label": t("rv_cal_next"), title: t("rv_cal_next") }, "›");
  const showAll = h("button", { class: "btn secondary small", type: "button", id: "rv_cal_show_all" },
    t("rv_cal_show_all"));

  const weekdayRow = h("div", { class: "rv-cal-weekdays" },
    ["rv_wd_mon", "rv_wd_tue", "rv_wd_wed", "rv_wd_thu", "rv_wd_fri", "rv_wd_sat", "rv_wd_sun"]
      .map((key) => h("span", {}, t(key))));

  const root = h("section", {},
    h("div", { class: "page-head" },
      h("span", { class: "eyebrow" }, t("rv_eyebrow")),
      h("h1", {}, t("rv_cal_page_title")),
      h("p", { class: "meta" }, t("rv_cal_page_lead"))),
    h("div", { class: "card rv-cal rv-cal-page" },
      h("div", { class: "rv-cal-head" }, prevBtn, monthTitle, nextBtn),
      weekdayRow,
      grid,
      h("p", { class: "rv-cal-legend" },
        h("span", { class: "rv-cal-dot", "aria-hidden": "true" }), t("rv_cal_hint")),
      status,
      h("div", { class: "rv-cal-foot" }, showAll,
        h("a", { class: "btn ghost small", href: "#/admin/revisions" }, t("rv_cal_back")))));

  const paint = () => {
    const counts = new Map();
    revisions.forEach((rev) => { const iso = rvIsoOf(rev); if (iso) counts.set(iso, (counts.get(iso) || 0) + 1); });
    monthTitle.textContent = new Date(viewYear, viewMonth, 1)
      .toLocaleDateString("en-GB", { month: "long", year: "numeric" });

    grid.replaceChildren();
    const offset = (new Date(viewYear, viewMonth, 1).getDay() + 6) % 7;
    for (let i = 0; i < offset; i++) grid.append(h("span", { class: "rv-cal-pad", "aria-hidden": "true" }));
    const days = new Date(viewYear, viewMonth + 1, 0).getDate();
    for (let day = 1; day <= days; day++) {
      const iso = `${viewYear}-${rvPad(viewMonth + 1)}-${rvPad(day)}`;
      const count = counts.get(iso) || 0;
      const isSel = iso === rvFilterDate;
      const label = count ? `${rvPretty(iso)} · ${count}` : rvPretty(iso);
      const btn = h("button", {
        type: "button", class: `rv-cal-day${count ? " has-rev" : ""}${isSel ? " is-selected" : ""}`,
        "data-date": iso, "aria-pressed": String(isSel), "aria-label": label,
      }, h("span", { class: "rv-cal-num" }, String(day)),
        count ? h("span", { class: "rv-cal-dot", "aria-hidden": "true" }) : null);
      btn.addEventListener("click", () => { rvFilterDate = iso; location.hash = "#/admin/revisions"; });
      grid.append(btn);
    }

    status.textContent = rvFilterDate
      ? `${t("rv_filter_showing")}: ${rvPretty(rvFilterDate)}`
      : t("rv_filter_all");
  };

  const shiftMonth = (delta) => {
    const d = new Date(viewYear, viewMonth + delta, 1);
    viewYear = d.getFullYear();
    viewMonth = d.getMonth();
    paint();
  };

  const load = async () => {
    grid.replaceChildren(h("p", { class: "empty" }, t("loading")));
    const r = await api("GET", "/api/admin/revisions");
    if (!r.ok) { grid.replaceChildren(alertBox(errorText(r))); return; }
    revisions = r.data.revisions;
    if (!viewReady) {
      const seed = /^\d{4}-\d{2}-\d{2}$/.test(rvFilterDate) ? rvFilterDate
        : revisions.map(rvIsoOf).filter(Boolean).sort().pop();
      if (seed) {
        const [y, m] = seed.split("-").map(Number);
        viewYear = y;
        viewMonth = m - 1;
      }
    }
    viewReady = true;
    paint();
  };

  showAll.addEventListener("click", () => { rvFilterDate = ""; location.hash = "#/admin/revisions"; });
  prevBtn.addEventListener("click", () => shiftMonth(-1));
  nextBtn.addEventListener("click", () => shiftMonth(1));
  load();
  return root;
}

export function superAdminPanel() {
  const root = h("section", {},
    h("div", { class: "page-head" },
      h("span", { class: "eyebrow" }, t("sa_eyebrow")),
      h("h1", {}, t("sa_title")),
      h("p", { class: "meta" }, t("sa_lead"))));
  const stats = h("div", { class: "sa-stats" });
  const usersHost = h("div");
  const logsHost = h("div");
  root.append(stats, usersHost, logsHost);
  const loadLogs = () => fill(logsHost, async () => {
    const r = await api("GET", "/api/admin/audit-logs");
    return r.ok ? [auditTable(r.data.logs)] : [alertBox(errorText(r))];
  });
  const reload = () => { loadUsers(); loadLogs(); };
  const loadUsers = () => fill(usersHost, async () => {
    const r = await api("GET", "/api/admin/users");
    if (!r.ok) { stats.replaceChildren(); return [alertBox(errorText(r))]; }
    stats.replaceChildren(
      statCard(t("sa_stat_users"), r.data.stats.users, "tone-1"),
      statCard(t("sa_stat_kbs"), r.data.stats.knowledge_bases, "tone-2"),
      statCard(t("sa_stat_queries"), r.data.stats.queries, "tone-3"));
    return usersCard(r.data.users, reload, state.user && state.user.role === "super_admin");
  });
  reload();
  return root;
}

function adminRequestsCard() {
  const host = h("div");
  fill(host, async () => apiNode(await api("GET", "/api/admin/requests"), (d) => {
    if (!d.requests.length) return empty("ad_all_requests_empty");
    return h("div", { class: "scroll" }, h("table", {},
      h("thead", {}, h("tr", {}, [t("co_tracking"), t("ad_owner"), t("co_category"), t("co_city"), t("sa_status"), ""]
        .map((x) => h("th", {}, x)))),
      h("tbody", {}, d.requests.map((x) => h("tr", {},
        h("td", {}, link(`#/admin/case/${x.tracking_no}`, x.tracking_no)),
        h("td", {}, x.owner), h("td", {}, x.category), h("td", {}, x.city),
        h("td", {}, chip(t(`st_${x.status}`))),
        h("td", {}, link(`#/admin/case/${x.tracking_no}`, t("ad_manage"), "btn secondary small")))))));
  }));
  return h("div", { class: "card" },
    h("div", { class: "card-head" }, h("h2", {}, t("ad_all_requests"))),
    host);
}

export function adminHome() {
  const root = h("section", {},
    h("div", { class: "page-head" },
      h("span", { class: "eyebrow" }, t("nav_admin")),
      h("h1", {}, t("ad_title"))));
  const lawyers = h("div", { class: "card" }), status = h("select", { id: "ad_filter", "aria-label": t("ad_filter") },
    ["pending", "verified", "rejected", "suspended"].map((s) => h("option", { value: s }, t(`lv_${s}`))));
  const loadLawyers = () => fill(lawyers, async () => [h("h2", {}, t("ad_lawyers")), status, apiNode(await api("GET", `/api/admin/lawyers?status=${status.value}`), (d) => d.lawyers.length
    ? h("div", { class: "admin-lawyers" }, d.lawyers.map((l) => lawyerCard(l)))
    : empty("ad_no_lawyers"))]);
  status.addEventListener("change", loadLawyers);
  function lawyerCard(l) {
    const vf = buildForm([
      { id: "identity_checked", label: t("ad_identity"), type: "checkbox" }, { id: "registration_checked", label: t("ad_registration"), type: "checkbox" },
      { id: "source_note", label: t("ad_source"), hint: t("ad_source_hint") }], "ad_verify", (v) => api("POST", `/api/admin/lawyers/${l.id}/verify`, v), { onDone: loadLawyers });
    const rf = buildForm([{ id: "reason", label: t("ad_reason") }], "ad_reject", (v) => (v.reason ? api("POST", `/api/admin/lawyers/${l.id}/reject`, v) : bad()), { onDone: loadLawyers });
    const sf = buildForm([{ id: "reason", label: t("ad_reason") }], "ad_suspend", (v) => (v.reason && ask("ad_suspend_confirm") ? api("POST", `/api/admin/lawyers/${l.id}/suspend`, v) : bad()), { onDone: loadLawyers });
    return h("div", { class: "subcard" }, h("p", {}, h("strong", {}, `${l.display_name || l.email}`), ` (${l.email})`), h("p", {}, `${l.bar_council} | ${l.licence_no} | ${l.city}`), chip(t(`lv_${l.status}`)),
      l.source_note ? h("p", { class: "hint" }, `${t("ad_source")}: ${l.source_note}`) : null,
      l.status !== "verified" ? h("details", {}, h("summary", {}, t("ad_verify")), vf.el) : null,
      l.status === "pending" ? h("details", {}, h("summary", {}, t("ad_reject")), rf.el) : null,
      l.status === "verified" ? h("details", {}, h("summary", {}, t("ad_suspend")), sf.el) : null);
  }
  loadLawyers();
  const contact = buildForm([
    { id: "name", label: t("ad_c_name") }, { id: "phone", label: t("ad_c_phone") },
    { id: "scope", label: t("ad_c_scope"), type: "select", options: [["national", "national"], ...["punjab", "sindh", "kpk", "balochistan", "islamabad", "gilgit_baltistan", "ajk"].map((p) => [p, p])] },
    { id: "source_url", label: t("ad_c_source"), type: "url", hint: t("ad_c_source_hint") }, { id: "verified_on", label: t("ad_c_date"), type: "date" },
    { id: "note_roman_urdu", label: t("ad_c_note_ur") }, { id: "note_en", label: t("ad_c_note_en") },
    { id: "emergency", label: t("ad_c_emergency"), type: "checkbox" },
  ], "ad_c_btn", (v) => (v.name && v.phone && v.source_url && v.verified_on ? api("POST", "/api/admin/contacts", v) : bad()), { reset: true });
  const child = buildForm([
    { id: "tracking_no", label: t("co_tracking") },
    { id: "decision", label: t("ad_decision"), type: "select", options: [["cleared", "cleared"], ["pending", "pending"]] },
    { id: "note", label: t("ad_note"), hint: t("ad_note_hint") },
  ], "ad_review_btn", (v) => (v.tracking_no ? api("POST", `/api/admin/requests/${v.tracking_no.toUpperCase()}/child-review`, { decision: v.decision, note: v.note }) : bad()), { reset: true });
  const role = buildForm([
    { id: "email", label: t("field_email"), type: "email" },
    { id: "role", label: t("ad_role"), type: "select", options: [["user", "user"], ["admin", "admin"]] },
  ], "ad_role_btn", (v) => (v.email ? api("PUT", "/api/admin/users/role", v) : bad()), { reset: true });
  const jobs = h("div"), run = h("button", { class: "btn secondary", type: "button" }, t("ad_jobs_btn"));
  run.addEventListener("click", () => withLoading(run, t("loading"), async () => {
    const r = await api("POST", "/api/admin/jobs/run");
    jobs.replaceChildren(r.ok ? h("div", { class: "success" }, JSON.stringify(r.data)) : alertBox(errorText(r)));
  }));
  const allRequests = isAdmin() && can("requests", "view") ? adminRequestsCard() : null;
  root.append(...[allRequests, lawyers].filter(Boolean),
    h("div", { class: "admin-grid" },
      h("div", { class: "card", id: "ad_contacts_card" }, h("h2", {}, t("ad_contacts")), h("p", { class: "hint" }, t("ad_contacts_hint")), contact.el),
      h("div", { class: "card" }, h("h2", {}, t("ad_review")), child.el),
      h("div", { class: "card" }, h("h2", {}, t("ad_roles")), role.el),
      aiConfigCard()),
    h("div", { class: "card" }, h("h2", {}, t("ad_jobs")), h("p", { class: "hint" }, t("ad_jobs_hint")), run, jobs));
  return root;
}
