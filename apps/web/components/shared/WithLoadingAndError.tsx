import type { ReactNode } from 'react';
import Error from './Error';
import Loading from './Loading';

const WithLoadingAndError = ({
  isLoading,
  error,
  children,
}: {
  isLoading: boolean;
  error?: { message?: string } | null;
  children: ReactNode;
}) => {
  if (isLoading) return <Loading />;
  if (error) return <Error message={error.message} />;
  return <>{children}</>;
};

export default WithLoadingAndError;
