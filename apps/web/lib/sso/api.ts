import { api } from '@/lib/api';
import env from '@/lib/env';

// For the routes of the SSO library. An identity provider or our own server calls them, so they
// accept each origin. They do not exist when single sign-on is off.
export const ssoApi = (methods: Parameters<typeof api>[0]) =>
  api(methods, { anyOrigin: true, enabled: () => env.teamFeatures.sso });
