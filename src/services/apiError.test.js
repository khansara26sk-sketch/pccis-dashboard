import assert from 'node:assert/strict';
import test from 'node:test';

import { getApiErrorMessage } from './apiError.js';

test('login 401 shows the credential error instead of an expired-session message', () => {
  const error = {
    status: 401,
    message: 'Invalid email or password',
    originalError: { config: { url: '/api/auth/login' } },
  };

  assert.equal(getApiErrorMessage(error, 'sign in'), 'Invalid email or password');
});

test('protected endpoint 401 continues to request a new session', () => {
  const error = {
    status: 401,
    message: 'Invalid or expired token',
    originalError: { config: { url: '/api/auth/me' } },
  };

  assert.equal(
    getApiErrorMessage(error, 'load the account'),
    'Your session is missing, invalid, or expired. Sign in again and retry.'
  );
});
