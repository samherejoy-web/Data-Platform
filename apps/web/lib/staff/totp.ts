import {
  createCipheriv,
  createDecipheriv,
  createHash,
  createHmac,
  randomBytes,
  timingSafeEqual,
} from 'node:crypto';

// RFC 6238 with SHA-1, 6 digits and 30 seconds. Each authenticator app knows these values.
const STEP_SECONDS = 30;
const DIGITS = 6;

const ALPHABET = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';

export const toBase32 = (bytes: Buffer) => {
  const bits = Array.from(bytes, (byte) =>
    byte.toString(2).padStart(8, '0')
  ).join('');
  return (bits.match(/.{1,5}/g) ?? [])
    .map((part) => ALPHABET[parseInt(part.padEnd(5, '0'), 2)])
    .join('');
};

// RFC 4226 recommends 20 bytes.
export const newSecret = () => randomBytes(20);

export const stepOf = (time: Date) =>
  Math.floor(time.getTime() / 1000 / STEP_SECONDS);

export const codeAt = (secret: Buffer, step: number) => {
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(step));
  const digest = createHmac('sha1', secret).update(counter).digest();
  const start = digest[digest.length - 1] & 15;
  const number = digest.readUInt32BE(start) & 0x7fffffff;
  return String(number % 10 ** DIGITS).padStart(DIGITS, '0');
};

// Returns the newest time step that has this code, from one step before `now` to one step after.
export const findStep = (secret: Buffer, code: string, now: Date) => {
  if (!/^[0-9]{6}$/.test(code)) return undefined;
  const step = stepOf(now);
  return [step + 1, step, step - 1].filter((item) =>
    timingSafeEqual(Buffer.from(codeAt(secret, item)), Buffer.from(code))
  )[0];
};

export const setupAddress = (secret: Buffer, issuer: string, email: string) =>
  `otpauth://totp/${encodeURIComponent(issuer)}:${encodeURIComponent(email)}` +
  `?secret=${toBase32(secret)}&issuer=${encodeURIComponent(issuer)}` +
  `&algorithm=SHA1&digits=${DIGITS}&period=${STEP_SECONDS}`;

// Throws if the key is missing or has a different length. The message does not show the key.
export const checkTotpKey = () => {
  const key = process.env.PL_TOTP_KEY ?? '';
  if (!/^[0-9a-f]{64}$/i.test(key)) {
    throw new Error('Set PL_TOTP_KEY to 64 hexadecimal digits');
  }
  return Buffer.from(key, 'hex');
};

const CIPHER = 'aes-256-gcm';
const TAG = { authTagLength: 16 };

// The user ID is a part of the check. So a copy of the text in the row of another person fails.
export const encryptSecret = (secret: Buffer, userId: string) => {
  const iv = randomBytes(12);
  const cipher = createCipheriv(CIPHER, checkTotpKey(), iv, TAG);
  cipher.setAAD(Buffer.from(userId));
  const data = Buffer.concat([cipher.update(secret), cipher.final()]);
  return [iv, cipher.getAuthTag(), data]
    .map((part) => part.toString('base64url'))
    .join('.');
};

export const decryptSecret = (text: string, userId: string) => {
  const [iv, tag, data] = text
    .split('.')
    .map((part) => Buffer.from(part, 'base64url'));
  const decipher = createDecipheriv(CIPHER, checkTotpKey(), iv, TAG);
  decipher.setAAD(Buffer.from(userId));
  decipher.setAuthTag(tag);
  return Buffer.concat([decipher.update(data), decipher.final()]);
};

// Ten codes of 80 random bits. They are too long to guess, so a fast hash is enough.
export const newRecoveryCodes = () =>
  Array.from({ length: 10 }, () =>
    (toBase32(randomBytes(10)).toLowerCase().match(/.{4}/g) ?? []).join('-')
  );

export const hashRecoveryCode = (code: string) =>
  createHash('sha256')
    .update(code.toLowerCase().replace(/[\s-]/g, ''))
    .digest('hex');
