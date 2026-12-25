import type { GetServerSideProps } from 'next';

// The app has no public home page.
export const getServerSideProps: GetServerSideProps = async () => ({
  redirect: { destination: '/dashboard', permanent: false },
});

export default function Home() {
  return null;
}
