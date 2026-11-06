import type { Choice } from './benchmark-api';

export type SelectionDimension = 'signature' | 'kem' | 'network' | 'protocol' | 'dataset' | 'limit';
export interface SelectionIssue {
  dimension: SelectionDimension;
  id?: string;
  label: string;
  message: string;
}

/** Project catalog capabilities into the current draft without changing the raw catalog. */
export function contextualChoices(
  items: Choice[],
  mode: 'pure_pqc' | 'hybrid',
  group: string,
  level: number
): Choice[] {
  return items.map(item => {
    let reason: string | null = null;
    if (!item.available) reason = item.reason || '当前实现不可用';
    else if ((mode === 'pure_pqc' && item.collection === '经典') || (item.modes && !item.modes.includes(mode)))
      reason = '不支持当前 TLS 模式';
    else if (mode === 'hybrid' && item.classical_groups && !item.classical_groups.includes(group))
      reason = '不支持当前经典组';
    else if (level && item.collection === 'NIST') {
      if (item.security_level == null) reason = '安全类别未提供，无法按此门槛纳入';
      else if (item.security_level < level) reason = '低于所选安全类别';
    }
    return { ...item, available: !reason, reason };
  });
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
