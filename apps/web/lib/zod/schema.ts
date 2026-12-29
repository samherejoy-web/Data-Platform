import { StaffRole } from '@prisma/client';
import { z } from 'zod';
import { maxLengthPolicies } from '../common';
import { slugify } from '../server-common';
import {
  teamName,
  slug,
  domain,
  email,
  password,
  token,
  role,
  sentViaEmail,
  domains,
  sessionId,
  recaptchaToken,
  priceId,
  quantity,
  memberId,
  inviteToken,
  sentViaEmailString,
  invitationId,
  name,
  image,
} from './primitives';

export const teamSlugSchema = z.object({
  slug,
});

export const updateTeamSchema = z.object({
  name: teamName,
  // Without letters or numbers, nothing is left for the address of the team.
  slug: slug
    .transform((slug) => slugify(slug))
    .refine(
      (slug) => slug.length >= 3,
      'Slug must have at least 3 letters or numbers from a to z'
    ),
  domain,
});

export const createTeamSchema = z.object({
  name: teamName,
});

export const updateAccountSchema = z.object({
  email: email.optional(),
  name: name().optional(),
  image: image.optional(),
});

export const updatePasswordSchema = z.object({
  currentPassword: password,
  newPassword: password,
});

// The password can be wrong here, so its message must not show our rules.
export const loginSchema = z.object({
  email,
  password: z.string('Password is required').min(1).max(200),
  recaptchaToken: recaptchaToken.optional(),
});

export const joinSchema = z.object({
  name: name(),
  password,
  // Only a person without an invitation gives a team, and only an invitation by email has the email.
  email: email.optional().or(z.literal('')),
  team: teamName.optional(),
  inviteToken: inviteToken.optional(),
  recaptchaToken: recaptchaToken.optional(),
});

export const emailSchema = z.object({ email });

export const resetPasswordSchema = z.object({
  password,
  token,
  // Only after two sign-ups. See pages/api/auth/reset-password.ts.
  name: name().optional(),
});

export const confirmEmailSchema = z.object({ token });

export const inviteSchema = z.object({
  // The form for a link does not send an email.
  email: email.optional(),
  role,
  sentViaEmail,
  domains,
});

export const deleteSessionSchema = z.object({
  id: sessionId,
});

export const forgotPasswordSchema = z.object({
  email,
  recaptchaToken: recaptchaToken.optional(),
});

export const checkoutSessionSchema = z.object({
  price: priceId,
  quantity: quantity.optional(),
});

export const updateMemberSchema = z.object({
  role,
  memberId,
});

export const acceptInvitationSchema = z.object({
  inviteToken,
});

export const getInvitationSchema = z.object({
  token: inviteToken,
});

export const getInvitationsSchema = z.object({
  sentViaEmail: sentViaEmailString,
});

export const deleteInvitationSchema = z.object({
  id: invitationId,
});

export const deleteMemberSchema = z.object({
  memberId,
});

export const directorySchema = z.object({
  name: name(100),
  type: z.string().max(100),
});

export const updateDirectorySchema = z.object({
  name: name(100).optional(),
  deactivated: z.boolean().optional(),
});

// First the code of the identity provider, then the ticket after the person agreed.
export const idpLoginSchema = z.union([
  z.object({ code: z.string().min(1).max(200) }),
  z.object({ ticket: z.string().min(1).max(300) }),
]);

export const staffSetupSchema = z.object({
  password: z
    .string('Enter your password.')
    .min(1, 'Enter your password.')
    .max(maxLengthPolicies.password),
});

export const staffCodeSchema = z.object({
  code: z.string('Enter a code.').trim().min(1, 'Enter a code.').max(40),
});

export const staffReasonSchema = z.object({
  reason: z
    .string('Give a reason.')
    .trim()
    .min(5, 'Give a reason of 5 characters or more.')
    .max(500),
});

// One change for each request, so the history has one row for each change.
export const staffChangeSchema = staffReasonSchema
  .extend({
    role: z.enum(StaffRole, 'Give a valid role.').optional(),
    disabled: z.boolean().optional(),
  })
  .refine(
    ({ role, disabled }) => (role === undefined) !== (disabled === undefined),
    'Give a role, or the value "disabled".'
  );

// The filters of the list of staff events. The audit list of the core service has the same ones.
export const staffEventsSchema = z.object({
  actor: z.string().max(200).optional(),
  action: z.string().max(200).optional(),
  from: z.iso.datetime('Give a time in UTC.').optional(),
  to: z.iso.datetime('Give a time in UTC.').optional(),
  cursor: z.coerce
    .number('This value is not valid.')
    .int('This value is not valid.')
    .positive('This value is not valid.')
    .max(2 ** 31 - 1, 'This value is not valid.')
    .optional(),
});
