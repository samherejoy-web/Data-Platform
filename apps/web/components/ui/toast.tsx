import {
  CheckCircleIcon,
  ExclamationCircleIcon,
  XMarkIcon,
} from '@heroicons/react/24/outline';
import cn from 'classnames';
import { Toaster as HotToaster, toast as hotToast } from 'react-hot-toast';

const show = (message: string, error: boolean) =>
  hotToast.custom(
    ({ id, visible }) => (
      <div
        className={cn(
          'flex w-[min(380px,calc(100vw-32px))] items-start gap-2.5 rounded-[10px] border border-ln bg-p2 p-3 text-ink shadow-[0_18px_50px_#0009] transition-opacity',
          visible ? 'opacity-100' : 'opacity-0'
        )}
      >
        {error ? (
          <ExclamationCircleIcon
            className="mt-px size-5 shrink-0 text-no"
            aria-hidden="true"
          />
        ) : (
          <CheckCircleIcon
            className="mt-px size-5 shrink-0 text-ok"
            aria-hidden="true"
          />
        )}
        <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">
          {message}
        </span>
        <button
          type="button"
          aria-label="Close message"
          onClick={() => hotToast.dismiss(id)}
          className="-m-1 rounded-[7px] p-1.5 text-mut hover:text-ink"
        >
          <XMarkIcon className="size-4" aria-hidden="true" />
        </button>
      </div>
    ),
    // An error stays until the user closes it.
    { duration: error ? Infinity : 6000 }
  );

// The errors that are open now.
const errors = new Set<string>();

export const toast = {
  success: (message: string) => {
    toast.clearErrors();
    show(message, false);
  },
  error: (message: string) => {
    errors.add(show(message, true));
  },
  /** The next try and the next page start without the old errors. */
  clearErrors: () => {
    errors.forEach((id) => hotToast.dismiss(id));
    errors.clear();
  },
};

/** Put it one time in the page, inside BrandProvider. */
export const Toaster = () => (
  // The live region exists before the first message, so a screen reader reads each message.
  <div aria-live="polite" data-ui-messages="">
    <HotToaster position="bottom-right" />
  </div>
);
