import cn from 'classnames';
import type { ReactNode } from 'react';

const dots = {
  neutral: 'bg-mut',
  success: 'bg-ok',
  warning: 'bg-warn',
  danger: 'bg-no',
};

/** A small tag. With `tone` it is a status with a coloured dot. The text gives the meaning too. */
export const Badge = ({
  tone,
  className,
  children,
}: {
  tone?: keyof typeof dots;
  className?: string;
  children: ReactNode;
}) => (
  <span
    className={cn(
      'inline-flex items-center gap-1.5 whitespace-nowrap rounded-[5px] bg-p2 px-2 py-0.5 text-[13px] text-ink',
      className
    )}
  >
    {tone && (
      <span
        aria-hidden="true"
        className={cn('size-2 rounded-full', dots[tone])}
      />
    )}
    {children}
  </span>
);
