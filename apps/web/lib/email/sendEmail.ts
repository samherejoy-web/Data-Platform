import nodemailer from 'nodemailer';

import { currentBrand } from '../brand';
import env from '../env';

const transporter = nodemailer.createTransport({
  host: env.smtp.host,
  port: env.smtp.port,
  secure: false,
  auth: {
    user: env.smtp.user,
    pass: env.smtp.password,
  },
});

interface EmailData {
  to: string;
  subject: string;
  html: string;
  text?: string;
}

export const sendEmail = async (data: EmailData) => {
  if (!env.smtp.host) {
    return;
  }

  // SMTP_FROM is an address, or a name and an address. The name comes from the brand.
  const address = /<([^<>]+)>/.exec(env.smtp.from ?? '')?.[1] ?? env.smtp.from;
  const from = address && { name: (await currentBrand()).name, address };

  await transporter.sendMail({ from, ...data });
};
