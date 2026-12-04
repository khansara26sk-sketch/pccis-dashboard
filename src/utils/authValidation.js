export const getSignupPasswordError = (password) => {
  const length = Array.from(password).length;

  if (length < 8) {
    return 'Password must be at least 8 characters.';
  }
  if (length > 128) {
    return 'Password must be at most 128 characters.';
  }
  if (!/\p{L}/u.test(password) || !/\p{N}/u.test(password)) {
    return 'Password must contain at least one letter and one number.';
  }

  return null;
};

export const normalizeAuthUser = (user) => {
  if (!user || typeof user !== 'object' || Array.isArray(user)) {
    return user;
  }

  const name =
    typeof user.name === 'string' && user.name.trim()
      ? user.name
      : typeof user.full_name === 'string'
        ? user.full_name
        : '';

  return { ...user, name };
};

export const isCurrentSessionUnauthorized = (error, currentToken) => {
  if (!currentToken || error?.response?.status !== 401) {
    return false;
  }

  const headers = error.config?.headers;
  const authorization =
    typeof headers?.get === 'function'
      ? headers.get('Authorization')
      : headers?.Authorization || headers?.authorization;

  return authorization === `Bearer ${currentToken}`;
};
