import { updateUser } from 'models/user';
import {
  deleteVerificationToken,
  getVerificationToken,
} from 'models/verificationToken';
import type { GetServerSidePropsContext } from 'next';
import type { ReactElement } from 'react';

const ConfirmEmailToken = () => {
  return <></>;
};

ConfirmEmailToken.getLayout = function getLayout(page: ReactElement) {
  return <>{page}</>;
};

export const getServerSideProps = async ({
  query,
}: GetServerSidePropsContext) => {
  const { token } = query as { token: string };

  if (!token) {
    return {
      notFound: true,
    };
  }

  const verificationToken = await getVerificationToken(token);

  if (!verificationToken) {
    return {
      redirect: {
        destination: '/auth/login?error=token-not-found',
        permanent: false,
      },
    };
  }

  if (new Date() > verificationToken.expires) {
    return {
      redirect: {
        destination: '/auth/resend-email-token?error=confirm-link-expired',
        permanent: false,
      },
    };
  }

  await Promise.allSettled([
    updateUser({
      where: {
        email: verificationToken.identifier,
      },
      data: {
        emailVerified: new Date(),
      },
    }),

    deleteVerificationToken(verificationToken.token),
  ]);

  return {
    redirect: {
      destination: '/auth/login?success=email-confirmed',
      permanent: false,
    },
  };
};

export default ConfirmEmailToken;
