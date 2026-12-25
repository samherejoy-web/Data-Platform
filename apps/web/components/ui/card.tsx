import cn from 'classnames';
import { type ReactNode, useId } from 'react';

export const Card = ({
  title,
  description,
  footer,
  className,
  children,
}: {
  title?: ReactNode;
  description?: ReactNode;
  /** The buttons at the end. */
  footer?: ReactNode;
  className?: string;
  children?: ReactNode;
}) => {
  const id = useId();
  return (
    <section
      aria-labelledby={title ? id : undefined}
      className={cn(
        'min-w-0 overflow-hidden rounded-xl border border-ln bg-p1',
        className
      )}
    >
      <div className="p-[18px]">
        {title && (
          <h2 id={id} className="text-[17px] font-semibold">
            {title}
          </h2>
        )}
        {description && <p className="mt-1 text-mut">{description}</p>}
        {children && (
          <div className={title || description ? 'mt-4' : undefined}>
            {children}
          </div>
        )}
      </div>
      {footer && (
        <div className="flex flex-wrap justify-end gap-2 border-t border-ln px-[18px] py-3">
          {footer}
        </div>
      )}
    </section>
  );
};
