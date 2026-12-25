/** A new list with one item at a different place. */
export const move = <T>(list: T[], from: number, to: number) => {
  const next = list.slice();
  const [item] = next.splice(from, 1);
  next.splice(Math.max(0, to), 0, item);
  return next;
};
