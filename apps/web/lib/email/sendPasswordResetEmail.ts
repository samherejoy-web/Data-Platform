import { ResetPasswordEmail } from '@/components/emailTemplates';
import type { User } from '@prisma/client';
import { render } from '@react-email/components';
import { currentBrand } from '../brand';
import env from '../env';
import { sendEmail } from './sendEmail';

export const sendPasswordResetEmail = async (user: User, token: string) => {
  const brand = await currentBrand();
  const subject = `Reset your ${brand.name} password`;
  const url = `${env.appUrl}/auth/reset-password/${token}`;
  const html = await render(
    ResetPasswordEmail({ brand, subject, url, email: user.email })
  );

  await sendEmail({ to: user.email, subject, html });
};
