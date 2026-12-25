import { api } from '@/lib/api';
import {
  deleteMemberSchema,
  updateMemberSchema,
  validateWithSchema,
} from '@/lib/zod';
import {
  changeTeamMember,
  getTeamMembers,
  throwIfNoTeamAccess,
} from 'models/team';
import { throwIfNotAllowed } from 'models/user';

export default api({
  GET: async (req, res) => {
    const member = await throwIfNoTeamAccess(req, res);
    throwIfNotAllowed(member, 'team_member', 'read');
    res.json({ data: await getTeamMembers(member.team.slug) });
  },

  // Remove a member from the team
  DELETE: async (req, res) => {
    const member = await throwIfNoTeamAccess(req, res);
    throwIfNotAllowed(member, 'team_member', 'delete');
    const { memberId } = validateWithSchema(deleteMemberSchema, req.query);
    await changeTeamMember(member.teamId, memberId, null, member.userId);
    res.json({ data: {} });
  },

  // Leave a team
  PUT: async (req, res) => {
    const member = await throwIfNoTeamAccess(req, res);
    throwIfNotAllowed(member, 'team', 'leave');
    await changeTeamMember(member.teamId, member.userId, null);
    res.json({ data: {} });
  },

  // Update the role of a member
  PATCH: async (req, res) => {
    const member = await throwIfNoTeamAccess(req, res);
    throwIfNotAllowed(member, 'team_member', 'update');
    const { memberId, role } = validateWithSchema(updateMemberSchema, req.body);
    res.json({
      data: await changeTeamMember(
        member.teamId,
        memberId,
        role,
        member.userId
      ),
    });
  },
});
