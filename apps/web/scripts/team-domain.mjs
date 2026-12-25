// Records that a mail domain belongs to a team. Only staff use this command, after they checked
// the domain with the customer. An identity provider of the team can then sign in the people of
// this domain, also people who have an account already.
//
// Usage: npm run team:domain -- <team slug> <domain>
// In the container: docker compose exec -e STAFF_NAME=NAME web node scripts/team-domain.mjs <team slug> <domain>
import { readFileSync } from 'node:fs';
import { userInfo } from 'node:os';
import { PrismaClient } from '@prisma/client';

const [slug, value = ''] = process.argv.slice(2);
const domain = value.toLowerCase();
const publicDomains = JSON.parse(
  readFileSync(
    new URL('../lib/email/freeEmailService.json', import.meta.url),
    'utf8'
  )
);
const prisma = new PrismaClient();

const confirm = async () => {
  if (
    !/^([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z][a-z0-9-]*[a-z0-9]$/.test(domain)
  )
    return 'Give a team slug and a domain. Example: acme acme.example';
  if (publicDomains[domain])
    return `${domain} is a public mail service. It cannot belong to a team.`;
  const team = await prisma.team.findUnique({ where: { slug } });
  if (!team) return `The team ${slug} does not exist.`;
  const existing = await prisma.teamDomain.findUnique({ where: { domain } });
  if (existing?.teamId === team.id) return undefined;
  if (existing) return `${domain} belongs to a different team.`;
  await prisma.teamDomain.create({
    data: {
      domain,
      teamId: team.id,
      confirmedBy: process.env.STAFF_NAME || userInfo().username,
    },
  });
};

const problem = await confirm().finally(() => prisma.$disconnect());
if (problem) {
  console.error(problem);
  process.exit(1);
}
console.log(`${domain} is confirmed for the team ${slug}.`);
