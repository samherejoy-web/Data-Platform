import { readFileSync } from 'node:fs';
import path from 'node:path';
import { randomUUID } from 'node:crypto';
import { Role } from '@prisma/client';
import { prisma } from '@/lib/prisma';
import { createTeam, createUser } from './core/support';

afterAll(() => prisma.$disconnect());

const file = path.join(
  process.cwd(),
  'prisma/migrations/20261225110000_small_letters_in_emails/migration.sql'
);

// The app cannot make these rows now, so the test makes them and runs the file again.
const migrate = async () => {
  const statements = readFileSync(file, 'utf8')
    .replace(/^--.*$/gm, '')
    .split(';')
    .filter((text) => text.trim());
  for (const statement of statements) await prisma.$executeRawUnsafe(statement);
};

it('makes the emails of accounts and invitations small', async () => {
  const [one, two] = [randomUUID(), randomUUID()];
  const add = (email: string) =>
    prisma.user.create({ data: { name: 'Ada', email } });
  await add(`Ada-${one}@A.example`);
  // These two would get the same email.
  await add(`Bob-${two}@a.example`);
  await add(`bob-${two}@a.example`);

  const team = await createTeam();
  const { id: invitedBy } = await createUser();
  const invite = (email: string) =>
    prisma.invitation.create({
      data: {
        teamId: team.id,
        invitedBy,
        role: Role.MEMBER,
        email,
        token: randomUUID(),
        expires: new Date(Date.now() + 60_000),
      },
    });
  await invite(`Ada-${one}@A.example`);
  await invite(`Bob-${two}@a.example`);
  await invite(`bob-${two}@a.example`);

  await migrate();
  const emails = async (id: string) =>
    (
      await prisma.user.findMany({
        where: { email: { contains: id } },
        select: { email: true },
      })
    )
      .map((row) => row.email)
      .sort();
  expect(await emails(one)).toEqual([`ada-${one}@a.example`]);
  expect(await emails(two)).toEqual([
    `Bob-${two}@a.example`,
    `bob-${two}@a.example`,
  ]);
  const invitations = await prisma.invitation.findMany({
    where: { teamId: team.id },
  });
  expect(invitations.map((row) => row.email).sort()).toEqual([
    `Bob-${two}@a.example`,
    `ada-${one}@a.example`,
    `bob-${two}@a.example`,
  ]);
});
