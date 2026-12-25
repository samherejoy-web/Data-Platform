import type { Prisma, StaffRole } from '@prisma/client';
import type {
  GetServerSidePropsContext,
  GetServerSidePropsResult,
  NextApiRequest,
} from 'next';
import { api } from '../api';
import { ApiError } from '../errors';
import { prisma } from '../prisma';
import { readSession } from '../session';

// `missing`: no second factor is set. `needed`: this login session needs a code.
export type SecondFactor = 'missing' | 'needed' | 'active';

export type Staff = {
  userId: string;
  sessionId: string;
  role: StaffRole;
  secondFactor: SecondFactor;
  activeUntil: Date | null;
};

// Staff with an active second factor.
export type StaffSession = Staff & { activeUntil: Date };

type Request = Pick<NextApiRequest, 'headers' | 'cookies'>;

// Reads the role and the second factor from the database each time. So a change of the role, a
// disabled person and the end of a session apply to the next request.
export const findStaff = async (
  db: Prisma.TransactionClient,
  sessionId: string
): Promise<Staff | null> => {
  const [row] = await db.$queryRaw<Staff[]>`
    SELECT m."userId", l."id" AS "sessionId", m."role"::text AS "role",
      s."expiresAt" AS "activeUntil",
      CASE WHEN m."totpConfirmedAt" IS NULL THEN 'missing'
        WHEN s."sessionId" IS NULL THEN 'needed'
        ELSE 'active' END AS "secondFactor"
    FROM "Session" l
    JOIN "StaffMember" m ON m."userId" = l."userId" AND m."disabledAt" IS NULL
    LEFT JOIN "StaffSession" s ON s."sessionId" = l."id"
      AND s."expiresAt" > clock_timestamp() AND m."totpConfirmedAt" IS NOT NULL
    WHERE l."id" = ${sessionId}`;
  return row ?? null;
};

// The clock of the database, and not of this server.
export const databaseTime = async (db: Prisma.TransactionClient) => {
  const [{ now }] = await db.$queryRaw<{ now: Date }[]>`
    SELECT clock_timestamp() AS "now"`;
  return now;
};

export const readStaff = async (req: Request) => {
  const session = await readSession(req);
  return session ? findStaff(prisma, session.id) : null;
};

const notFound = () => new ApiError(404, 'Not found.');

export const checkStaff = (staff: Staff | null, roles: StaffRole[]) => {
  if (!staff) throw notFound();
  if (roles.length && !roles.includes(staff.role)) {
    throw new ApiError(403, 'Your role does not allow this.');
  }
  if (staff.secondFactor !== 'active') {
    throw new ApiError(
      403,
      'Use two-factor login to continue.',
      'mfa_required'
    );
  }
  return staff as StaffSession;
};

// Needs an active second factor. Without roles, each staff role passes.
export const requireStaff = async (
  req: Request,
  _res: unknown,
  ...roles: StaffRole[]
) => checkStaff(await readStaff(req), roles);

// Only for the setup and the check of a code, and for the own state.
export const requireStaffLogin = async (req: Request) => {
  const staff = await readStaff(req);
  if (!staff) throw notFound();
  return staff;
};

// Makes a staff route. A person who is not staff gets the same 404 for each method, as if the
// route does not exist. This does not check the second factor: use requireStaff in the route.
export const staffApi = (methods: Parameters<typeof api>[0]) =>
  api(methods, { enabled: async (req) => Boolean(await readStaff(req)) });

// What the browser can know.
export const staffState = ({ role, secondFactor, activeUntil }: Staff) => ({
  role,
  secondFactor,
  activeUntil: activeUntil?.toISOString() ?? null,
});

export type StaffPageProps = {
  staff: ReturnType<typeof staffState>;
  // With null, the page makes no request for the login session.
  session: null;
};

type Page = Pick<GetServerSidePropsContext, 'req'>;
type Result = GetServerSidePropsResult<StaffPageProps>;

const pageFor = (staff: Staff | null): Result =>
  staff
    ? { props: { staff: staffState(staff), session: null } }
    : { notFound: true };

// The getServerSideProps of a staff page. A wrong role gets 404. Without roles, each one passes.
export const staffPage =
  (...roles: StaffRole[]) =>
  async ({ req }: Page): Promise<Result> => {
    const staff = await readStaff(req);
    if (staff && staff.secondFactor !== 'active') {
      return {
        redirect: { destination: '/admin/security', permanent: false },
      };
    }
    const allowed = staff && (!roles.length || roles.includes(staff.role));
    return pageFor(allowed ? staff : null);
  };

// The only staff page that opens without a second factor.
export const securityPage = async ({ req }: Page): Promise<Result> =>
  pageFor(await readStaff(req));
