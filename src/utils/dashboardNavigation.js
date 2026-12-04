export const ROLE_DASHBOARD_PATHS = Object.freeze({
  Admin: '/admin/dashboard',
  'Senior Officer': '/senior-officer/dashboard',
  Inspector: '/inspector/dashboard',
});

export const getDashboardPathForRole = (role) =>
  Object.prototype.hasOwnProperty.call(ROLE_DASHBOARD_PATHS, role)
    ? ROLE_DASHBOARD_PATHS[role]
    : '/login';

export const isRoleAllowed = (role, allowedRoles) =>
  !allowedRoles || allowedRoles.includes(role);
