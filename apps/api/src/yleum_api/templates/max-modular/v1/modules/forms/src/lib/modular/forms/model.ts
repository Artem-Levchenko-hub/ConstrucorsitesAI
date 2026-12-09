export const formFieldKinds = ["text", "number", "select", "checkbox"] as const;
export type FormFieldKind = typeof formFieldKinds[number];
export const formRequestStatuses = ["new", "in_progress", "completed", "cancelled"] as const;
export type FormRequestStatus = typeof formRequestStatuses[number];

export const requestStatusLabels: Record<FormRequestStatus, string> = {
  new: "Новая", in_progress: "В работе", completed: "Выполнена", cancelled: "Отменена",
};

export const requestTransitions = {
  new: ["in_progress", "cancelled"], in_progress: ["completed", "cancelled"], completed: [], cancelled: [],
} as const satisfies Readonly<Record<FormRequestStatus, readonly FormRequestStatus[]>>;

export const maxFormFields = 16;
export const maxFormOptions = 12;
export const maxAnswerLength = 600;
export const quantityPattern = "[0-9]{1,5}([.,][0-9]{1,2})?";
const quantityFormat = new RegExp(`^${quantityPattern}$`);
const maxQuoteMinor = 1_000_000_000;

export type FormCondition = { fieldId: string; value: string };
export type FormField = {
  id: string;
  label: string;
  kind: FormFieldKind;
  required: boolean;
  options: string[];
  priceMinor: number | null;
  tiers?: { from:number; minor:number }[];
  showWhen: FormCondition | null;
};

export type FormDefinition = {
  title: string;
  description: string;
  fields: FormField[];
  basePriceMinor: number | null;
  minimumMinor?:number;
  validDays?:number;
  retainDays?:number;
  issuer?:string;
  logo?:string;
  acceptsRequests: boolean;
  published: boolean;
};

export type FormAnswer = { label: string; value: string };
export type QuoteLine = { label: string; unitMinor: number; quantity: number; totalMinor: number };

export function conditionChoices(field: Pick<FormField, "kind" | "options">): [string, string][] {
  if (field.kind === "checkbox") return [["yes", "Отмечено"], ["no", "Не отмечено"]];
  if (field.kind === "select") return field.options.map(option => [option, option]);
  return [];
}

export function visibleFormFields(fields: FormField[], read: (id: string) => unknown): FormField[] {
  const visibleValues = new Map<string, unknown>();
  return fields.filter(field => {
    const show = !field.showWhen || visibleValues.get(field.showWhen.fieldId) === field.showWhen.value;
    if (show) {
      const value = read(field.id);
      visibleValues.set(field.id, field.kind === "checkbox" ? (value === "yes" ? "yes" : "no") : value);
    }
    return show;
  });
}

export function hasFormPricing(form: FormDefinition) {
  return !!form.minimumMinor || form.basePriceMinor !== null || form.fields.some(field => field.priceMinor !== null);
}

function parseQuantity(value: string) {
  const [whole, fraction = ""] = value.split(/[.,]/);
  return Number(whole) * 100 + Number(fraction.padEnd(2, "0"));
}

function priceLine(label: string, unitMinor: number, quantityHundredths: number): QuoteLine {
  return {
    label, unitMinor, quantity: quantityHundredths / 100,
    totalMinor: Number((BigInt(unitMinor) * BigInt(quantityHundredths) + 50n) / 100n),
  };
}

export function evaluateForm(form: FormDefinition, data: FormData, calculator: boolean) {
  const errors: Record<string, string> = {};
  const answers: FormAnswer[] = [];
  const priced = calculator && hasFormPricing(form);
  const lines: QuoteLine[] = [];
  if (priced && form.basePriceMinor !== null) lines.push(priceLine("Базовая стоимость", form.basePriceMinor, 100));

  for (const field of visibleFormFields(form.fields, id => data.get(id))) {
    const values = data.getAll(field.id);
    const value = values[0] ?? "";
    if (values.length > 1 || typeof value !== "string") {
      errors[field.id] = "Проверьте значение";
      continue;
    }
    const answer = value.trim();
    let quantity = 0;
    let display = answer;
    if (field.kind === "checkbox") {
      if (value !== "yes" && (value !== "" || field.required)) {
        errors[field.id] = field.required ? "Поставьте отметку" : "Проверьте отметку";
        continue;
      }
      quantity = value === "yes" ? 100 : 0;
      display = quantity ? "Да" : "Нет";
    } else if (!answer) {
      if (field.required) errors[field.id] = "Ответьте на вопрос";
      continue;
    } else if (field.kind === "number") {
      if (!quantityFormat.test(answer)) {
        errors[field.id] = "Введите число до 99 999,99 с двумя знаками после запятой";
        continue;
      }
      quantity = parseQuantity(answer);
      display = String(quantity / 100).replace(".", ",");
    } else if (field.kind === "select" && !field.options.includes(value)) {
      errors[field.id] = "Выберите вариант из списка";
      continue;
    } else if (answer.length > maxAnswerLength) {
      errors[field.id] = `Введите до ${maxAnswerLength} символов`;
      continue;
    }
    answers.push({ label: field.label, value: display });
    if (priced && field.priceMinor !== null && quantity) {
      const rate = field.tiers?.filter(tier => quantity >= tier.from * 100).at(-1)?.minor ?? field.priceMinor;
      lines.push(priceLine(field.label, rate, quantity));
    }
  }

  const subtotal = lines.reduce((sum, line) => sum + line.totalMinor, 0);
  const total = priced ? Math.max(subtotal, form.minimumMinor ?? 0) : subtotal;
  if (total > subtotal) lines.push(priceLine("До минимальной стоимости", total - subtotal, 100));
  if (total > maxQuoteMinor) errors.form = "Сумма превышает 10 000 000 ₽. Уменьшите количество.";
  const quoted = priced && !Object.keys(errors).length;
  return { answers, errors, quoteMinor: quoted ? total : null, quoteLines: quoted ? lines : null };
}

export function cleaningStarter(calculator: boolean, acceptsRequests = false): FormDefinition {
  return {
    title: "Уборка квартиры", description: "Укажите площадь и выберите дополнительные услуги.",
    basePriceMinor: null, acceptsRequests, published: true,
    fields: [
      {
        id: "41cddf4c-ad4c-44f4-aa2f-87ed054ed60b", label: "Площадь, м²", kind: "number",
        required: true, options: [], priceMinor: calculator ? 8000 : null, showWhen: null,
      },
      {
        id: "e11ade88-cd69-47f0-b12b-fbf42174f08c", label: "Помыть духовку", kind: "checkbox",
        required: false, options: [], priceMinor: calculator ? 60000 : null, showWhen: null,
      },
    ],
  };
}
