import { useEffect } from 'react';

/**
 * The browser asks before the page closes. The end of the second factor also opens a different
 * page, and that can happen when a person comes back to the tab.
 */
export const useUnsaved = (changed: boolean) =>
  useEffect(() => {
    if (!changed) return;
    const ask = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener('beforeunload', ask);
    return () => window.removeEventListener('beforeunload', ask);
  }, [changed]);
