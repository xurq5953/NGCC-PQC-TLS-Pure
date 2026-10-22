import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { flushPromises, mount } from '@vue/test-utils';
import { usePqcExperimentStore } from '@/service/pqc/experiment-store';
import BusinessPage from '../BusinessPage.vue';

vi.mock('@/service/pqc/benchmark-api', () => ({ preview: vi.fn() }));
vi.mock('@/service/pqc/control-api', () => ({ PqcControlError: class extends Error {} }));

function render(prepareDataset = vi.fn<() => Promise<boolean>>().mockResolvedValue(true)) {
  const wrapper = mount(BusinessPage, {
    props: { prepareDataset },
    global: {
      stubs: {
        DatasetDrawer: true,
        NCard: { template: '<div><slot /></div>' },
        NFormItem: { template: '<div><slot /></div>' },
        NSpace: { template: '<div><slot /></div>' },
        NAlert: { template: '<div><slot /></div>' },
        NInputNumber: true,
        NRadioGroup: { template: '<div><slot /></div>' },
        NRadioButton: true,
        NButton: { props: ['disabled'], template: '<button :disabled="disabled"><slot /></button>' }
      }
    }
  });
  return { wrapper, prepareDataset, next: () => wrapper.get('[data-testid="pqc-business-next"]').trigger('click') };
}

describe('business confirmation', () => {
  beforeEach(() => {
    localStorage.clear();
    setActivePinia(createPinia());
    usePqcExperimentStore().activateReadOnly();
  });

  it('prepares automatic payment data before advancing and locks duplicate clicks', async () => {
    let resolve!: (value: boolean) => void;
    const prepare = vi.fn(
      () =>
        new Promise<boolean>(done => {
          resolve = done;
        })
    );
    const { wrapper, next } = render(prepare);
    await next();
    await next();
    expect(prepare).toHaveBeenCalledTimes(1);
    expect(wrapper.emitted('confirmed')).toBeUndefined();
    resolve(true);
    await flushPromises();
    expect(wrapper.emitted('confirmed')).toHaveLength(1);
    wrapper.unmount();
  });

  it('stays on business settings after generation fails and allows retry', async () => {
    const { wrapper, prepareDataset, next } = render();
    prepareDataset.mockResolvedValueOnce(false);
    await next();
    await flushPromises();
    expect(wrapper.emitted('confirmed')).toBeUndefined();
    await next();
    await flushPromises();
    expect(wrapper.emitted('confirmed')).toHaveLength(1);
    wrapper.unmount();
  });

  it('blocks invalid call counts and unavailable existing data', async () => {
    const store = usePqcExperimentStore();
    store.repetitions = 0;
    const { wrapper, prepareDataset, next } = render();
    await next();
    expect(prepareDataset).not.toHaveBeenCalled();
    store.repetitions = 5;
    store.selectDataset('missing');
    await flushPromises();
    await next();
    expect(wrapper.emitted('confirmed')).toBeUndefined();
    wrapper.unmount();
  });
});
