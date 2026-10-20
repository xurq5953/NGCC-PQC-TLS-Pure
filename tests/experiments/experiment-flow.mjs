/** Real UI helpers shared by live browser gates and packaged smoke tests. */
export async function createManagedBatches(page, counts, { normalizeControl, safePath, prefix }) {
  await page.getByTestId('pqc-dataset-clear').click();
  await page.getByTestId('pqc-dataset-add').click();
  const modal = page.locator('.n-modal:visible');
  for (const count of [1,100,1000]) {
    const checkbox = modal.getByRole('checkbox', { name: `${count} 笔`, exact: true });
    await checkbox.setChecked(counts.includes(count));
  }
  const response = page.waitForResponse(value => value.request().method() === 'POST' && safePath(value.request()) === `${prefix}/datasets`, { timeout: 30000 });
  await page.getByTestId('pqc-dataset-create').click();
  const reply = await response;
  const result = normalizeControl(reply.status(), await reply.json());
  if (result.datasets.length !== counts.length || result.datasets.some(item => item.state !== 'FROZEN' || !counts.includes(item.item_count) || !Number.isInteger(item.seed) || item.seed < 0 || item.seed > 0xffffffff)) throw new Error('Managed batches were not created atomically with uint32 seeds');
  await modal.waitFor({ state: 'hidden' });
  return result.datasets;
}

export async function selectLeaves(page, signatures, keys, scenarios=['normal']) {
  await page.getByTestId('pqc-signatures-clear').click();
  await page.getByTestId('pqc-keys-clear').click();
  for (const sig of signatures) await page.getByTestId(`pqc-signature-leaf-${sig.algorithm_id}-${sig.parameter_set_id}-${sig.implementation_id}`).check();
  for (const key of keys) await page.getByTestId(`pqc-ke-leaf-${key}`).check();
  await page.getByRole('checkbox', { name: '正常', exact:true }).setChecked(scenarios.includes('normal'));
  const fault = page.getByRole('checkbox', { name: /固定故障：首笔传输副本金额/ });
  if (await fault.isEnabled()) await fault.setChecked(scenarios.includes('first-amount-plus-one'));
}

export async function submitGroup(page, { normalizeControl, safePath, prefix }) {
  const previewResponse = page.waitForResponse(value => value.request().method() === 'POST' && safePath(value.request()) === `${prefix}/experiments/preview`, {timeout: 30000});
  await page.getByTestId('pqc-experiment-preview').click();
  const reply = await previewResponse;
  const preview = normalizeControl(reply.status(), await reply.json());
  if (!preview.can_execute || !preview.preview_hash || preview.cases.length !== preview.case_count) throw new Error('Full preview was not executable');
  const createResponse = page.waitForResponse(value => value.request().method() === 'POST' && safePath(value.request()) === `${prefix}/experiments`, {timeout: 30000});
  await page.getByTestId('pqc-experiment-start').click();
  const created = await createResponse;
  const group = normalizeControl(created.status(), await created.json());
  if (group.case_count !== preview.case_count) throw new Error('Group lost preview combinations');
  return { group, preview };
}

export async function openOnlyChild(page, group, { normalizeControl, safePath, prefix }) {
  if (group.case_count !== 1) throw new Error('Legacy single-Run helper requires exactly one Case');
  await page.getByTestId('pqc-experiment-results').waitFor({state:'visible'});
  const button = page.getByTestId('pqc-experiment-results').getByRole('button', {name:'打开子 Run / 握手证据',exact:true});
  await button.waitFor({state:'visible', timeout:30000});
  await button.click();
  await page.waitForURL(value => value.searchParams.has('run_id'), {timeout:30000});
  return { run_id: new URL(page.url()).searchParams.get('run_id'), dataset_id: group.selection_snapshot.dataset_ids[0] };
}
