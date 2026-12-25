import * as Radix from '@radix-ui/react-tabs';
import cn from 'classnames';
import type { ComponentProps } from 'react';

export const Tabs = Radix.Root;

/** Give `aria-label`. A long list scrolls sideways in its own area. */
export const TabsList = ({
  className,
  ...props
}: ComponentProps<typeof Radix.List>) => (
  <Radix.List
    className={cn(
      'flex gap-1 overflow-x-auto border-b border-ln [scrollbar-width:thin]',
      className
    )}
    {...props}
  />
);

export const TabsTrigger = ({
  className,
  ...props
}: ComponentProps<typeof Radix.Trigger>) => (
  <Radix.Trigger
    className={cn(
      'whitespace-nowrap rounded-t-[7px] border-b-2 border-transparent px-3.5 py-2 text-mut !-outline-offset-2 transition-colors',
      'enabled:hover:text-ink disabled:opacity-40 data-[state=active]:border-act data-[state=active]:font-semibold data-[state=active]:text-ink',
      className
    )}
    {...props}
  />
);

export const TabsContent = ({
  className,
  ...props
}: ComponentProps<typeof Radix.Content>) => (
  <Radix.Content className={cn('pt-4', className)} {...props} />
);
