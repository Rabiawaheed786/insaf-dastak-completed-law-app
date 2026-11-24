// Sirf yaad-dasht mein (browser storage mein nahi): kaun login hai.
// modules: server ke enabled module keys (null = abhi load nahi hua, sab maan lo).
// pending: 2FA setup/verify ke dauran login ka jawab (QR/secret sirf isi screen ke liye).
export const state = { user: null, timer: null, next: null, notice: null, modules: null, pending: null };

export const moduleOn = (key) => !state.modules || state.modules.includes(key);

export const can = (module, action = "view") => {
  if (!moduleOn(module)) return false;  // band module ka koi button/nav nahi
  const row = state.user && state.user.permissions && state.user.permissions[module];
  return !!(row && row[`can_${action}`]);
};

export const isAdmin = () => !!state.user && ["admin", "super_admin"].includes(state.user.role);
export const isStaff = () => !!state.user && ["coordinator", "admin", "super_admin"].includes(state.user.role);
