/* eslint-disable i18next/no-literal-string -- only staff see this, in English */
import { useEffect, useRef, useState } from 'react';
import { Alert } from '@/components/shared';
import { BrandMark } from '@/components/shell/AppShell';
import {
  BrandProvider,
  checkBrand,
  contrast,
} from '@/components/shell/BrandProvider';
import { Button, buttonClass } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { DataTable } from '@/components/ui/data-table';
import { Field } from '@/components/ui/field';
import { Input } from '@/components/ui/input';
import { PageState } from '@/components/ui/page-state';
import { toast } from '@/components/ui/toast';
import {
  type BrandOverview,
  type BrandRow,
  type BrandValues,
  valuesOf,
} from '@/lib/admin/brand';
import { useCore } from '@/lib/admin/data';
import { showTime } from '@/lib/admin/format';
import {
  RequestError,
  core,
  isConflict,
  textOf,
  uploadAsset,
} from '@/lib/admin/request';
import { AdminPage, Conflict, LoadError } from './AdminPage';
import { StaffConfirm } from './StaffConfirm';
import { useUnsaved } from './useUnsaved';

// Only staff can read the files of a draft.
const DRAFT_ASSETS = '/api/core/v1/admin/brand/assets';
const HEX = /^#[0-9a-f]{6}$/i;
// --p1, the background of a secondary button.
const SECONDARY = '#201a17';

type Name = keyof BrandValues;
type Errors = Partial<Record<Name, string>>;

const texts: { name: Name; label: string; hint?: string; type?: string }[] = [
  { name: 'support_email', label: 'Support email', type: 'email' },
  {
    name: 'sender_name',
    label: 'Sender name',
    hint: 'The name in our emails.',
  },
  { name: 'sender_email', label: 'Sender email', type: 'email' },
  { name: 'terms_url', label: 'Terms address', hint: 'https only' },
  { name: 'privacy_url', label: 'Privacy address', hint: 'https only' },
  { name: 'custom_domain', label: 'Own domain', hint: 'app.example.com' },
];

const files: { name: Name; label: string; light?: boolean }[] = [
  { name: 'logo_dark_key', label: 'Logo for dark areas' },
  { name: 'logo_light_key', label: 'Logo for light areas', light: true },
  { name: 'favicon_key', label: 'Browser icon' },
];

const Color = ({
  label,
  value,
  error,
  onChange,
}: {
  label: string;
  value: string;
  error?: string;
  onChange: (value: string) => void;
}) => (
  <Field label={label} error={error}>
    {(props) => (
      <span className="flex gap-2">
        <Input
          {...props}
          value={value}
          autoCapitalize="none"
          spellCheck={false}
          onChange={(event) => onChange(event.target.value)}
        />
        <input
          type="color"
          aria-label={`Pick: ${label}`}
          value={HEX.test(value) ? value.toLowerCase() : '#000000'}
          onChange={(event) => onChange(event.target.value)}
          className="h-[38px] w-12 shrink-0 cursor-pointer rounded-[7px] border border-lc bg-bg p-1"
        />
      </span>
    )}
  </Field>
);

