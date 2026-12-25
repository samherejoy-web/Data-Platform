import { useState } from 'react';
import {
  ConfirmDialog,
  type ConfirmDialogProps,
} from '@/components/ui/confirm-dialog';
import { textOf } from '@/lib/admin/request';

/** A ConfirmDialog that shows the text of the error from the server. */
export const StaffConfirm = ({
  onConfirm,
  ...props
}: Omit<ConfirmDialogProps, 'errorText'>) => {
  const [errorText, setErrorText] = useState<string>();
  return (
    <ConfirmDialog
      {...props}
      errorText={errorText}
      onConfirm={async (reason) => {
        try {
          await onConfirm(reason);
        } catch (error) {
          setErrorText(textOf(error));
          throw error;
        }
      }}
    />
  );
};
