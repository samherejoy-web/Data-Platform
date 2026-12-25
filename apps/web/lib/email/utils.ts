import env from '../env';
import blockedDomains from './freeEmailService.json';

// Returns the domain in small letters, or null if the address has an unusual form.
export const domainOf = (email: string) =>
  /^[^\s@"]+@([a-z0-9.-]+)$/i.exec(email)?.[1].toLowerCase() ?? null;

export const isEmailAllowed = (email: string) => {
  if (!env.disableNonBusinessEmailSignup) {
    return true;
  }

  const domain = domainOf(email);
  return domain !== null && !blockedDomains[domain];
};
