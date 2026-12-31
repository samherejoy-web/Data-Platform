import { type ReactNode, useEffect, useRef } from 'react';

const CONTROLS = 'select, textarea, input, button';

/** An editor that opens in the page. It gets the focus, and gives it back at the end. */
export const InlineCard = ({
  title,
  onClose,
  children,
}: {
  title: string;
  onClose: () => void;
  children: ReactNode;
}) => {
  const card = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const before = document.activeElement;
    card.current?.querySelector<HTMLElement>(CONTROLS)?.focus();
    return () => {
      if (before instanceof HTMLElement && before.isConnected) before.focus();
    };
  }, []);
  return (
    <div
      ref={card}
      role="group"
      aria-label={title}
      onKeyDown={(event) => {
        if (event.key !== 'Escape') return;
        // Only the inner editor closes.
        event.stopPropagation();
        onClose();
      }}
      className="grid min-w-0 grid-cols-1 gap-3 rounded-[10px] border border-lc bg-p1 p-4"
    >
      <h2 className="font-semibold">{title}</h2>
      {children}
    </div>
  );
};
