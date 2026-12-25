import { buttonClass } from './ui/button';

/** The classes for the forms of @boxyhq/react-ui. styles/sso-library.css has the other rules. */
export const ssoLibraryClasses = {
  button: {
    ctoa: buttonClass('primary'),
    destructive: buttonClass('danger'),
    cancel: buttonClass('secondary'),
  },
  confirmationPrompt: {
    button: {
      ctoa: buttonClass('danger'),
      cancel: buttonClass('secondary'),
    },
  },
  section: 'mb-8',
};
