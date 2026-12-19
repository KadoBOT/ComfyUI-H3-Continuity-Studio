// Rules about takes that need no page: how many a clip keeps, how a take's time reads, and the hint after a status
// put takes back. The takes panel (h3c_takes.mjs) and the film core both read them from here.

export const MAX_TAKES = 6;

export const takeWhen = (created) => (typeof created === 'string' && created.length >= 16
  ? `${created.slice(5, 10)} ${created.slice(11, 16)}` : 'at an unknown time');

// The hint after a status put back the takes `followed` names, in order; ids the Timeline no longer has are left out.
export function followNote(state, followed) {
  const parts = (followed ?? []).flatMap((item) => {
    const number = state.boxes.findIndex((box) => box.id === (item.bridge ?? item.box)) + 1;
    if (!number) return [];
    return [item.bridge != null ? `the take of the bridge before box ${number} rendered ${takeWhen(item.created)}`
      : `box ${number}’s take rendered ${takeWhen(item.created)}`];
  });
  if (!parts.length) return '';
  return `Put back ${parts.length === 1 ? parts[0] : `${parts.slice(0, -1).join(', ')} and ${parts.at(-1)}`}.`;
}