const Upload = ({
  label,
  light,
  assetKey,
  error,
  onKey,
  onError,
}: {
  label: string;
  light?: boolean;
  assetKey: string | null;
  error?: string;
  onKey: (key: string | null) => void;
  onError: (text: string) => void;
}) => {
  const [busy, setBusy] = useState(false);
  // For a screen reader. The focus is not on the field when the upload ends.
  const [status, setStatus] = useState('');
  const input = useRef<HTMLInputElement>(null);
  const upload = async (file: File) => {
    setBusy(true);
    setStatus('The upload runs.');
    try {
      onKey((await uploadAsset(file)).key);
      setStatus('The file is uploaded.');
    } catch (problem) {
      onError(textOf(problem));
      setStatus(`${label}: ${textOf(problem)}`);
    } finally {
      setBusy(false);
      // The same file can be sent again after a correction.
      if (input.current) input.current.value = '';
    }
  };
  return (
    <div>
      <p role="status" className="sr-only">
        {status}
      </p>
      <Field
        label={label}
        hint={
          busy ? 'The upload runs…' : 'SVG, PNG, JPG or WebP, 512 KB at most.'
        }
        error={error}
      >
        {(props) => (
          <Input
            {...props}
            ref={input}
            type="file"
            accept="image/svg+xml,image/png,image/jpeg,image/webp"
            className="py-1.5 text-sm file:mr-3 file:rounded file:border-0 file:bg-p2 file:px-2 file:py-0.5 file:text-ink"
            onChange={(event) => {
              const file = event.target.files?.[0];
              if (file && !busy) void upload(file);
            }}
          />
        )}
      </Field>
      {assetKey && (
        <div className="mt-2 flex items-center gap-3">
          <span
            className={`inline-flex rounded-[7px] border border-ln p-2 ${light ? 'bg-ink' : 'bg-bg'}`}
          >
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              src={`${DRAFT_ASSETS}/${assetKey}`}
              alt={`${label}, now`}
              className="max-h-7 max-w-40 object-contain"
            />
          </span>
          <Button
            onClick={() => {
              onKey(null);
              // This button goes away.
              input.current?.focus();
            }}
          >
            Remove
            <span className="sr-only">{`: ${label}`}</span>
          </Button>
        </div>
      )}
    </div>
  );
};

/** Only samples. The controls do nothing, so the keyboard does not stop at them. */
const Preview = ({ values }: { values: BrandValues }) => {
  const shown = checkBrand(values);
  const pairIsUsed =
    shown.accent === values.accent.toLowerCase() &&
    shown.accentInk === values.accent_ink.toLowerCase();
  return (
    <Card title="Preview">
      {!pairIsUsed && (
        <p className="mb-3 text-warn">
          The two colours are not valid or are hard to read together. The
          preview shows the ProofLead colours.
        </p>
      )}
      <div className="overflow-hidden rounded-xl border border-ln">
        <BrandProvider brand={values} assets={DRAFT_ASSETS}>
          <div className="flex min-h-14 min-w-0 items-center border-b border-ln bg-p1 px-[18px] text-[17px] font-semibold">
            <BrandMark />
          </div>
          <div className="space-y-4 p-[18px]">
            <p>
              This is a text with <span className="ui-link">a link</span>.
            </p>
            <div className="flex flex-wrap gap-2">
              <span className={buttonClass('primary')}>Main action</span>
              <span className={buttonClass('secondary')}>Other action</span>
            </div>
          </div>
        </BrandProvider>
      </div>
    </Card>
  );
};

