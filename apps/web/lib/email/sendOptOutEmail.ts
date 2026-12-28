import { OptOutEmail } from '@/components/emailTemplates';
import { render } from '@react-email/components';
import { currentBrand } from '../brand';
import env from '../env';
import { sendEmail } from './sendEmail';

export const sendOptOutEmail = async (email: string, token: string) => {
  const brand = await currentBrand();
  const subject = `Remove your data from ${brand.name}`;
  const url = `${env.appUrl}/opt-out?token=${encodeURIComponent(token)}`;
  const html = await render(OptOutEmail({ brand, subject, url }));

  await sendEmail({ to: email, subject, html });
};
