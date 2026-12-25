import { TeamInviteEmail } from '@/components/emailTemplates';
import type { Invitation, Team } from '@prisma/client';
import { render } from '@react-email/components';
import { currentBrand } from '../brand';
import env from '../env';
import { sendEmail } from './sendEmail';

export const sendTeamInviteEmail = async (
  team: Team,
  invitation: Invitation
) => {
  if (!invitation.email) {
    return;
  }

  const brand = await currentBrand();
  const subject = `You've been invited to join ${team.name} on ${brand.name}`;
  const invitationLink = `${env.appUrl}/invitations/${invitation.token}`;
  const html = await render(
    TeamInviteEmail({ brand, subject, invitationLink, teamName: team.name })
  );

  await sendEmail({ to: invitation.email, subject, html });
};
