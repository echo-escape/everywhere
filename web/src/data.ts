import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

export const ITEMS_PER_PAGE = 20;

export type KnowledgeItem = {
  slug: string;
  title: string;
  source: string | null;
  published_at: string;
  summary_zh: string;
  key_points_zh: string[];
  topic_tags_zh: string[];
  follow_up_items_zh: string[];
  limitations_zh: string | null;
  original_url: string | null;
};

export type KnowledgeSnapshot = {
  schema_version: 1;
  generated_at: string;
  content_hash: string;
  items: KnowledgeItem[];
};

const SNAPSHOT_KEYS = ['schema_version', 'generated_at', 'content_hash', 'items'];
const ITEM_KEYS = [
  'slug',
  'title',
  'source',
  'published_at',
  'summary_zh',
  'key_points_zh',
  'topic_tags_zh',
  'follow_up_items_zh',
  'limitations_zh',
  'original_url',
];

function hasExactKeys(value: Record<string, unknown>, expected: string[]) {
  const actual = Object.keys(value).sort();
  return actual.length === expected.length && actual.every((key, index) => key === [...expected].sort()[index]);
}

function requiredString(value: unknown, name: string) {
  if (typeof value !== 'string' || value.trim() === '') {
    throw new Error(`Invalid public snapshot: ${name} must be a non-empty string`);
  }
  return value;
}

function nullableString(value: unknown, name: string) {
  if (value !== null && typeof value !== 'string') {
    throw new Error(`Invalid public snapshot: ${name} must be a string or null`);
  }
  return value;
}

function stringList(value: unknown, name: string) {
  if (!Array.isArray(value) || value.some((item) => typeof item !== 'string')) {
    throw new Error(`Invalid public snapshot: ${name} must be a string array`);
  }
  return value;
}

function validPublishedAt(value: unknown) {
  const publishedAt = requiredString(value, 'published_at');
  if (Number.isNaN(Date.parse(publishedAt))) {
    throw new Error('Invalid public snapshot: published_at must be a valid date');
  }
  return publishedAt;
}

function validOriginalUrl(value: string | null) {
  if (value === null) return value;
  try {
    const url = new URL(value);
    return url.protocol === 'http:' || url.protocol === 'https:' ? value : null;
  } catch {
    return null;
  }
}

function parseItem(value: unknown, index: number): KnowledgeItem {
  if (value === null || typeof value !== 'object' || !hasExactKeys(value as Record<string, unknown>, ITEM_KEYS)) {
    throw new Error(`Invalid public snapshot: item ${index} has an unexpected schema`);
  }

  const item = value as Record<string, unknown>;
  return {
    slug: requiredString(item.slug, `items[${index}].slug`),
    title: requiredString(item.title, `items[${index}].title`),
    source: nullableString(item.source, `items[${index}].source`),
    published_at: validPublishedAt(item.published_at),
    summary_zh: requiredString(item.summary_zh, `items[${index}].summary_zh`),
    key_points_zh: stringList(item.key_points_zh, `items[${index}].key_points_zh`),
    topic_tags_zh: stringList(item.topic_tags_zh, `items[${index}].topic_tags_zh`),
    follow_up_items_zh: stringList(item.follow_up_items_zh, `items[${index}].follow_up_items_zh`),
    limitations_zh: nullableString(item.limitations_zh, `items[${index}].limitations_zh`),
    original_url: validOriginalUrl(nullableString(item.original_url, `items[${index}].original_url`)),
  };
}

export function loadSnapshot(): KnowledgeSnapshot {
  const dataFile = process.env.KNOWLEDGE_SITE_DATA_FILE;
  if (!dataFile) {
    throw new Error('KNOWLEDGE_SITE_DATA_FILE is required for a static site build');
  }

  let parsed: unknown;
  try {
    parsed = JSON.parse(readFileSync(resolve(dataFile), 'utf8'));
  } catch (error) {
    throw new Error(`Unable to read public knowledge snapshot: ${error instanceof Error ? error.message : String(error)}`);
  }

  if (
    parsed === null ||
    typeof parsed !== 'object' ||
    !hasExactKeys(parsed as Record<string, unknown>, SNAPSHOT_KEYS)
  ) {
    throw new Error('Invalid public snapshot: root schema does not match the approved contract');
  }

  const snapshot = parsed as Record<string, unknown>;
  if (snapshot.schema_version !== 1) {
    throw new Error('Invalid public snapshot: unsupported schema_version');
  }
  if (!Array.isArray(snapshot.items)) {
    throw new Error('Invalid public snapshot: items must be an array');
  }

  return {
    schema_version: 1,
    generated_at: requiredString(snapshot.generated_at, 'generated_at'),
    content_hash: requiredString(snapshot.content_hash, 'content_hash'),
    items: snapshot.items.map(parseItem).sort((left, right) => {
      const byDate = Date.parse(right.published_at) - Date.parse(left.published_at);
      return byDate || left.slug.localeCompare(right.slug);
    }),
  };
}

export function formatDate(value: string) {
  return new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai',
    year: 'numeric',
    month: 'long',
    day: 'numeric',
  }).format(new Date(value));
}

export function formatMonth(value: string) {
  return new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai',
    year: 'numeric',
    month: 'long',
  }).format(new Date(value));
}

export function groupByMonth(items: KnowledgeItem[]) {
  const groups: { label: string; items: KnowledgeItem[] }[] = [];
  for (const item of items) {
    const label = formatMonth(item.published_at);
    const last = groups.at(-1);
    if (last?.label === label) {
      last.items.push(item);
    } else {
      groups.push({ label, items: [item] });
    }
  }
  return groups;
}

export function pageItems(items: KnowledgeItem[], pageNumber: number) {
  const start = (pageNumber - 1) * ITEMS_PER_PAGE;
  return items.slice(start, start + ITEMS_PER_PAGE);
}

export function pageCount(items: KnowledgeItem[]) {
  return Math.max(1, Math.ceil(items.length / ITEMS_PER_PAGE));
}
