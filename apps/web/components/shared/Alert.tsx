import {
  CheckCircleIcon,
  ExclamationCircleIcon,
} from '@heroicons/react/24/outline';
import cn from 'classnames';
import type { ReactNode } from 'react';

/** A message that stays on the page. For a short message after an action, use a toast. */
const Alert = ({
  status,
  className,
  children,
}: {
  status: 'success' | 'error';
  className?: string;
  children: ReactNode;
}) => {
  const Icon = status === 'error' ? ExclamationCircleIcon : CheckCircleIcon;
  return (
    <div
      role={status === 'error' ? 'alert' : 'status'}
      className={cn(
        'flex items-start gap-2.5 rounded-[10px] border border-ln bg-p2 px-3.5 py-3',
        className
      )}
    >
      <Icon
        aria-hidden="true"
        className={cn(
          'mt-px size-5 shrink-0',
          status === 'error' ? 'text-no' : 'text-ok'
        )}
      />
      <div className="min-w-0 flex-1 [overflow-wrap:anywhere]">{children}</div>
    </div>
  );
};

export default Alert;
