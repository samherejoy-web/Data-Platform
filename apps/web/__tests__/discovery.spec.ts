import { randomUUID } from 'node:crypto';
import { hashPassword } from '@/lib/auth';
import env from '@/lib/env';
import { prisma } from '@/lib/prisma';
import { sendEmail } from '@/lib/email/sendEmail';
import { createTeam } from './core/support';
import { call, confirmDomain, route } from './support';

jest.mock('@/lib/email/sendEmail', () => ({ sendEmail: jest.fn() }));
// Jest cannot run the import() in this function. The browser tests read the real mails.
jest.mock('@react-email/render', () => ({
  ...jest.requireActual('@react-email/render'),
  render: async () => 'html',
}));
const mails = sendEmail as jest.Mock;

env.confirmEmail = true;

afterAll(() => prisma.$disconnect());

const newEmail = () => `${randomUUID()}@company.example`;

const known = async (emailVerified: Date | null) => {
  const email = newEmail();
  await prisma.user.create({
    data: {
      name: 'Known',
      email,
      emailVerified,
      password: await hashPassword('the-password'),
    },
  });
  return email;
};

const mailsTo = async (email: string, count: number) => {
  for (let i = 0; i < 50; i++) {
    const found = mails.mock.calls.filter(([mail]) => mail.to === email);
    if (found.length >= count) return found.map(([mail]) => mail.subject);
    await new Promise((resolve) => setTimeout(resolve, 20));
  }
  return [];
};

const timed = async (name: string, body: object) => {
  const start = Date.now();
  const { status, body: text } = await call(route(name), {
    method: 'POST',
    body,
  });
  return { answer: { status, text }, time: Date.now() - start };
};

const join = (email: string) => ({
  name: 'Somebody',
  email,
  password: 'a-long-password',
  team: 'The same team name',
});

beforeEach(() => {
  // A slow mail server must not show that a mail goes out.
  mails.mockReset();
  mails.mockImplementation(
    () => new Promise((resolve) => setTimeout(resolve, 1500))
  );
});

it.each([
  ['auth/forgot-password', (email: string) => ({ email })],
  ['auth/resend-email-token', (email: string) => ({ email })],
  ['auth/join', join],
])('%s gives the same answer in a similar time', async (name, body) => {
  const existing = await timed(name, body(await known(null)));
  const missing = await timed(name, body(newEmail()));
  expect(existing.answer).toEqual(missing.answer);
  expect([200, 201]).toContain(missing.answer.status);
  expect(existing.time).toBeLessThan(1200);
  expect(missing.time).toBeLessThan(1200);
});

it('sends the mail to a person who has an account', async () => {
  const email = await known(null);
  await timed('auth/forgot-password', { email });
  await timed('auth/resend-email-token', { email });
  // Each mail goes out after its answer, so the order is not fixed.
  expect((await mailsTo(email, 2)).sort()).toEqual([
    expect.stringMatching(/^Confirm your/),
    expect.stringMatching(/^Reset your/),
  ]);
});

it('tells only the owner of the address that the account exists', async () => {
  const email = await known(new Date());
  await timed('auth/join', join(email));
  expect(await mailsTo(email, 1)).toEqual([
    expect.stringMatching(/already have/),
  ]);
  const user = await prisma.user.findUniqueOrThrow({ where: { email } });
  expect(user.name).toBe('Known');
});

it('does not show which team names exist', async () => {
  const [first, second] = [newEmail(), newEmail()];
  for (const email of [first, second])
    expect((await timed('auth/join', join(email))).answer.status).toBe(201);
  const teams = await prisma.team.findMany({
    where: { members: { some: { user: { email: { in: [first, second] } } } } },
  });
  expect(new Set(teams.map((team) => team.slug)).size).toBe(2);
});

it('login gives one answer for a wrong password and a missing account', async () => {
  const wrong = { password: 'not-the-password' };
  const times: number[][] = [[], [], []];
  const emails = [await known(new Date()), await known(null), newEmail()];
  for (let round = 0; round < 3; round++) {
    const replies: object[] = [];
    for (const [index, email] of Array.from(emails.entries())) {
      const { answer, time } = await timed('auth/login', { email, ...wrong });
      times[index].push(time);
      replies.push(answer);
    }
    expect(replies[0]).toMatchObject({ status: 401 });
    expect(replies[1]).toEqual(replies[0]);
    expect(replies[2]).toEqual(replies[0]);
  }
  // Without a password check, the answer comes in some milliseconds.
  const best = times.map((list) => Math.min(...list));
  expect(Math.max(...best)).toBeLessThan(3 * Math.min(...best));
});

it('login asks for the confirmation only after the correct password', async () => {
  const reply = await call(route('auth/login'), {
    method: 'POST',
    body: { email: await known(null), password: 'the-password' },
  });
  expect(reply.status).toBe(403);
  expect(reply.json.error.code).toBe('confirm_your_email');
});

it('sso/verify answers only about the domain', async () => {
  const team = await createTeam();
  const domain = `${randomUUID()}.example`;
  await confirmDomain(team.id, domain);
  await prisma.user.create({
    data: { name: 'Known', email: `known@${domain}` },
  });
  const ask = (email: string) => timed('auth/sso/verify', { email });
  const answers = [
    await ask(`known@${domain}`),
    await ask(`unknown@${domain}`),
    await ask(`somebody@${randomUUID()}.example`),
  ].map(({ answer }) => answer);
  // This team has no SSO connection.
  expect(answers[0].status).toBe(404);
  expect(answers[1]).toEqual(answers[0]);
  expect(answers[2]).toEqual(answers[0]);
  const bySlug = await timed('auth/sso/verify', { slug: team.slug });
  expect(bySlug.answer.status).toBe(422);
});
