import { test } from '@playwright/test';
import { expectSyntheticEqual } from './syntheticEquality';

test('native synthetic numeric and boolean equality evidence', async () => {
  await expectSyntheticEqual(12, 12);
  await expectSyntheticEqual(true, true);
});
