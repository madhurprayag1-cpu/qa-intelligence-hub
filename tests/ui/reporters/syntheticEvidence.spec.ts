import { test } from '@playwright/test';
import { expectSyntheticEqual, recordNativeSyntheticEqual } from './syntheticEquality';

test('native synthetic numeric and boolean equality evidence', async () => {
  await expectSyntheticEqual(12, 12);
  await expectSyntheticEqual(true, true);
});

test('opt-in native synthetic matcher records observed runtime scalars', async () => {
  let evaluated = 0;
  const measured = () => ++evaluated;
  await recordNativeSyntheticEqual(measured(), 1);
  await recordNativeSyntheticEqual(evaluated === 1, true);
});
