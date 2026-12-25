import { Field } from '../ui/field';
import { Input } from '../ui/input';
import CopyToClipboardButton from './CopyToClipboardButton';

const InputWithCopyButton = ({
  label,
  value,
}: {
  label: string;
  value: string;
}) => (
  <Field label={label}>
    {(props) => (
      <div className="flex gap-2">
        <Input {...props} value={value} readOnly />
        <CopyToClipboardButton value={value} label={label} />
      </div>
    )}
  </Field>
);

export default InputWithCopyButton;
