import { sendAccountExistsEmail } from '@/lib/email/sendAccountExistsEmail';
import { sendMagicLink } from '@/lib/email/sendMagicLink';
import { sendOptOutEmail } from '@/lib/email/sendOptOutEmail';
import { sendPasswordResetEmail } from '@/lib/email/sendPasswordResetEmail';
import { sendTeamInviteEmail } from '@/lib/email/sendTeamInviteEmail';
import { sendConfirmation } from '@/lib/email/sendVerificationEmail';
import nodemailer from 'nodemailer';

const LOGO = 'b'.repeat(64);
const brand = {
  product_name: 'Northline',
  accent: '#86dcd3',
  accent_ink: '#05302c',
  logo_dark_key: `${LOGO}.png`,
  support_email: 'help@northline.example',
};
let raw: Record<string, unknown> | null = brand;

jest.mock('nodemailer', () => {
  const sendMail = jest.fn();
  return { createTransport: () => ({ sendMail }) };
});
// Jest cannot run the import() in this function.
jest.mock('@react-email/render', () => ({
  ...jest.requireActual('@react-email/render'),
  render: async (mail: React.ReactElement) =>
    jest.requireActual('react-dom/server').renderToStaticMarkup(mail),
}));
jest.mock('@/lib/env', () => ({
  __esModule: true,
  default: {
    appUrl: 'https://app.example',
    smtp: { host: 'mail.example', from: 'Old Name <no-reply@app.example>' },
  },
}));
jest.mock('@/lib/brand', () => ({
  currentBrand: async () =>
    jest.requireActual('@/components/shell/BrandProvider').checkBrand(raw),
}));
jest.mock('models/verificationToken', () => ({
  createVerificationToken: async () => ({ token: 'a+token' }),
}));

const sendMail = nodemailer.createTransport().sendMail as jest.Mock;
const user = { email: 'person@a.example', name: 'Person' } as any;

const mails: [string, () => Promise<void>][] = [
  ['account exists', () => sendAccountExistsEmail(user.email)],
  ['link to sign in', () => sendMagicLink(user.email, 'https://app.example/x')],
  ['new password', () => sendPasswordResetEmail(user, 'reset-token')],
  [
    'invitation',
    () =>
      sendTeamInviteEmail(
        { name: 'Team <b>One</b>' } as any,
        { email: user.email, token: 'invite-token' } as any
      ),
  ],
  ['confirmation', () => sendConfirmation(user)],
  ['opt-out', () => sendOptOutEmail(user.email, 'opt-out-token')],
];

beforeEach(() => {
  raw = brand;
  sendMail.mockClear();
});

describe.each(mails)('the mail: %s', (_name, send) => {
  it('has the name, logo and accent of the brand', async () => {
    await send();
    const [{ from, to, subject, html }] = sendMail.mock.calls[0];
    expect(from).toEqual({
      name: 'Northline',
      address: 'no-reply@app.example',
    });
    expect(to).toBe(user.email);
    expect(subject + html).toContain('Northline');
    expect(html).toContain(
      `src="https://app.example/api/brand/assets/${LOGO}.png"`
    );
    expect(html).toContain('alt="Northline"');
    expect(html).toMatch(/background-color:\s*#86dcd3/);
    expect(html).toContain('content="dark"');
    expect(html).toContain('href="mailto:help@northline.example"');
    expect(subject + html).not.toMatch(/ProofLead|BoxyHQ|verif/i);
    expect(html).not.toContain('<b>One</b>');
  });

  it('uses the default for a bad brand', async () => {
    raw = {
      ...brand,
      support_email: 'bad',
      accent: 'red;background:url(https://x.example)',
    };
    await send();
    const [{ html }] = sendMail.mock.calls[0];
    expect(html).not.toContain('x.example');
    expect(html).toMatch(/background-color:\s*#ff8d6b/);
    expect(html).not.toContain('mailto:');
  });

  it('shows the name in place of an SVG logo', async () => {
    raw = { ...brand, logo_dark_key: `${LOGO}.svg` };
    await send();
    const [{ html }] = sendMail.mock.calls[0];
    expect(html).not.toContain('<img');
  });
});
