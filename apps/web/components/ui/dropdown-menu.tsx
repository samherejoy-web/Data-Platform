import * as Radix from '@radix-ui/react-dropdown-menu';
import cn from 'classnames';
import type { ComponentProps } from 'react';
import { useLayer } from '../shell/BrandProvider';

/** The page behind the menu stays available to a screen reader. */
export const DropdownMenu = (props: ComponentProps<typeof Radix.Root>) => (
  <Radix.Root modal={false} {...props} />
);

/** Use it with `asChild` and one Button. */
export const DropdownMenuTrigger = Radix.Trigger;

export const DropdownMenuContent = ({
  className,
  align = 'end',
  ...props
}: ComponentProps<typeof Radix.Content>) => (
  <Radix.Portal container={useLayer()}>
    <Radix.Content
      align={align}
      sideOffset={6}
      collisionPadding={12}
      className={cn(
        'z-50 max-h-[var(--radix-dropdown-menu-content-available-height)] min-w-44 max-w-[calc(100vw-24px)] overflow-y-auto',
        'rounded-xl border border-ln bg-p2 p-1.5 text-ink shadow-[0_18px_50px_#0009] outline-none motion-safe:animate-ui-in',
        className
      )}
      {...props}
    />
  </Radix.Portal>
);

export const DropdownMenuItem = ({
  className,
  danger,
  ...props
}: ComponentProps<typeof Radix.Item> & { danger?: boolean }) => (
  <Radix.Item
    className={cn(
      'flex cursor-pointer select-none items-center gap-2 rounded-[7px] px-3 py-2 !-outline-offset-2',
      'data-[disabled]:cursor-default data-[highlighted]:bg-ln data-[disabled]:opacity-40',
      danger && 'text-no',
      className
    )}
    {...props}
  />
);

export const DropdownMenuLabel = ({
  className,
  ...props
}: ComponentProps<typeof Radix.Label>) => (
  <Radix.Label
    className={cn('px-3 py-1.5 text-sm text-mut', className)}
    {...props}
  />
);

export const DropdownMenuSeparator = () => (
  <Radix.Separator className="mx-1.5 my-1.5 h-px bg-ln" />
);
