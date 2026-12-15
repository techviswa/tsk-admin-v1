import { describeChanges, actionLabel, subscriptionStatusLabel } from './wording';

test('changes read as before → after, and secrets are never shown', () => {
  expect(describeChanges({ status: 'active', before: { status: 'trial' }, password: 'x', reason: 'Paid by UPI' }))
    .toEqual(['Status: trial → active', 'Reason: Paid by UPI']);
  expect(describeChanges(null)).toEqual([]);
});

test('codes become words', () => {
  expect(actionLabel('pos_features_changed')).toBe('Changed POS switches');
  expect(actionLabel('something_new')).toBe('Something new');
  expect(subscriptionStatusLabel('past_due')).toBe('Payment overdue');
});
