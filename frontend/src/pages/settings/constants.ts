import { DEFAULT_PREFS } from "../../utils/defaultPrefs";

// tsconfig targets ES2020, which predates Intl.supportedValuesOf's types.
const supportedValuesOf = (Intl as unknown as { supportedValuesOf?: (key: string) => string[] })
  .supportedValuesOf;
export const TIMEZONE_OPTIONS: string[] = supportedValuesOf
  ? supportedValuesOf("timeZone")
  : [DEFAULT_PREFS.timezone];

export const REMINDER_HOUR_OPTIONS: { hour: number; label: string }[] = [
  { hour: 6, label: "6am" },
  { hour: 9, label: "9am" },
  { hour: 12, label: "12pm" },
  { hour: 14, label: "2pm" },
  { hour: 17, label: "5pm" },
  { hour: 19, label: "7pm" },
  { hour: 21, label: "9pm" },
];
export const DEFAULT_REMINDER_HOURS_LABEL = "9am, 2pm, 7pm";
