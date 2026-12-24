import { expect } from '@playwright/test';

const api = async (path: string) => {
  const response = await fetch(`${process.env.E2E_MAIL_URL}/api/v1/${path}`);
  return response.json();
};

// Waits for the newest mail to this address with this subject, and returns its link.
export const linkFromMail = async (
  email: string,
  subject: RegExp,
  path: string
) => {
  let id = '';
  await expect
    .poll(async () => {
      const query = encodeURIComponent(`to:"${email}"`);
      const { messages } = await api(`search?query=${query}`);
      id = messages.find((mail) => subject.test(mail.Subject))?.ID ?? '';
      return id;
    })
    .not.toBe('');
  const { HTML } = await api(`message/${id}`);
  const link = new RegExp(`href="([^"]*${path}[^"]*)"`).exec(HTML)?.[1];
  expect(link).toBeTruthy();
  return (link as string).replace(/&amp;/g, '&');
};
