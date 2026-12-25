import * as Radix from '@radix-ui/react-tooltip';
import type { ReactElement, ReactNode } from 'react';
import { useLayer } from '../shell/BrandProvider';

/**
 * A short extra text for one control. The child must be a control that can have the focus.
 * A phone has no hover, so do not put necessary text here.
 */
export const Tooltip = ({
  content,
  children,
}: {
  content: ReactNode;
  children: ReactElement;
}) => (
  <Radix.Provider delayDuration={300}>
    <Radix.Root>
      <Radix.Trigger asChild>{children}</Radix.Trigger>
      <Radix.Portal container={useLayer()}>
        <Radix.Content
          sideOffset={6}
          collisionPadding={12}
          className="z-[60] max-w-[min(280px,calc(100vw-24px))] rounded-[7px] border border-ln bg-p2 px-3 py-2 text-sm text-ink shadow-[0_18px_50px_#0009] motion-safe:animate-ui-in"
        >
          {content}
        </Radix.Content>
      </Radix.Portal>
    </Radix.Root>
  </Radix.Provider>
);
