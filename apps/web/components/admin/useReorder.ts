import {
  type KeyboardEvent,
  type PointerEvent,
  type RefObject,
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from 'react';
import { move } from '@/lib/admin/order';

type Item = { id: string; label: string };

/** The mouse must pass this part of the next row. With less than a half, rows do not jump back. */
const PASS = 0.4;
/** Near the edge of the window, the page scrolls. */
const EDGE_PX = 70;
const SCROLL_PX = 14;

/**
 * Moves the rows of a table with the mouse, a finger or the keyboard.
 * Give `handleProps` to the handle in each row, and show `status` in a live region.
 */
export const useReorder = <T extends Item>({
  items,
  area,
  onSave,
}: {
  items: T[];
  /** The element around the table. */
  area: RefObject<HTMLElement>;
  onSave: (ids: string[]) => Promise<unknown>;
}) => {
  // The order on the screen while a person moves a row and while the save runs.
  const [order, setOrder] = useState<string[] | null>(null);
  const [held, setHeld] = useState<string | null>(null);
  const [status, setStatus] = useState('');
  // The events of the window need the present values, and not the values of an old render.
  const now = useRef({ order: [] as string[], held: null as string | null });
  const saving = useRef(false);
  const stopPointer = useRef<() => void>();

  const byId = new Map(items.map((item) => [item.id, item]));
  const rows = order
    ? order.flatMap((id) => byId.get(id) ?? [])
    : items.slice();
  const labelOf = (id: string) => byId.get(id)?.label ?? '';

  const show = (ids: string[] | null, id: string | null) => {
    now.current = { order: ids ?? [], held: id };
    setOrder(ids);
    setHeld(id);
  };

  const handleOf = useCallback(
    (id: string) =>
      area.current?.querySelector<HTMLElement>(`[data-move="${id}"]`),
    [area]
  );

  // The browser takes the focus away when React moves the row.
  useLayoutEffect(() => {
    if (held) handleOf(held)?.focus({ preventScroll: false });
  }, [order, held, handleOf]);

  useEffect(() => () => stopPointer.current?.(), []);

  const place = (index: number) => `position ${index + 1} of ${items.length}`;

  const save = async (ids: string[], id: string) => {
    if (ids.every((value, index) => items[index]?.id === value)) {
      show(null, null);
      setStatus(`${labelOf(id)} did not move.`);
      return;
    }
    show(ids, null);
    saving.current = true;
    try {
      await onSave(ids);
      setStatus(`${labelOf(id)} is now at ${place(ids.indexOf(id))}.`);
    } catch {
      setStatus(`${labelOf(id)} did not move.`);
    } finally {
      saving.current = false;
      show(null, null);
      handleOf(id)?.focus();
    }
  };

  const cancel = (id: string) => {
    show(null, null);
    setStatus(`${labelOf(id)} did not move.`);
    // The next render puts the row back.
    requestAnimationFrame(() => handleOf(id)?.focus());
  };

  const step = (id: string, by: number) => {
    const ids = now.current.order;
    const from = ids.indexOf(id);
    const to = Math.min(ids.length - 1, Math.max(0, from + by));
    if (to !== from) show(move(ids, from, to), id);
    setStatus(`${labelOf(id)}, ${place(to)}.`);
  };

  const onKeyDown = (id: string) => (event: KeyboardEvent) => {
    if (saving.current) return;
    const isHeld = now.current.held === id;
    if (event.key === ' ' || event.key === 'Enter') {
      event.preventDefault();
      if (isHeld) {
        void save(now.current.order, id);
        return;
      }
      const ids = items.map((item) => item.id);
      show(ids, id);
      setStatus(
        `${labelOf(id)} is picked up at ${place(ids.indexOf(id))}. ` +
          'Use the arrow keys to move it, Space to save, and Escape to stop.'
      );
    } else if (isHeld && event.key === 'ArrowUp') {
      event.preventDefault();
      step(id, -1);
    } else if (isHeld && event.key === 'ArrowDown') {
      event.preventDefault();
      step(id, 1);
    } else if (isHeld && event.key === 'Escape') {
      event.preventDefault();
      cancel(id);
    }
  };

  // A person who leaves the handle does not want to move the row. A new render also takes the
  // focus away for a moment, so look after it.
  const onBlur = (id: string) => () => {
    setTimeout(() => {
      const isHeld = now.current.held === id && !stopPointer.current;
      if (isHeld && document.activeElement !== handleOf(id)) {
        show(null, null);
        setStatus(`${labelOf(id)} did not move.`);
      }
    });
  };

  /** Moves the row past each row that the pointer passed. */
  const follow = (id: string, y: number) => {
    const { order: ids } = now.current;
    const boxOf = (index: number) =>
      handleOf(ids[index])?.closest('tr')?.getBoundingClientRect();
    const from = ids.indexOf(id);
    let to = from;
    let box = boxOf(to + 1);
    while (box && y > box.top + box.height * PASS) box = boxOf(++to + 1);
    if (to === from) {
      box = boxOf(to - 1);
      while (box && y < box.bottom - box.height * PASS) box = boxOf(--to - 1);
    }
    if (to !== from) show(move(ids, from, to), id);
  };

  const onPointerDown = (id: string) => (event: PointerEvent) => {
    if (event.button !== 0 || saving.current || stopPointer.current) return;
    const ids = items.map((item) => item.id);
    let y = event.clientY;
    const start = y;
    show(ids, id);

    const timer = setInterval(() => {
      const by =
        y < EDGE_PX
          ? -SCROLL_PX
          : y > window.innerHeight - EDGE_PX
            ? SCROLL_PX
            : 0;
      // A click near the edge must not scroll.
      if (!by || Math.abs(y - start) < 4) return;
      window.scrollBy(0, by);
      follow(id, y);
    }, 16);
    const onMove = (moved: globalThis.PointerEvent) => {
      // The button came up outside the window, and no event told us.
      if (!moved.buttons) {
        onCancel();
        return;
      }
      y = moved.clientY;
      follow(id, y);
    };
    const end = () => {
      clearInterval(timer);
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
      window.removeEventListener('pointercancel', onCancel);
      window.removeEventListener('keydown', onKey, true);
      stopPointer.current = undefined;
    };
    const onCancel = () => {
      end();
      cancel(id);
    };
    const onUp = () => {
      end();
      const moved = now.current.order;
      // A click without a move changes nothing, and needs no message.
      if (moved.every((value, index) => value === ids[index])) show(null, null);
      else void save(moved, id);
    };
    const onKey = (pressed: globalThis.KeyboardEvent) => {
      // The mouse holds the row now, so the keyboard must not move it too.
      pressed.preventDefault();
      pressed.stopPropagation();
      if (pressed.key === 'Escape') onCancel();
    };
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
    window.addEventListener('pointercancel', onCancel);
    window.addEventListener('keydown', onKey, true);
    stopPointer.current = end;
  };

  return {
    rows,
    held,
    status,
    handleProps: (id: string) => ({
      'data-move': id,
      onKeyDown: onKeyDown(id),
      onPointerDown: onPointerDown(id),
      onBlur: onBlur(id),
    }),
    /** For a menu: moves the row by one place and saves. */
    moveBy: async (id: string, by: number) => {
      if (saving.current || now.current.held) return;
      const ids = items.map((item) => item.id);
      await save(move(ids, ids.indexOf(id), ids.indexOf(id) + by), id);
    },
  };
};
