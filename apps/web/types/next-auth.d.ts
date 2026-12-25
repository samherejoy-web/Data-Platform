import type { DefaultSession } from 'next-auth';

declare module 'next-auth' {
  /**
   * Returned by `useSession`, `getSession` and received as a prop on the `SessionProvider` React Context
   */
  interface Session {
    // The ID of the row in the table Session.
    id: string;
    user: DefaultSession['user'] & {
      id: string;
    };
  }
}
