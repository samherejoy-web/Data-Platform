import type { ReactNode } from 'react';
import { Button } from '../ui/button';

/** The main button of a page without a session. */
const SubmitButton = ({
  busy,
  children,
}: {
  busy: boolean;
  children: ReactNode;
}) => (
  <Button type="submit" variant="primary" busy={busy} className="w-full">
    {children}
  </Button>
);

export default SubmitButton;
