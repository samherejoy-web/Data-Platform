const BASE = 'http://own.invalid';

/** The path if it stays on our site. A link of a stranger must not send a person to another site. */
export const ownPath = (value: unknown) => {
  if (typeof value !== 'string' || !value.startsWith('/')) return undefined;
  const { origin, pathname, search } = new URL(value, BASE);
  // A browser reads a path with two slashes at the start as another host.
  return origin === BASE && !pathname.startsWith('//')
    ? pathname + search
    : undefined;
};
