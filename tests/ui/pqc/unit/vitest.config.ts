import { fileURLToPath } from 'node:url';
import vue from '@vitejs/plugin-vue';

const projectRoot = fileURLToPath(new URL('../../../../', import.meta.url));
const webSrc = fileURLToPath(new URL('../../../../web/src/', import.meta.url));

export default {
  plugins: [vue()],
  root: projectRoot,
  resolve: {
    alias: { '@': webSrc }
  },
  test: {
    environment: 'happy-dom',
    include: ['tests/ui/pqc/unit/**/*.test.ts'],
    globals: true
  }
};
