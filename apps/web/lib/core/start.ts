import { installPathGuard } from './path-guard';
import { checkSigningKey } from './token';
import { checkTotpKey } from '../staff/totp';

export const start = async () => {
  try {
    await checkSigningKey();
  } catch {
    // The cause can hold a part of the key.
    console.error('PL_TOKEN_PRIVATE_KEY is missing or is not an Ed25519 key.');
    process.exit(1);
  }
  try {
    checkTotpKey();
  } catch (error) {
    console.error((error as Error).message);
    process.exit(1);
  }
  installPathGuard();
};
