import { useState } from 'react';
import { ConfirmDialog, type ConfirmDialogProps } from '../ui/confirm-dialog';

/** A ConfirmDialog for a danger. If the action fails, it shows the message of the server. */
const ConfirmAction = ({
  onConfirm,
  ...props
}: Omit<ConfirmDialogProps, 'errorText' | 'danger'>) => {
  const [errorText, setErrorText] = useState<string>();
  return (
    <ConfirmDialog
      {...props}
      danger
      errorText={errorText}
      onConfirm={async (reason) => {
        try {
          await onConfirm(reason);
        } catch (error) {
          setErrorText((error as Error).message);
          throw error;
        }
      }}
    />
  );
};

export default ConfirmAction;
