import type { SyntheticEvent } from "react";
import { Input } from "@/components/ui/input";

const PHONE_PREFIX = "+7";
const MOBILE_PATTERN = String.raw`\s*\+?[ \(\)\-]*[78][ \(\)\-]*9(?:[ \(\)\-]*[0-9]){9}[ \(\)\-]*\s*`;

function placeCaretAfterPrefix({ currentTarget: input, type }: SyntheticEvent<HTMLInputElement>) {
  if (input.value !== PHONE_PREFIX) return;
  if (type === "click" && input.selectionStart === 0 && input.selectionEnd === PHONE_PREFIX.length) return;
  input.setSelectionRange(PHONE_PREFIX.length, PHONE_PREFIX.length);
}

export function PhoneField({ id, value, onValueChange, className, disabled }: {
  id: string;
  value: string;
  onValueChange: (value: string) => void;
  className?: string;
  disabled?: boolean;
}) {
  return <Input
    id={id}
    name="phone"
    type="tel"
    inputMode="tel"
    autoComplete="tel"
    required
    pattern={MOBILE_PATTERN}
    title="Введите российский мобильный номер целиком"
    value={value || PHONE_PREFIX}
    disabled={disabled}
    className={className}
    onChange={event => onValueChange(event.target.value)}
    onFocus={placeCaretAfterPrefix}
    onClick={placeCaretAfterPrefix}
    onPaste={event => {
      const input = event.currentTarget;
      const replacesNumber = input.selectionStart === 0 && input.selectionEnd === input.value.length;
      if (input.value !== PHONE_PREFIX && !replacesNumber) return;
      const pasted = event.clipboardData.getData("text").trim();
      if (!/^\+?[0-9 ()-]+$/.test(pasted)) return;
      const digits = pasted.replace(/\D/g, "");
      if (pasted.startsWith("+") && digits.length !== 11) return;
      const national = /^[78]9[0-9]{9}$/.test(digits) ? digits.slice(1) : digits;
      if (!/^9[0-9]{9}$/.test(national)) return;
      event.preventDefault();
      onValueChange(PHONE_PREFIX + national);
    }}
  />;
}
