import Router from 'next/router';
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

const QUESTION = 'Your changes are not saved. Do you want to leave this page?';

/** A link in the application asks too. Use it only where a save does not open a different page. */
export const useAskBeforeLeave = (changed: boolean) =>
  useEffect(() => {
    if (!changed) return;
    const { asPath } = Router;
    const { state } = window.history;
    const ask = (url: string) => {
      if (url === asPath || window.confirm(QUESTION)) return;
      Router.events.emit('routeChangeError', new Error(QUESTION), url);
      // The Back button changes the address before this question.
      if (window.location.pathname !== asPath.split(/[?#]/)[0])
        window.history.pushState(state, '', asPath);
      // The router has no other way to stop.
      throw new Error('The person stays on the page.');
    };
    Router.events.on('routeChangeStart', ask);
    return () => Router.events.off('routeChangeStart', ask);
  }, [changed]);
