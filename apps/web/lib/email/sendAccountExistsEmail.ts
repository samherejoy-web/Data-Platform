import { AccountExistsEmail } from '@/components/emailTemplates';
import { render } from '@react-email/components';
import { currentBrand } from '../brand';
import { sendEmail } from './sendEmail';

export const sendAccountExistsEmail = async (email: string) => {
  const brand = await currentBrand();
  const subject = `You already have a ${brand.name} account`;
  const html = await render(AccountExistsEmail({ brand, subject }));

  await sendEmail({ to: email, subject, html });
};
