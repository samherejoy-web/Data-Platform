import { Prisma } from '@prisma/client';
import { afterReply, api } from '@/lib/api';
import { hashPassword } from '@/lib/auth';
import { sendAccountExistsEmail } from '@/lib/email/sendAccountExistsEmail';
import { sendConfirmation } from '@/lib/email/sendVerificationEmail';
import { isEmailAllowed } from '@/lib/email/utils';
import env from '@/lib/env';
import { ApiError } from '@/lib/errors';
import { limit } from '@/lib/limits';
import { validateRecaptcha } from '@/lib/recaptcha';
import { joinSchema, validateWithSchema } from '@/lib/zod';
import { getOpenInvitation } from 'models/invitation';
import { createFirstTeam } from 'models/team';
import { createUser, getUser } from 'models/user';

const fieldError = (field: string, message: string) =>
  new ApiError(422, message, undefined, { [field]: message });

// Returns null if the email has an account already.
const createNewUser = async (data: Parameters<typeof createUser>[0]) => {
  if (await getUser({ email: data.email })) return null;
  try {
    return await createUser(data);
  } catch (error) {
    if (
      error instanceof Prisma.PrismaClientKnownRequestError &&
      error.code === 'P2002'
    ) {
      return null;
    }
    throw error;
  }
};

const sendMail = async (email: string, isNew: boolean) => {
  const user = await getUser({ email });
  if (!user) return;
  if (env.confirmEmail && !user.emailVerified) {
    await sendConfirmation(user);
  } else if (!isNew) {
    await sendAccountExistsEmail(email);
  }
};

export default api({
  POST: async (req, res) => {
    const input = validateWithSchema(joinSchema, req.body);
    const { name, password, team, inviteToken, recaptchaToken } = input;
    await limit(req, res, 'join', input.email);
    await validateRecaptcha(recaptchaToken);

    const invitation = inviteToken
      ? await getOpenInvitation(inviteToken)
      : null;
    // Only an invitation by email shows that the person owns the address.
    const isConfirmed = Boolean(invitation?.sentViaEmail);
    const email = isConfirmed ? invitation?.email : input.email;

    if (!email) {
      throw fieldError('email', 'Email is required');
    }
    if (!invitation && !team) {
      throw fieldError('team', 'Team name is required');
    }
    if (!isEmailAllowed(email)) {
      throw fieldError('email', 'Use your work email.');
    }

    const user = await createNewUser({
      name,
      email,
      password: await hashPassword(password),
      emailVerified: isConfirmed ? new Date() : null,
    });
    if (user && !invitation) {
      await createFirstTeam(user.id, team as string);
    }

    // The answer is the same for an existing account. Only the owner of the address gets a mail
    // that shows it.
    res
      .status(201)
      .json({ data: { confirmEmail: env.confirmEmail && !isConfirmed } });
    afterReply(() => sendMail(email, Boolean(user)));
  },
});
