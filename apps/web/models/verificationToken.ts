import { prisma } from '@/lib/prisma';
import { generateToken } from '@/lib/server-common';
import { VerificationToken } from '@prisma/client';

export const createVerificationToken = async ({
  identifier,
  expires,
}: Pick<VerificationToken, 'identifier' | 'expires'>) => {
  return await prisma.verificationToken.create({
    data: {
      identifier,
      expires,
      token: generateToken(),
    },
  });
};
