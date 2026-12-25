/* eslint-disable i18next/no-literal-string -- only staff see this, in English */
import { type FormEvent, useEffect, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Field } from '@/components/ui/field';
import { Input } from '@/components/ui/input';
import type { StaffPageProps } from '@/lib/staff/guard';

const FAILED = 'This did not work. Try again.';

const post = async (name: string, body: object) => {
  const response = await fetch(`/api/staff/second-factor/${name}`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(body),
  });
  const { data, error } = await response.json();
  if (!response.ok) throw new Error(error.message);
  return data;
};

// Runs one request at a time and keeps the text of its error.
const useRequest = () => {
  const running = useRef(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const run = async (work: () => Promise<void>) => {
    if (running.current) return;
    running.current = true;
    setBusy(true);
    setError('');
    try {
      await work();
    } catch (problem) {
      setError((problem as Error).message || FAILED);
    } finally {
      running.current = false;
      setBusy(false);
    }
  };
  return { busy, error, run };
};

// The page reads the new state from the server.
const reload = () => window.location.reload();

const CodeForm = ({
  label,
  hint,
  onCode,
}: {
  label: string;
  hint: string;
  onCode: (code: string) => Promise<void>;
}) => {
  const [code, setCode] = useState('');
  const { busy, error, run } = useRequest();
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (error) input.current?.focus();
  }, [error]);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    void run(() => onCode(code));
  };
  return (
    <form onSubmit={submit} className="grid max-w-sm gap-4">
      <Field label="Code" hint={hint} error={error}>
        {(props) => (
          <Input
            {...props}
            ref={input}
            value={code}
            onChange={(event) => setCode(event.target.value)}
            autoComplete="one-time-code"
            autoCapitalize="none"
            spellCheck={false}
            maxLength={40}
          />
        )}
      </Field>
      <div>
        <Button type="submit" variant="primary" busy={busy}>
          {label}
        </Button>
      </div>
    </form>
  );
};

const Setup = () => {
  const [setup, setSetup] = useState<{ secret: string; qr: string }>();
  const [codes, setCodes] = useState<string[]>();
  const [password, setPassword] = useState('');
  const { busy, error, run } = useRequest();
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (error) input.current?.focus();
  }, [error]);
  const heading = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    if (codes) heading.current?.focus();
  }, [codes]);

  if (codes) {
    return (
      <Card
        title={
          <span ref={heading} tabIndex={-1}>
            Save your recovery codes
          </span>
        }
        description={
          'Each code works one time, if you do not have your phone. ' +
          'You cannot see them again.'
        }
        footer={
          <Button variant="primary" onClick={reload}>
            I saved the codes
          </Button>
        }
      >
        <ul className="grid gap-1 font-mono sm:grid-cols-2">
          {codes.map((code) => (
            <li key={code}>{code}</li>
          ))}
        </ul>
      </Card>
    );
  }
  if (setup) {
    return (
      <Card
        title="Scan the QR code"
        description={'Use an authenticator app on your phone.'}
      >
        {/* A data address needs no request, so the secret stays in this page. */}
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img
          src={`data:image/svg+xml,${encodeURIComponent(setup.qr)}`}
          alt="QR code for the authenticator app"
          width={220}
          height={220}
        />
        <p className="mb-4 mt-3">
          Or type this key in the app:{' '}
          <code data-testid="totp-secret" className="break-all">
            {setup.secret.match(/.{4}/g)?.join(' ')}
          </code>
        </p>
        <CodeForm
          label="Confirm"
          hint="The 6 digits that the app shows."
          onCode={async (code) =>
            setCodes((await post('confirm', { code })).recoveryCodes)
          }
        />
      </Card>
    );
  }
  return (
    <Card
      title="Set up the second factor"
      description={'You need it for all other staff pages.'}
    >
      <form
        onSubmit={(event) => {
          event.preventDefault();
          void run(async () => {
            setSetup(await post('start', { password }));
            setPassword('');
          });
        }}
        className="grid max-w-sm gap-4"
      >
        <Field label="Your password" error={error}>
          {(props) => (
            <Input
              {...props}
              ref={input}
              type="password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              autoComplete="current-password"
            />
          )}
        </Field>
        <div>
          <Button type="submit" variant="primary" busy={busy}>
            Start the setup
          </Button>
        </div>
      </form>
    </Card>
  );
};

export const SecondFactor = ({ staff }: Pick<StaffPageProps, 'staff'>) => (
  <>
    <h1 className="mb-[18px] text-[21px] font-semibold">Security</h1>
    <div className="max-w-2xl">
      {staff.secondFactor === 'missing' && <Setup />}
      {staff.secondFactor === 'needed' && (
        <Card title="Enter your second factor">
          <CodeForm
            label="Continue"
            hint="The 6 digits of your authenticator app, or a recovery code."
            onCode={async (code) => {
              await post('check', { code });
              reload();
            }}
          />
        </Card>
      )}
      {staff.activeUntil && (
        <Card
          title="The second factor is active"
          description={
            // UTC, so the server and the browser write the same text.
            `It ends at ${staff.activeUntil.slice(0, 16).replace('T', ' ')} UTC, or when you sign out.`
          }
        />
      )}
    </div>
  </>
);
