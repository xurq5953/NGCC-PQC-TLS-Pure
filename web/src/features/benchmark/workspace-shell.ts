import type { InjectionKey } from 'vue';

export type WorkspacePage = 'business' | 'tls' | 'results';
export const workspaceShellKey: InjectionKey<boolean> = Symbol('pqc-workspace-shell');

export function workspacePageForRoute(route: { path: string; query: Record<string, unknown> }): WorkspacePage | null {
  if (route.path === '/pqc/payment/workbench') return 'business';
  if (route.path === '/pqc/dashboard/cockpit') return 'results';
  if (route.path === '/pqc/benchmark') {
    return import.meta.env.VITE_PQC_PAYMENT_ENABLED === 'false' && route.query.step !== 'tls' ? 'business' : 'tls';
  }
  return null;
}
