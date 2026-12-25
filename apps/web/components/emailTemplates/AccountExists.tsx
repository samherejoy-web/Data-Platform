import {
  Button,
  Container,
  Head,
  Html,
  Link,
  Preview,
  Text,
} from '@react-email/components';
import app from '@/lib/app';
import EmailLayout from './EmailLayout';

const AccountExistsEmail = ({ subject }: { subject: string }) => {
  return (
    <Html>
      <Head />
      <Preview>{subject}</Preview>
      <EmailLayout>
        <Text>
          Somebody tried to create a {app.name} account with this email address.
          You already have an account, so we changed nothing.
        </Text>
        <Container className="text-center">
          <Button
            href={`${app.url}/auth/login`}
            className="bg-brand text-white font-medium py-2 px-4 rounded"
          >
            Sign in
          </Button>
        </Container>
        <Text>
          If you do not know your password,{' '}
          <Link href={`${app.url}/auth/forgot-password`}>
            make a new password
          </Link>
          . If this was not you, no action is necessary.
        </Text>
      </EmailLayout>
    </Html>
  );
};

export default AccountExistsEmail;
