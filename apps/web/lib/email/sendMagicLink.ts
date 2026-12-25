import { MagicLinkEmail } from '@/components/emailTemplates';
import { render } from '@react-email/components';
import { currentBrand } from '../brand';
import { sendEmail } from './sendEmail';

export const sendMagicLink = async (email: string, url: string) => {
  const brand = await currentBrand();
  const subject = `Sign in to ${brand.name}`;
  const html = await render(MagicLinkEmail({ brand, subject, url }));

  await sendEmail({ to: email, subject, html });
};
