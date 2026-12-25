import type { useFormik } from 'formik';
import { type FormHTMLAttributes, useEffect, useRef } from 'react';
import { toast } from '../ui/toast';

/** A form of formik. After a submit with a bad value, the first bad field gets the focus. */
const Form = ({
  formik: { submitCount, isSubmitting, isValid, handleSubmit },
  onTry,
  ...props
}: Omit<FormHTMLAttributes<HTMLFormElement>, 'onSubmit'> & {
  formik: Pick<
    ReturnType<typeof useFormik>,
    'submitCount' | 'isSubmitting' | 'isValid' | 'handleSubmit'
  >;
  /** Runs at each submit, also with a bad value. */
  onTry?: () => void;
}) => {
  const form = useRef<HTMLFormElement>(null);

  useEffect(() => {
    if (submitCount && !isSubmitting && !isValid)
      form.current
        ?.querySelector<HTMLElement>('[aria-invalid="true"]')
        ?.focus();
    // Only the end of a submit moves the focus. A correction of a value does not.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [submitCount, isSubmitting]);

  return (
    <form
      {...props}
      ref={form}
      noValidate
      onSubmit={(event) => {
        toast.clearErrors();
        onTry?.();
        handleSubmit(event);
      }}
    />
  );
};

export default Form;
