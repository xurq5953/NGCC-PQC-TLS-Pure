import type { CustomRoute, ElegantConstRoute, ElegantRoute } from '@elegant-router/types';
import { generatedRoutes } from '../elegant/routes';
import { layouts, views } from '../elegant/imports';
import { transformElegantRoutesToVueRoutes } from '../elegant/transform';

/**
 * custom routes
 *
 * @link https://github.com/soybeanjs/elegant-router?tab=readme-ov-file#custom-route
 */
const customRoutes: CustomRoute[] = [];

export const guestHomeRoute = 'pqc_benchmark';

export const guestRoutes: ElegantConstRoute[] = [
  {
    name: 'pqc',
    path: '/pqc',
    component: 'layout.base',
    meta: { title: 'pqc', i18nKey: 'route.pqc', icon: 'mdi:shield-key-outline', constant: true },
    children: [
      {
        name: guestHomeRoute,
        path: '/pqc/benchmark',
        component: 'view.pqc_benchmark',
        meta: { title: guestHomeRoute, i18nKey: 'route.pqc_benchmark', order: 1 }
      },
      {
        name: 'pqc_dashboard_cockpit',
        path: '/pqc/dashboard/cockpit',
        component: 'view.pqc_dashboard_cockpit',
        meta: { title: 'pqc_dashboard_cockpit', i18nKey: 'route.pqc_dashboard_cockpit', order: 2 }
      }
    ]
  }
];

/** create routes when the auth route mode is static */
export function createStaticRoutes() {
  const constantRoutes: ElegantRoute[] = [];

  const authRoutes: ElegantRoute[] = [];

  [...customRoutes, ...generatedRoutes].forEach(item => {
    if (item.meta?.constant) {
      constantRoutes.push(item);
    } else {
      authRoutes.push(item);
    }
  });

  return {
    constantRoutes,
    authRoutes
  };
}

/**
 * Get auth vue routes
 *
 * @param routes Elegant routes
 */
export function getAuthVueRoutes(routes: ElegantConstRoute[]) {
  return transformElegantRoutesToVueRoutes(routes, layouts, views);
}
