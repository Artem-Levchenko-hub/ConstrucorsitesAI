export const maxStaffEnabled = process.env.NEXT_PUBLIC_MAX_STAFF_ENABLED === "true";

export const MAX_STAFF_PATH = "/max/staff";
export const MAX_STAFF_JOIN_PATH = "/max/staff/join";
export const MAX_BOOKING_TEAM_PATH = "/max/booking-team";
export const MAX_BOOKING_JOIN_PATH = `${MAX_BOOKING_TEAM_PATH}/join`;
// Next strips a bare "#"; a non-empty fragment overwrites the invitation token.
export const MAX_STAFF_DISABLED_REDIRECT = "/max#top";

export function maxStaffProjectPath(projectId: string, bookingOnly = false): string {
  return `${bookingOnly ? MAX_BOOKING_TEAM_PATH : MAX_STAFF_PATH}/${encodeURIComponent(projectId)}`;
}

/** Pass only a known staff pathname across auth, never an invitation token. */
export function maxStaffReturnPath(raw: unknown): string | null {
  if (typeof raw !== "string") return null;
  const path = raw.split(/[?#]/, 1)[0];
  return [MAX_STAFF_PATH, MAX_STAFF_JOIN_PATH, MAX_BOOKING_TEAM_PATH, MAX_BOOKING_JOIN_PATH].includes(path) ||
    /^\/max\/(?:staff|booking-team)\/[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}$/i.test(path) ? path : null;
}

export function enabledMaxStaffReturnPath(raw: unknown, legacyStaffEnabled: boolean): string | null {
  const path = maxStaffReturnPath(raw);
  return path && (legacyStaffEnabled || path === MAX_BOOKING_TEAM_PATH || path.startsWith(MAX_BOOKING_TEAM_PATH + "/")) ? path : null;
}

export function isMaxStaffJoinPath(path: string): boolean {
  return path === MAX_STAFF_JOIN_PATH || path === MAX_BOOKING_JOIN_PATH;
}
