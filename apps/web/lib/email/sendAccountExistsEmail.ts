import { render } from '@react-email/components';
import { AccountExistsEmail } from '@/components/emailTemplates';
import app from '../app';
import { sendEmail } from './sendEmail';

export const sendAccountExistsEmail = async (email: string) => {
  const subject = `You already have a ${app.name} account`;
  const html = await render(AccountExistsEmail({ subject }));

  await sendEmail({ to: email, subject, html });
};
