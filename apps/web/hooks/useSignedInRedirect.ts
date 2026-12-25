import { useSession } from 'next-auth/react';
import { useRouter } from 'next/router';
import { useEffect } from 'react';
import env from '@/lib/env';

/** Sends a person with a session to the app. Returns true until the session is known. */
const useSignedInRedirect = (url: string = env.redirectIfAuthenticated) => {
  const { status } = useSession();
  const router = useRouter();

  useEffect(() => {
    if (status === 'authenticated') router.replace(url);
  }, [status, router, url]);

  return status === 'loading';
};

export default useSignedInRedirect;
