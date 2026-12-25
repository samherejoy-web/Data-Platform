/* eslint-disable i18next/no-literal-string -- only staff see this, in English */
import {
  type FormEvent,
  type MutableRefObject,
  useEffect,
  useRef,
  useState,
} from 'react';
import { Alert } from '@/components/shared';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Dialog } from '@/components/ui/dialog';
import { Field } from '@/components/ui/field';
import { Input, Select, Textarea } from '@/components/ui/input';
import {
  type FieldRow,
  fieldTypes,
  switches,
  typeLabel,
} from '@/lib/admin/fields';
import { RequestError, core, isConflict, textOf } from '@/lib/admin/request';
import { Conflict } from './AdminPage';
import { useUnsaved } from './useUnsaved';

type Entity = FieldRow['entity'];

const valuesOf = (field?: FieldRow, entity: Entity = 'person') => ({
  key: field?.key ?? '',
  label: field?.label ?? '',
  entity: field?.entity ?? entity,
  type: field?.type ?? 'text',
  group_name: field?.group_name ?? '',
  synonyms: field?.synonyms.join('\n') ?? '',
  min_plan: field?.min_plan ?? '',
  visible: field?.visible ?? true,
  exportable: field?.exportable ?? true,
  filterable: field?.filterable ?? false,
  sortable: field?.sortable ?? false,
  personal_data: field?.personal_data ?? false,
});

const lines = (text: string) =>
  text
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean);

