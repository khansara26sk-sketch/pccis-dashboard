import assert from 'node:assert/strict';
import test from 'node:test';

import { mapReportProductFields } from './reportProductFields.js';

test('report product fields preserve backend statuses', () => {
  const fields = mapReportProductFields(
    [
      {
        id: 1,
        field_name: 'manufacturing_date',
        extracted_value: '10/2026',
        status: 'needs_review',
      },
      {
        id: 2,
        field_name: 'product_name',
        extracted_value: 'Premium Tea',
        manually_corrected: true,
        status: 'verified',
      },
      {
        id: 3,
        field_name: 'expiry_date',
        extracted_value: null,
        status: 'not_detected',
      },
      {
        id: 4,
        field_name: 'expiry_date',
        extracted_value: '12/05/2027',
        status: 'extracted',
      },
    ],
    (name) => name.replace(/_/g, ' ')
  );

  assert.deepEqual(
    fields.map(({ status }) => status),
    ['needs_review', 'verified', 'not_detected', 'extracted']
  );
});
