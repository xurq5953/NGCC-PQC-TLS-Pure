import type { Choice } from './benchmark-api';

export type SelectionDimension = 'signature' | 'kem' | 'network' | 'protocol' | 'dataset' | 'limit';
export interface SelectionIssue {
  dimension: SelectionDimension;
  id?: string;
  label: string;
  message: string;
}

export function selectableChoices<T extends Choice>(items: T[]): T[] {
  return items.map(item =>
    item.available
      ? item
      : { ...item, available: true, runtime_issue: item.runtime_issue || item.reason || '当前运行时可能缺少接入' }
  );
}

export function selectionIssues(ids: string[], choices: Choice[], dimension: SelectionDimension): SelectionIssue[] {
  return ids.flatMap(id => {
    const item = choices.find(choice => choice.id === id);
    if (item?.available) return [];
    return [{ dimension, id, label: item?.label ?? id, message: item?.reason || '目录中已不存在，请移除后重新选择' }];
  });
}

export function collectionName(item: Choice): string {
  return ['NIST', 'NGCC', '经典'].includes(item.collection ?? '') ? item.collection! : '其他';
}

export function matchesChoice(item: Choice, query: string): boolean {
  return `${item.label} ${item.family ?? ''} ${item.parameter_set ?? ''} ${item.id}`
    .toLocaleLowerCase()
    .includes(query.trim().toLocaleLowerCase());
}
