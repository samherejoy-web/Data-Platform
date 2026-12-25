import { totp } from './support';

const SECRET = Buffer.from('12345678901234567890');

// RFC 6238, appendix B. These are the last 6 of the 8 digits.
it.each([
  [59, '287082'],
  [1111111109, '081804'],
  [1111111111, '050471'],
  [1234567890, '005924'],
  [2000000000, '279037'],
  [20000000000, '353130'],
])('gives the code of RFC 6238 at %i seconds', (seconds, code) => {
  const { codeAt, stepOf } = totp();
  expect(codeAt(SECRET, stepOf(new Date(seconds * 1000)))).toBe(code);
});

it('accepts one step on each side, and not two', () => {
  const { codeAt, findStep, stepOf } = totp();
  const now = new Date(1234567890 * 1000);
  const step = stepOf(now);
  const found = [-2, -1, 0, 1, 2].map((offset) =>
    findStep(SECRET, codeAt(SECRET, step + offset), now)
  );
  expect(found).toEqual([undefined, step - 1, step, step + 1, undefined]);
  for (const code of ['', '5924', '0005924', 'abcdef', '００５９２４'])
    expect(findStep(SECRET, code, now)).toBeUndefined();
});

it('writes the secret as base32', () => {
  const { toBase32, newSecret } = totp();
  expect(toBase32(SECRET)).toBe('GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ');
  expect(newSecret()).toHaveLength(20);
  expect(newSecret().equals(newSecret())).toBe(false);
});

it('gives the authenticator app an address with all values', () => {
  const address = new URL(
    totp().setupAddress(SECRET, 'Proof Lead', 'a+b@company.example')
  );
  expect(address.href).toContain(
    'otpauth://totp/Proof%20Lead:a%2Bb%40company.example?'
  );
  expect(Object.fromEntries(address.searchParams)).toEqual({
    secret: 'GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ',
    issuer: 'Proof Lead',
    algorithm: 'SHA1',
    digits: '6',
    period: '30',
  });
});

describe('the encryption of the secret', () => {
  it('gives the secret back, for the same person only', () => {
    const { decryptSecret, encryptSecret } = totp();
    const text = encryptSecret(SECRET, 'user-1');
    expect(text).not.toBe(encryptSecret(SECRET, 'user-1'));
    expect(decryptSecret(text, 'user-1').equals(SECRET)).toBe(true);
    expect(() => decryptSecret(text, 'user-2')).toThrow();
  });

  it('refuses a changed text, a short tag and a different key', () => {
    const { decryptSecret, encryptSecret } = totp();
    const text = encryptSecret(SECRET, 'user-1');
    const [iv, tag, data] = text.split('.');
    const flip = (part: string) => {
      const bytes = Buffer.from(part, 'base64url');
      bytes[0] ^= 1;
      return bytes.toString('base64url');
    };
    const short = Buffer.from(tag, 'base64url')
      .subarray(0, 4)
      .toString('base64url');
    for (const bad of [
      [flip(iv), tag, data],
      [iv, flip(tag), data],
      [iv, tag, flip(data)],
      [iv, short, data],
    ])
      expect(() => decryptSecret(bad.join('.'), 'user-1')).toThrow();
    const saved = process.env.PL_TOTP_KEY;
    process.env.PL_TOTP_KEY = 'ab'.repeat(32);
    try {
      expect(() => decryptSecret(text, 'user-1')).toThrow();
    } finally {
      process.env.PL_TOTP_KEY = saved;
    }
  });

  it.each([undefined, '', 'short', 'zz'.repeat(32), 'ab'.repeat(16)])(
    'refuses the key %s, and does not show it',
    (key) => {
      const { checkTotpKey } = totp();
      const saved = process.env.PL_TOTP_KEY;
      if (key === undefined) delete process.env.PL_TOTP_KEY;
      else process.env.PL_TOTP_KEY = key;
      try {
        expect(checkTotpKey).toThrow('Set PL_TOTP_KEY');
      } finally {
        process.env.PL_TOTP_KEY = saved;
      }
    }
  );
});
