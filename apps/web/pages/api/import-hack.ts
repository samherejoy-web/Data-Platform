// The SSO library loads these two packages by name at run time. The imports here keep them in
// the files of the build. The route itself has no use and answers 405.
import * as jose from 'jose';
import * as openidClient from 'openid-client';
import { api } from '@/lib/api';

export const packages = [jose, openidClient].length;

export default api({});
