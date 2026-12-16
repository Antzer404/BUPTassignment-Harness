const test = require('node:test');
const assert = require('node:assert/strict');
const { rehearsalPlan } = require('../web/timing.js');

test('mixed notes retain exact duration and consecutive boundaries', () => {
  const slides = [{}, { notes: '中文'.repeat(40) }, { notes: 'one two' }];
  for (const budget of [3, 61, 300, 3600]) {
    const plan = rehearsalPlan(slides, budget);
    assert.equal(plan.at(-1).end, budget);
    plan.forEach(({ start, duration }, i) => {
      assert.equal(start, i ? plan[i - 1].end : 0);
      assert.ok(duration >= 1);
    });
  }
  const plan = rehearsalPlan(slides, 300);
  assert.ok(plan[1].duration > plan[0].duration);
});

test('invalid budgets and empty decks are rejected', () => {
  assert.throws(() => rehearsalPlan([], 60), RangeError);
  assert.throws(() => rehearsalPlan([{}, {}], 1), RangeError);
});
