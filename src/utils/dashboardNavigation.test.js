import assert from 'node:assert/strict';
import test from 'node:test';

import {
  getDashboardPathForRole,
  isRoleAllowed,
} from './dashboardNavigation.js';

test('each assigned role has a distinct dashboard destination', () => {
  assert.equal(getDashboardPathForRole('Admin'), '/admin/dashboard');
  assert.equal(getDashboardPathForRole('Senior Officer'), '/senior-officer/dashboard');
  assert.equal(getDashboardPathForRole('Inspector'), '/inspector/dashboard');
});

test('unknown roles cannot be routed to a protected dashboard', () => {
  assert.equal(getDashboardPathForRole('Unknown'), '/login');
  assert.equal(getDashboardPathForRole('toString'), '/login');
});

test('role route checks reject access to another role dashboard', () => {
  assert.equal(isRoleAllowed('Inspector', ['Senior Officer']), false);
  assert.equal(isRoleAllowed('Inspector', ['Admin']), false);
  assert.equal(isRoleAllowed('Senior Officer', ['Admin']), false);
  assert.equal(isRoleAllowed('Admin', ['Admin']), true);
});
