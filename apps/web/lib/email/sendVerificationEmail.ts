import type { User, VerificationToken } from '@prisma/client';
import { createVerificationToken } from 'models/verificationToken';
import { sendEmail } from './sendEmail';
import { render } from '@react-email/components';
import { VerificationEmail } from '@/components/emailTemplates';
import app from '../app';
import env from '../env';

const sendVerificationEmail = async ({
  user,
  verificationToken,
}: {
  user: User;
  verificationToken: VerificationToken;
}) => {
  const subject = `Confirm your ${app.name} account`;
  const verificationLink = `${
    env.appUrl
  }/auth/confirm-email-token?token=${encodeURIComponent(
    verificationToken.token
  )}`;

  const html = await render(VerificationEmail({ subject, verificationLink }));

  await sendEmail({
    to: user.email,
    subject,
    html,
  });
};

// Makes a new token and sends the mail that asks the person to confirm the email.
export const sendConfirmation = async (user: User) => {
  const verificationToken = await createVerificationToken({
    identifier: user.email,
    expires: new Date(Date.now() + 24 * 60 * 60 * 1000),
  });
  await sendVerificationEmail({ user, verificationToken });
};
