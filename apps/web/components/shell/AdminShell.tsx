import { Badge } from '../ui/badge';
import { ShellFrame, type ShellProps } from './AppShell';

/** The frame of the staff pages: the navigation is a list at the left side. */
export const AdminShell = ({
  staffLabel = 'Staff',
  ...props
}: ShellProps & { staffLabel?: string }) => (
  <ShellFrame sideNav badge={<Badge>{staffLabel}</Badge>} {...props} />
);
