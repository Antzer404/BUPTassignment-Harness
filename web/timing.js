// Allocate integer seconds with a reading floor for short or missing notes.
// Rounding cumulative boundaries preserves the exact requested duration.
function rehearsalPlan(slides, seconds) {
  if (!slides.length || !Number.isInteger(seconds) || seconds < slides.length) {
    throw new RangeError('请为每页至少预留一秒');
  }
  const weights = slides.map(({ notes }) =>
    Math.max(12, String(notes || '').match(/[a-z0-9]+|[^\s]/gi)?.length || 0));
  const total = weights.reduce((sum, weight) => sum + weight, 0);
  let cumulative = 0;
  let end = 0;
  return weights.map((weight, i) => {
    const start = end;
    cumulative += weight;
    end = i + 1 + Math.round((seconds - slides.length) * cumulative / total);
    return { start, end, duration: end - start };
  });
}

if (typeof module !== 'undefined') module.exports = { rehearsalPlan };
