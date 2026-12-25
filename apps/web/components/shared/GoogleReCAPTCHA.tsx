import React from 'react';
import ReCAPTCHA from 'react-google-recaptcha';

interface Props {
  recaptchaRef: React.RefObject<ReCAPTCHA>;
  onChange: (token: string) => void;
  siteKey: string | null;
}

const GoogleReCAPTCHA = ({ recaptchaRef, onChange, siteKey }: Props) => {
  if (!siteKey) {
    return null;
  }

  return (
    <div className="overflow-x-auto">
      <ReCAPTCHA
        ref={recaptchaRef}
        // The token is null after its end time.
        onChange={(token) => onChange(token ?? '')}
        sitekey={siteKey}
        theme="dark"
      />
    </div>
  );
};

export default GoogleReCAPTCHA;
