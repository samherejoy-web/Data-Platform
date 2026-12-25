import type { Invitation } from '@prisma/client';
import { afterReply, api } from '@/lib/api';
import { sendTeamInviteEmail } from '@/lib/email/sendTeamInviteEmail';
import { domainOf, isEmailAllowed } from '@/lib/email/utils';
import { ApiError } from '@/lib/errors';
import { limit } from '@/lib/limits';
import { prisma } from '@/lib/prisma';
import { throwIfCannotGive } from '@/lib/rbac';
import { requireSession } from '@/lib/session';
import {
  acceptInvitationSchema,
  deleteInvitationSchema,
  getInvitationsSchema,
  inviteSchema,
  validateWithSchema,
} from '@/lib/zod';
import {
  createInvitation,
  deleteInvitation,
  getInvitation,
  getInvitations,
  getOpenInvitation,
} from 'models/invitation';
import { addTeamMember, lockTeam, throwIfNoTeamAccess } from 'models/team';
import { throwIfNotAllowed } from 'models/user';

export default api({
  GET: async (req, res) => {
    const member = await throwIfNoTeamAccess(req, res);
    throwIfNotAllowed(member, 'team_invitation', 'read');
    const { sentViaEmail } = validateWithSchema(
      getInvitationsSchema,
      req.query
    );
    res.json({
      data: await getInvitations(
        member.teamId,
        sentViaEmail === 'true',
        member.role
      ),
    });
  },

  // Invite a user to a team
  POST: async (req, res) => {
    const member = await throwIfNoTeamAccess(req, res);
    throwIfNotAllowed(member, 'team_invitation', 'create');
    const { email, role, sentViaEmail, domains } = validateWithSchema(
      inviteSchema,
      req.body
    );
    throwIfCannotGive(member.role, role);
    await limit(req, res, 'invite', member.userId);

    // The role can change after the check above, so check it again with the lock.
    const create = (
      data: Pick<Invitation, 'email' | 'sentViaEmail' | 'allowedDomains'>
    ) =>
      prisma.$transaction(async (tx) => {
        await lockTeam(tx, member.teamId);
        const now = await tx.teamMember.findUnique({
          where: { id: member.id },
        });
        if (!now) throw new ApiError(404, 'Not found.');
        throwIfNotAllowed(now, 'team_invitation', 'create');
        throwIfCannotGive(now.role, role);
        return createInvitation({ ...common, ...data }, tx);
      });
    const common = { teamId: member.teamId, invitedBy: member.userId, role };
    if (!sentViaEmail) {
      await create({
        email: null,
        sentViaEmail: false,
        allowedDomains: domains
          ? domains.split(',').map((domain) => domain.trim().toLowerCase())
          : [],
      });
      res.status(204).end();
      return;
    }

    if (!email) {
      throw new ApiError(422, 'Email is required', undefined, {
        email: 'Email is required',
      });
    }
    if (!isEmailAllowed(email)) {
      throw new ApiError(
        400,
        'It seems you entered a non-business email. Invitations can only be sent to work emails.'
      );
    }
    const where = { teamId: member.teamId };
    if (await prisma.teamMember.count({ where: { ...where, user: { email } } }))
      throw new ApiError(400, 'This user is already a member of the team.');
    if (await prisma.invitation.count({ where: { ...where, email } }))
      throw new ApiError(400, 'An invitation already exists for this email.');

    const invitation = await create({
      email,
      sentViaEmail: true,
      allowedDomains: [],
    });
    res.status(204).end();
    afterReply(() => sendTeamInviteEmail(member.team, invitation));
  },

  // Cancel an invitation
  DELETE: async (req, res) => {
    const member = await throwIfNoTeamAccess(req, res);
    throwIfNotAllowed(member, 'team_invitation', 'delete');
    const { id } = validateWithSchema(deleteInvitationSchema, req.query);
    const invitation = await getInvitation({ id });
    if (invitation.teamId !== member.teamId) {
      throw new ApiError(404, 'Not found.');
    }
    throwIfCannotGive(member.role, invitation.role);
    await deleteInvitation({ id });
    res.json({ data: {} });
  },

  // Accept an invitation. The person is not a member yet.
  PUT: async (req, res) => {
    const { user } = await requireSession(req, res);
    const { inviteToken } = validateWithSchema(
      acceptInvitationSchema,
      req.body
    );
    await limit(req, res, 'invitation');
    const invitation = await getOpenInvitation(inviteToken);
    const email = (user.email ?? '').toLowerCase();

    // Make sure the user is logged in with the invited email address (Join via email)
    if (invitation.sentViaEmail && invitation.email?.toLowerCase() !== email) {
      throw new ApiError(
        400,
        'You must be logged in with the email address you were invited with.'
      );
    }

    // Make sure the user is logged in with an allowed domain (Join via link)
    if (
      !invitation.sentViaEmail &&
      invitation.allowedDomains.length &&
      !invitation.allowedDomains.includes(domainOf(email) ?? '')
    ) {
      throw new ApiError(
        400,
        'You must be logged in with an email address from an allowed domain.'
      );
    }

    await prisma.$transaction(async (tx) => {
      await lockTeam(tx, invitation.teamId);
      // The lock of this row makes a cancel wait. No row means that somebody cancelled it.
      const open = await tx.$queryRaw<unknown[]>`
        SELECT 1 FROM "Invitation" WHERE "id" = ${invitation.id} FOR UPDATE`;
      if (!open.length) throw new ApiError(404, 'Not found.');
      await addTeamMember(invitation.teamId, user.id, invitation.role, tx);
      if (invitation.sentViaEmail) {
        await tx.invitation.delete({ where: { id: invitation.id } });
      }
    });
    res.status(204).end();
  },
});
