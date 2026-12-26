/** @jest-environment node */
import { smtpOptions } from '@/lib/email/smtp';

const smtp = { host: 'mail.company.example', port: 587 };

it('uses TLS from the start on port 465', () => {
  expect(smtpOptions({ ...smtp, port: 465 }).secure).toBe(true);
  expect(smtpOptions(smtp).secure).toBe(false);
});

it('never sends a password without TLS', () => {
  const options = smtpOptions({ ...smtp, user: 'app', password: 'example' });
  expect(options.requireTLS).toBe(true);
  expect(options.auth).toEqual({ user: 'app', pass: 'example' });
});

it('permits a local mail server that has no login and no TLS', () => {
  const options = smtpOptions({ ...smtp, port: 1025, user: '', password: '' });
  expect(options.requireTLS).toBe(false);
  expect(options.auth).toBeUndefined();
});
