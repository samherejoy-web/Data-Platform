/** A line between two groups of a form, with an optional word in the middle. */
const Separator = ({ text }: { text?: string }) =>
  text ? (
    <div className="my-5 flex items-center gap-3 text-sm text-mut before:h-px before:flex-1 before:bg-ln after:h-px after:flex-1 after:bg-ln">
      {text}
    </div>
  ) : (
    <hr className="my-5 border-ln" />
  );

export default Separator;