const Editor = ({
  overview,
  onOverview,
}: {
  overview: BrandOverview;
  onOverview: (overview?: BrandOverview) => Promise<BrandOverview | undefined>;
}) => {
  // The brand that the person sees. Its version goes with the save, so a colleague's change
  // gives a conflict.
  const [base, setBase] = useState(overview);
  const present = base.draft ?? base.published;
  const [values, setValues] = useState(() => valuesOf(present));
  const [errors, setErrors] = useState<Errors>({});
  const [problem, setProblem] = useState('');
  const [conflict, setConflict] = useState(false);
  const [busy, setBusy] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [restoring, setRestoring] = useState<BrandRow | null>(null);
  // Counts the failed saves, so that the focus moves only after a save.
  const [failures, setFailures] = useState(0);
  const area = useRef<HTMLDivElement>(null);
  const changed = JSON.stringify(values) !== JSON.stringify(valuesOf(present));
  useUnsaved(changed);

  useEffect(() => {
    if (failures)
      area.current?.querySelector<HTMLElement>('[aria-invalid=true]')?.focus();
  }, [failures]);

  const set = (name: Name, value: string | null) => {
    setValues((old) => ({ ...old, [name]: value }));
    setErrors((old) => {
      const next = { ...old, [name]: undefined };
      // One error is about the two colours together.
      if (name === 'accent' || name === 'accent_ink') {
        next.accent = undefined;
        next.accent_ink = undefined;
      }
      return next;
    });
  };

  const start = (next: BrandOverview) => {
    setBase(next);
    setValues(valuesOf(next.draft ?? next.published));
    setErrors({});
    setProblem('');
    setConflict(false);
  };

  const load = async () => {
    const next = await onOverview();
    if (next) start(next);
  };

  /** Publishes a brand, and then loads the new state. */
  const change = async (path: string, done: string, body?: object) => {
    try {
      await core(path, 'POST', body);
    } catch (error) {
      if (!isConflict(error)) throw error;
      // The page has the button for this, and the dialog closes.
      setConflict(true);
      return;
    }
    toast.success(done);
    try {
      await load();
    } catch {
      // The change is good, so the dialog must not ask for one more try.
      setProblem(`${done} This page is old. Reload it.`);
    }
  };

  const reload = async () => {
    try {
      await load();
      area.current?.querySelector('input')?.focus();
    } catch (error) {
      setConflict(false);
      setProblem(textOf(error));
    }
  };

  const save = async () => {
    const sent = values;
    setBusy(true);
    setErrors({});
    setProblem('');
    setConflict(false);
    toast.clearErrors();
    try {
      const draft = await core<BrandRow>('/brand/draft', 'PUT', {
        ...sent,
        version: base.draft?.version ?? null,
      });
      const next = { ...base, draft };
      setBase(next);
      // A person can type, or an upload can end, while the save runs. Those changes stay.
      setValues((now) => (now === sent ? valuesOf(draft) : now));
      await onOverview(next);
      toast.success('The draft is saved.');
    } catch (error) {
      if (isConflict(error)) setConflict(true);
      else {
        const named = error instanceof RequestError ? error.fields : {};
        const known = Object.keys(named).filter((name) => name in values);
        setErrors(named);
        if (!known.length) setProblem(textOf(error));
        setFailures((count) => count + 1);
      }
    } finally {
      setBusy(false);
    }
  };

  const colors = [
    { name: 'accent', label: 'Accent colour' },
    { name: 'accent_ink', label: 'Text on the accent' },
  ] as const;
  const isDark =
    HEX.test(values.accent) && contrast(values.accent, SECONDARY) < 2;

  return (
    <div ref={area} className="space-y-[18px]">
      {conflict && <Conflict thing="this brand" onReload={reload} />}
      {problem && <Alert status="error">{problem}</Alert>}
      <div className="grid items-start gap-[18px] xl:grid-cols-[3fr_2fr]">
        <div className="space-y-[18px]">
          <Card title="Name and colours">
            <div className="grid items-start gap-4 sm:grid-cols-2">
              <div className="sm:col-span-2">
                <Field label="Product name" error={errors.product_name}>
                  {(props) => (
                    <Input
                      {...props}
                      value={values.product_name}
                      maxLength={80}
                      onChange={(event) =>
                        set('product_name', event.target.value)
                      }
                    />
                  )}
                </Field>
              </div>
              {colors.map(({ name, label }) => (
                <Color
                  key={name}
                  label={label}
                  value={values[name]}
                  error={errors[name]}
                  onChange={(value) => set(name, value)}
                />
              ))}
            </div>
            <div role="status">
              {isDark && (
                <p className="mt-3 text-warn">
                  This accent is very dark. The main button looks like the other
                  buttons.
                </p>
              )}
            </div>
          </Card>
          <Card title="Logos">
            <div className="grid items-start gap-4 sm:grid-cols-2">
              {files.map(({ name, label, light }) => (
                <Upload
                  key={name}
                  label={label}
                  light={light}
                  assetKey={values[name]}
                  error={errors[name]}
                  onKey={(key) => set(name, key)}
                  onError={(text) =>
                    setErrors((old) => ({ ...old, [name]: text }))
                  }
                />
              ))}
            </div>
          </Card>
          <Card title="Emails and links">
            <div className="grid items-start gap-4 sm:grid-cols-2">
              {texts.map(({ name, label, hint, type }) => (
                <Field
                  key={name}
                  label={label}
                  hint={hint}
                  error={errors[name]}
                >
                  {(props) => (
                    <Input
                      {...props}
                      type={type}
                      value={values[name] ?? ''}
                      onChange={(event) =>
                        set(name, event.target.value || null)
                      }
                    />
                  )}
                </Field>
              ))}
            </div>
          </Card>
        </div>
        <div className="space-y-[18px] xl:sticky xl:top-[18px]">
          <Preview values={values} />
          <Card
            title={base.draft ? 'Draft' : 'Published brand'}
            description={
              changed
                ? 'You have changes that are not saved.'
                : base.draft
                  ? 'Customers do not see this draft yet.'
                  : 'Customers see this brand. A save makes a draft.'
            }
          >
            <div className="flex flex-wrap gap-2">
              <Button variant="primary" busy={busy} onClick={() => void save()}>
                Save the draft
              </Button>
              <Button
                disabled={!base.draft || changed}
                onClick={() => setPublishing(true)}
              >
                Publish
              </Button>
            </div>
          </Card>
        </div>
      </div>
      <section className="space-y-3">
        <h2 className="text-[17px] font-semibold">Old brands</h2>
        <DataTable
          label="Old brands"
          rows={base.archived}
          rowKey={({ id }) => id}
          empty="No old brands"
          columns={[
            { key: 'product_name', header: 'Name', wrap: true },
            {
              key: 'accent',
              header: 'Accent',
              cell: (brand) => (
                <span className="flex items-center gap-2">
                  <span
                    aria-hidden="true"
                    className="size-4 rounded border border-lc"
                    // checkBrand gives only a colour of the form #rrggbb.
                    style={{ backgroundColor: checkBrand(brand).accent }}
                  />
                  <code>{brand.accent}</code>
                </span>
              ),
            },
            {
              key: 'published_at',
              header: 'Published at',
              cell: ({ published_at }) =>
                published_at && showTime(published_at),
            },
            {
              key: 'actions',
              header: 'Actions',
              cell: (brand) => (
                <Button onClick={() => setRestoring(brand)}>
                  Restore
                  <span className="sr-only">{`: ${brand.product_name}`}</span>
                </Button>
              ),
            },
          ]}
        />
      </section>
      <StaffConfirm
        open={publishing}
        onOpenChange={setPublishing}
        title={`Publish ${present.product_name}`}
        description="All customers see this brand after some seconds. You can restore the old one."
        confirmLabel="Publish"
        onConfirm={() =>
          change('/brand/publish', 'The brand is published.', {
            version: base.draft?.version,
          })
        }
      />
      <StaffConfirm
        open={restoring !== null}
        onOpenChange={() => setRestoring(null)}
        title={`Restore ${restoring?.product_name}`}
        description={
          'All customers see this brand after some seconds. ' +
          (changed ? 'You lose the changes that are not saved.' : '')
        }
        confirmLabel="Restore"
        onConfirm={() =>
          change(
            `/brand/${restoring!.id}/restore`,
            'The old brand is published again.'
          )
        }
      />
    </div>
  );
};

export const BrandEditor = () => {
  const { data, error, mutate } = useCore<BrandOverview>('/brand');
  return (
    <AdminPage
      title="Brand"
      description="The name, the colours and the logos that customers see."
    >
      {data ? (
        <Editor
          overview={data}
          onOverview={async (next) => {
            const value = next ?? (await core<BrandOverview>('/brand'));
            return mutate(value, { revalidate: false });
          }}
        />
      ) : error ? (
        <LoadError error={error} onRetry={mutate} />
      ) : (
        <PageState kind="loading" />
      )}
    </AdminPage>
  );
};
