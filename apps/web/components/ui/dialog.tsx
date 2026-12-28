import * as Radix from '@radix-ui/react-dialog';
import { XMarkIcon } from '@heroicons/react/24/outline';
import cn from 'classnames';
import { type ReactNode, useRef } from 'react';
import { useLayer } from '../shell/BrandProvider';

export type DialogProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: ReactNode;
  description?: ReactNode;
  children?: ReactNode;
  /** The buttons at the end. */
  footer?: ReactNode;
  /** `alertdialog` is for a question. A click outside does not close it. */
  role?: 'dialog' | 'alertdialog';
  /** `side` is a panel at the left edge, for the navigation. `end` is a panel for details. */
  placement?: 'center' | 'side' | 'end';
  closeLabel?: string;
};

/** The control that gets the focus after the dialog closes. A menu item gives its menu button. */
const openerOf = (element: Element | null) => {
  const menuButton = element
    ?.closest('[role=menu]')
    ?.getAttribute('aria-labelledby');
  return menuButton
    ? document.getElementById(menuButton)
    : (element as HTMLElement | null);
};

export const Dialog = ({
  open,
  onOpenChange,
  title,
  description,
  children,
  footer,
  role = 'dialog',
  placement = 'center',
  closeLabel = 'Close',
}: DialogProps) => {
  const layer = useLayer();
  const opener = useRef<HTMLElement | null>(null);
  return (
    <Radix.Root open={open} onOpenChange={onOpenChange}>
      <Radix.Portal container={layer}>
        <Radix.Overlay className="fixed inset-0 z-40 bg-black/65" />
        <Radix.Content
          role={role}
          aria-modal="true"
          // Without a description, Radix must not point to an element that does not exist.
          {...(description ? {} : { 'aria-describedby': undefined })}
          onOpenAutoFocus={() => {
            opener.current = openerOf(document.activeElement);
          }}
          onCloseAutoFocus={(event) => {
            event.preventDefault();
            opener.current?.focus();
            // The action can remove or disable the opener. Then the dialog below this one gets the
            // focus, or the content of the page.
            if (document.activeElement !== opener.current)
              (
                document.querySelector<HTMLElement>(
                  '[role=dialog][data-state=open]'
                ) ?? document.querySelector('main')
              )?.focus();
          }}
          onInteractOutside={(event) => {
            const { target } = event.detail.originalEvent;
            const inMessage =
              target instanceof Element && target.closest('[data-ui-messages]');
            if (role === 'alertdialog' || inMessage) event.preventDefault();
          }}
          className={cn(
            'fixed z-50 overflow-y-auto border-ln bg-p1 text-ink outline-none',
            {
              center:
                'inset-x-0 top-1/2 mx-auto max-h-[92dvh] w-[min(440px,92vw)] -translate-y-1/2 rounded-[14px] border p-[22px]',
              side: 'inset-y-0 left-0 w-[min(300px,86vw)] border-r p-[18px]',
              end: 'inset-y-0 right-0 w-[min(520px,100vw)] border-l p-[22px]',
            }[placement]
          )}
        >
          <Radix.Title className="mb-3 pr-10 text-xl font-semibold leading-tight">
            {title}
          </Radix.Title>
          {description && (
            <Radix.Description className="mb-4 text-mut">
              {description}
            </Radix.Description>
          )}
          {children}
          {footer && (
            <div className="mt-5 flex flex-wrap justify-end gap-2">
              {footer}
            </div>
          )}
          {role === 'dialog' && (
            <Radix.Close
              aria-label={closeLabel}
              className="absolute right-3.5 top-3.5 rounded-[7px] p-1.5 text-mut hover:bg-p2 hover:text-ink"
            >
              <XMarkIcon className="size-5" aria-hidden="true" />
            </Radix.Close>
          )}
        </Radix.Content>
      </Radix.Portal>
    </Radix.Root>
  );
};
