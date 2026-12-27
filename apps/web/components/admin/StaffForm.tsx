/* eslint-disable i18next/no-literal-string -- only staff see this, in English */
import { type FormEvent, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Field } from '@/components/ui/field';
import { Textarea } from '@/components/ui/input';
import { toast } from '@/components/ui/toast';
import { textOf } from '@/lib/admin/request';

const MIN_REASON = 5;

/** The errors of single fields. */
export class FormError extends Error {
  constructor(readonly fields: Record<string, string>) {
    super('The form is not complete.');
  }
}

/** A form of the staff. Each form needs a reason, and the server gives the other errors. */
export const useStaffForm = (
  /** Gives the text of the success message. */
  save: (form: FormData, reason: string) => Promise<string>,
  {
    onDone,
    onClose,
  }: { onDone?: () => Promise<unknown>; onClose?: () => void } = {}
) => {
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (busy) return;
    const element = event.currentTarget;
    const form = new FormData(element);
    const reason = String(form.get('reason')).trim();
    if (reason.length < MIN_REASON) {
      setErrors({ reason: 'Give a reason of 5 characters or more.' });
      return;
    }
    setBusy(true);
    setErrors({});
    try {
      toast.success(await save(form, reason));
      element.reset();
      await onDone?.();
      onClose?.();
    } catch (error) {
      setErrors(
        error instanceof FormError ? error.fields : { reason: textOf(error) }
      );
    } finally {
      setBusy(false);
    }
  };
  return { errors, busy, submit };
};

export const ReasonAndButtons = ({
  error,
  hint,
  busy,
  label,
  onClose,
}: {
  error?: string;
  hint?: string;
  busy: boolean;
  label: string;
  /** Without it, the form is not in a dialog. */
  onClose?: () => void;
}) => (
  <>
    <Field label="Reason" hint={hint} error={error} required>
      {(props) => <Textarea {...props} name="reason" maxLength={500} />}
    </Field>
    <div className="flex justify-end gap-2">
      {onClose && <Button onClick={onClose}>Cancel</Button>}
      <Button type="submit" variant="primary" busy={busy}>
        {label}
      </Button>
    </div>
  </>
);