const Form = ({
  field: first,
  entity,
  running,
  onSaved,
  onCancel,
}: {
  field?: FieldRow;
  entity: Entity;
  /** True while the save runs. */
  running: MutableRefObject<boolean>;
  onSaved: (field: FieldRow) => Promise<unknown>;
  onCancel: () => void;
}) => {
  // The version of this field goes with the save, so a change by a colleague gives a conflict.
  const [field, setField] = useState(first);
  const [values, setValues] = useState(() => valuesOf(first, entity));
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [problem, setProblem] = useState('');
  const [conflict, setConflict] = useState(false);
  const [busy, setBusy] = useState(false);
  const form = useRef<HTMLFormElement>(null);
  const label = useRef<HTMLInputElement>(null);

  useUnsaved(
    JSON.stringify(values) !== JSON.stringify(valuesOf(field, entity))
  );

  // The first bad field gets the focus.
  useEffect(() => {
    if (Object.keys(errors).length)
      form.current?.querySelector<HTMLElement>('[aria-invalid=true]')?.focus();
  }, [errors]);

  const set = (name: string, value: string | boolean) =>
    setValues((old) => ({ ...old, [name]: value }));

  const input = (name: 'key' | 'label' | 'group_name' | 'min_plan') => ({
    value: values[name],
    onChange: (event: { target: { value: string } }) =>
      set(name, event.target.value),
  });

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (running.current) return;
    running.current = true;
    setBusy(true);
    setErrors({});
    setProblem('');
    setConflict(false);
    const { key, entity, type, synonyms, min_plan, ...rest } = values;
    const body = {
      ...rest,
      synonyms: lines(synonyms),
      min_plan: min_plan.trim() || null,
    };
    try {
      const saved = field
        ? await core<FieldRow>(`/fields/${field.id}`, 'PATCH', {
            ...body,
            version: field.version,
          })
        : await core<FieldRow>('/fields', 'POST', {
            ...body,
            key,
            entity,
            type,
          });
      await onSaved(saved);
    } catch (error) {
      if (isConflict(error)) setConflict(true);
      else {
        // The name of a value in a list has a number: synonyms.3
        const named = Object.entries(
          error instanceof RequestError ? error.fields : {}
        ).map(([name, text]) => [name.split('.')[0], text]);
        const known = named.filter(([name]) => name in values);
        setErrors(Object.fromEntries(known));
        if (!known.length) setProblem(textOf(error));
      }
    } finally {
      running.current = false;
      setBusy(false);
    }
  };

  const reload = async () => {
    try {
      const list = await core<FieldRow[]>(`/fields?entity=${values.entity}`);
      const now = list.find(({ id }) => id === field?.id);
      setConflict(false);
      if (!now) {
        setProblem('This field is not active now. Close this window.');
        return;
      }
      setField(now);
      setValues(valuesOf(now));
      label.current?.focus();
    } catch (error) {
      setConflict(false);
      setProblem(textOf(error));
    }
  };

  const switchError = switches.map(([name]) => errors[name]).find(Boolean);

  return (
    <form ref={form} onSubmit={submit} noValidate className="grid gap-4">
      {conflict && <Conflict thing="this field" onReload={reload} />}
      {problem && <Alert status="error">{problem}</Alert>}
      {field ? (
        <p className="text-mut">
          <code>{field.key}</code>
          {` · ${typeLabel(field.type)}`}
        </p>
      ) : (
        <Field
          label="Key"
          hint="Small letters, numbers and _. It cannot change later."
          error={errors.key}
        >
          {(props) => (
            <Input
              {...props}
              {...input('key')}
              autoCapitalize="none"
              spellCheck={false}
            />
          )}
        </Field>
      )}
      <Field label="Label" error={errors.label}>
        {(props) => <Input {...props} {...input('label')} ref={label} />}
      </Field>
      <Field label="Group" error={errors.group_name}>
        {(props) => <Input {...props} {...input('group_name')} />}
      </Field>
      {!field && (
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Applies to" error={errors.entity}>
            {(props) => (
              <Select
                {...props}
                value={values.entity}
                onChange={(event) => set('entity', event.target.value)}
              >
                <option value="person">Person</option>
                <option value="company">Company</option>
              </Select>
            )}
          </Field>
          <Field label="Type" error={errors.type}>
            {(props) => (
              <Select
                {...props}
                value={values.type}
                onChange={(event) => set('type', event.target.value)}
              >
                {fieldTypes.map(([value, text]) => (
                  <option key={value} value={value}>
                    {text}
                  </option>
                ))}
              </Select>
            )}
          </Field>
        </div>
      )}
      <Field
        label="Other names"
        hint="One name in each line. The import finds the field with them."
        error={errors.synonyms}
      >
        {(props) => (
          <Textarea
            {...props}
            value={values.synonyms}
            onChange={(event) => set('synonyms', event.target.value)}
          />
        )}
      </Field>
      <Field
        label="Lowest plan"
        hint="Leave it empty for all plans."
        error={errors.min_plan}
      >
        {(props) => (
          <Input {...props} {...input('min_plan')} autoCapitalize="none" />
        )}
      </Field>
      <fieldset>
        <legend className="font-medium">Use</legend>
        {switches.map(([name, text]) => (
          <Checkbox
            key={name}
            label={text}
            checked={values[name]}
            aria-invalid={errors[name] ? true : undefined}
            onChange={(event) => set(name, event.target.checked)}
          />
        ))}
        {switchError && (
          <p role="alert" className="text-sm text-no">
            {switchError}
          </p>
        )}
      </fieldset>
      <div className="flex flex-wrap justify-end gap-2">
        <Button onClick={onCancel}>Cancel</Button>
        <Button type="submit" variant="primary" busy={busy}>
          {field ? 'Save' : 'Add the field'}
        </Button>
      </div>
    </form>
  );
};

/** Adds a field, or changes `field`. */
export const FieldDialog = ({
  open,
  onOpenChange,
  field,
  entity,
  onSaved,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  field?: FieldRow;
  entity: Entity;
  onSaved: (field: FieldRow) => Promise<unknown>;
}) => {
  const running = useRef(false);
  // The result is not known while the save runs, so the dialog stays open then.
  const close = () => running.current || onOpenChange(false);
  return (
    <Dialog
      open={open}
      onOpenChange={close}
      title={field ? `Edit ${field.label}` : 'Add a field'}
    >
      {/* The form starts new at each opening, because Radix removes it. */}
      <Form
        field={field}
        entity={entity}
        running={running}
        onCancel={close}
        onSaved={async (saved) => {
          await onSaved(saved);
          onOpenChange(false);
        }}
      />
    </Dialog>
  );
};
