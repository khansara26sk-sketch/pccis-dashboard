import assert from 'node:assert/strict';
import test from 'node:test';

import {
  getSignupPasswordError,
  isCurrentSessionUnauthorized,
  normalizeAuthUser,
} from './authValidation.js';

test('signup password validation matches the backend minimum policy', () => {
  assert.equal(getSignupPasswordError('short1'), 'Password must be at least 8 characters.');
  assert.equal(getSignupPasswordError('lettersOnly'), 'Password must contain at least one letter and one number.');
  assert.equal(getSignupPasswordError('12345678'), 'Password must contain at least one letter and one number.');
  assert.equal(getSignupPasswordError('ValidPass1'), null);
  assert.equal(getSignupPasswordError(`${'A'.repeat(127)}1`), null);
  assert.equal(getSignupPasswordError(`${'A'.repeat(128)}1`), 'Password must be at most 128 characters.');
});

test('auth user mapping exposes the backend full_name without changing the API shape', () => {
  assert.deepEqual(
    normalizeAuthUser({ id: 3, full_name: 'Asha Verma', role: 'Inspector' }),
    { id: 3, full_name: 'Asha Verma', name: 'Asha Verma', role: 'Inspector' }
  );
});

test('only a 401 for the current authenticated token clears the session', () => {
  const error = {
    response: { status: 401 },
    config: { headers: { Authorization: 'Bearer active-token' } },
  };

  assert.equal(isCurrentSessionUnauthorized(error, 'active-token'), true);
  assert.equal(isCurrentSessionUnauthorized(error, 'replacement-token'), false);
  assert.equal(isCurrentSessionUnauthorized({ ...error, response: { status: 403 } }, 'active-token'), false);
  assert.equal(isCurrentSessionUnauthorized({ ...error, response: { status: 500 } }, 'active-token'), false);
  assert.equal(isCurrentSessionUnauthorized({ config: error.config }, 'active-token'), false);
  assert.equal(isCurrentSessionUnauthorized({ ...error, config: { headers: {} } }, 'active-token'), false);
});
