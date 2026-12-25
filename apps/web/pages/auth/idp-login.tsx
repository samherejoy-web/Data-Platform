import { useRouter } from 'next/router';
import { type ReactElement, useEffect } from 'react';
import { defaultHeaders } from '@/lib/common';
import env from '@/lib/env';

// The SSO library sends the browser here after a sign-in that started at the identity provider.
export default function SAMLIdPLogin() {
  const { isReady, query } = useRouter();

  useEffect(() => {
    if (!isReady) {
      return;
    }

    fetch('/api/auth/idp-login', {
      method: 'POST',
      headers: defaultHeaders,
      body: JSON.stringify({ code: query.code }),
    }).then((response) =>
      window.location.assign(
        response.ok
          ? env.redirectIfAuthenticated
          : '/auth/login?error=sso-failed'
      )
    );
  }, [isReady, query.code]);

  return null;
}

SAMLIdPLogin.getLayout = function getLayout(page: ReactElement) {
  return <>{page}</>;
};
