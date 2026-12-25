import {
  type FormEvent,
  type MutableRefObject,
  type ReactNode,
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
  running,
}: ConfirmDialogProps & { running: MutableRefObject<boolean> }) => {
  const [reason, setReason] = useState('');
  const [tooShort, setTooShort] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const input = useRef<HTMLTextAreaElement>(null);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    // React sends the events of a portal to the parents of the dialog too.
    event.stopPropagation();
    // The state changes after the next render, and that is too late for a second click.
    if (running.current) return;
    const text = reason.trim();
    if (reasonRequired && text.length < minReasonLength) {
      setTooShort(true);
      input.current?.focus();
      return;
    }
    running.current = true;
    setBusy(true);
    setFailed(false);
    try {
      await onConfirm(text);
    } catch {
      setFailed(true);
      return;
    } finally {
      running.current = false;
      setBusy(false);
    }
    onOpenChange(false);
  };

  return (
    <form onSubmit={submit} noValidate>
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
  const running = useRef(false);
  return (
    <Dialog
      role="alertdialog"
      open={props.open}
      // The result is not known while the action runs, so Escape does nothing then.
      onOpenChange={(open) => running.current || props.onOpenChange(open)}
      title={props.title}
      description={props.description}
    >
      {/* Radix removes the form when the dialog closes, so each opening starts empty. */}
      <Form {...props} running={running} />
    </Dialog>
  );
};
