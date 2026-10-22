import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { createI18n } from 'vue-i18n';
import { NButton } from 'naive-ui';
import { flushPromises, shallowMount } from '@vue/test-utils';
import Settings from '@/views/pqc/payment/modules/experiment-settings.vue';
import { usePqcExperimentStore } from '@/service/pqc/legacy-experiment-store';

vi.mock('@/service/pqc/api', () => ({ PqcControlError: class extends Error {} }));

describe('legacy configuration inspection', () => {
  beforeEach(() => setActivePinia(createPinia()));
  it('disables execution without a perpetual loading spinner and makes no preview or create request', async () => {
    const store = usePqcExperimentStore();
    const submit = vi.spyOn(store, 'submit');
    const preview = vi.spyOn(store, 'makePreview');
    const create = vi.spyOn(store, 'createBatches');
    const wrapper = shallowMount(Settings, {
      props: { readOnly: true },
      global: {
        plugins: [createI18n({ legacy: false, locale: 'zh-CN' })],
        stubs: {
          NAlert: true,
          NCheckbox: true,
          NDataTable: true,
          NInput: true,
          NModal: true,
          NSelect: true,
          NSpin: true,
          NTag: true
        }
      }
    });
    const start = wrapper
      .findAllComponents(NButton)
      .find(button => button.attributes('data-testid') === 'pqc-experiment-start')!;
    expect(start.props('disabled')).toBe(true);
    expect(start.props('loading')).toBe(false);
    start.vm.$emit('click');
    await flushPromises();
    expect(submit).not.toHaveBeenCalled();
    expect(preview).not.toHaveBeenCalled();
    expect(create).not.toHaveBeenCalled();
    wrapper.unmount();
    store.release();
  });
});
