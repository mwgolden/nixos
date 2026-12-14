// The signed-in account's role, for hiding what it can't do. The server
// checks every request itself (ui/server/access.py); this only keeps the
// page from offering buttons that would be refused.

import { createContext, useContext } from "react";

export type Role = "viewer" | "operator" | "admin";
const ORDER: Role[] = ["viewer", "operator", "admin"];

export const RoleContext = createContext<Role>("viewer");

export function useCan(needed: Role) {
  return ORDER.indexOf(useContext(RoleContext)) >= ORDER.indexOf(needed);
}
