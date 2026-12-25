import {
  type FormEvent,
  type ReactNode,
  useEffect,
  useId,
  useRef,
  useState,
} from 'react';
import { Button } from './button';
import { Dialog } from './dialog';
import { Field } from './field';
import { Textarea } from './input';

export type ConfirmDialogProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: ReactNode;
  /** What occurs after the confirmation. */
  description: ReactNode;
  confirmLabel: string;
  /** The action removes something, or the user cannot reverse it. */
  danger?: boolean;
  reasonRequired?: boolean;
  /** The dialog closes when this ends. If it fails, the dialog stays open with `errorText`. */
  onConfirm: (reason: string) => void | Promise<unknown>;
  /** The core service needs 5 to 500 characters for a rate change. */
  minReasonLength?: number;
  maxReasonLength?: number;
  cancelLabel?: string;
  reasonLabel?: string;
  reasonHint?: ReactNode;
  reasonError?: string;
  errorText?: string;
};

const Form = ({
  onOpenChange,
  confirmLabel,
  danger,
  reasonRequired,
  onConfirm,
  minReasonLength = 5,
  maxReasonLength = 500,
  cancelLabel = 'Cancel',
  reasonLabel = 'Reason',
  reasonHint,
  reasonError = `Give a reason of ${minReasonLength} characters or more.`,
  errorText = 'This did not work. Try again.',
  onBusy,
}: ConfirmDialogProps & { onBusy: (busy: boolean) => void }) => {
  const [reason, setReason] = useState('');
  const [tooShort, setTooShort] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const input = useRef<HTMLTextAreaElement>(null);
  const formId = useId();
  useEffect(() => onBusy(busy), [busy, onBusy]);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    // React sends the events of a portal to the parents of the dialog too.
    event.stopPropagation();
    if (busy) return;
    const text = reason.trim();
    if (reasonRequired && text.length < minReasonLength) {
      setTooShort(true);
      input.current?.focus();
      return;
    }
    setBusy(true);
    setFailed(false);
    try {
      await onConfirm(text);
    } catch {
      setFailed(true);
      setBusy(false);
      return;
    }
    setBusy(false);
    onOpenChange(false);
  };

  return (
    <form id={formId} onSubmit={submit} noValidate>
      {reasonRequired && (
        <Field
          label={reasonLabel}
          hint={reasonHint}
          error={tooShort && reasonError}
          required
        >
          {(props) => (
            <Textarea
              {...props}
              ref={input}
              value={reason}
              maxLength={maxReasonLength}
              onChange={(event) => {
                setReason(event.target.value);
                setTooShort(false);
              }}
            />
          )}
        </Field>
      )}
      {failed && (
        <p role="alert" className="mt-3 text-no">
          {errorText}
        </p>
      )}
      <div className="mt-5 flex flex-wrap justify-end gap-2">
        <Button disabled={busy} onClick={() => onOpenChange(false)}>
          {cancelLabel}
        </Button>
        <Button
          type="submit"
          variant={danger ? 'danger' : 'primary'}
          busy={busy}
        >
          {confirmLabel}
        </Button>
      </div>
    </form>
  );
};

/** Asks before an action. With `reasonRequired`, the user must write why. */
export const ConfirmDialog = (props: ConfirmDialogProps) => {
  const busy = useRef(false);
  const [onBusy] = useState(() => (value: boolean) => {
    busy.current = value;
  });
  return (
    <Dialog
      role="alertdialog"
      open={props.open}
      // The result is not known while the action runs, so Escape does nothing then.
      onOpenChange={(open) => busy.current || props.onOpenChange(open)}
      title={props.title}
      description={props.description}
    >
      {/* Radix removes the form when the dialog closes, so each opening starts empty. */}
      <Form {...props} onBusy={onBusy} />
    </Dialog>
  );
};
