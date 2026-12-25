import { ConfirmEmail } from '@/components/emailTemplates';
import type { User } from '@prisma/client';
import { render } from '@react-email/components';
import { createVerificationToken } from 'models/verificationToken';
import { currentBrand } from '../brand';
import env from '../env';
import { sendEmail } from './sendEmail';

// Makes a new token and sends the mail that asks the person to confirm the email.
export const sendConfirmation = async (user: User) => {
  const verificationToken = await createVerificationToken({
    identifier: user.email,
    expires: new Date(Date.now() + 24 * 60 * 60 * 1000),
  });
  const brand = await currentBrand();
  const subject = `Confirm your ${brand.name} account`;
  const token = encodeURIComponent(verificationToken.token);
  const url = `${env.appUrl}/auth/confirm-email-token?token=${token}`;
  const html = await render(ConfirmEmail({ brand, subject, url }));

  await sendEmail({ to: user.email, subject, html });
};
