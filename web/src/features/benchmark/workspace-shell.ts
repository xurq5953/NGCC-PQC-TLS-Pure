import type { InjectionKey } from 'vue';

export type WorkspacePage = 'tls' | 'results';
export const workspaceShellKey: InjectionKey<boolean> = Symbol('pqc-workspace-shell');

export function workspacePageForRoute(route: { path: string; query: Record<string, unknown> }): WorkspacePage | null {
  if (route.path === '/pqc/benchmark') return 'tls';
  if (route.path === '/pqc/dashboard/cockpit') return 'results';
  return null;
}
