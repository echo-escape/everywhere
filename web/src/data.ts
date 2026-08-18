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
  body_text: string | null;
  file_drive_url: string | null;
  content_mode: 'full_text' | 'summary_only' | 'file_link_only';
};

export type KnowledgeSnapshot = {
  schema_version: 2;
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
  'body_text',
  'file_drive_url',
  'content_mode',
];

const CONTENT_MODES = ['full_text', 'summary_only', 'file_link_only'] as const;
const FULL_TEXT_LIMIT = 1500;
const ALLOWED_DRIVE_DOMAINS = ['feishu.cn', 'larksuite.com', 'doubao.com'];
type ContentMode = (typeof CONTENT_MODES)[number];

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

function validDriveUrl(value: unknown, name: string) {
  if (typeof value !== 'string' || value.trim() === '' || value !== value.trim()) {
    throw new Error(`Invalid public snapshot: ${name} must be a safe file URL`);
  }
  try {
    const authority = value.match(/^[a-z][a-z\d+.-]*:\/\/([^/?#]*)/i)?.[1] ?? '';
    if (authority.includes('@')) {
      throw new Error('userinfo');
    }
    if (authority.includes(':')) {
      throw new Error('explicit port');
    }
    const url = new URL(value);
    const hostname = url.hostname.toLowerCase();
    const allowedDomain = ALLOWED_DRIVE_DOMAINS.some(
      (domain) => hostname === domain || hostname.endsWith(`.${domain}`),
    );
    if (
      url.protocol !== 'https:' ||
      url.username !== '' ||
      url.password !== '' ||
      url.port !== '' ||
      !url.pathname.startsWith('/file/') ||
      !allowedDomain
    ) {
      throw new Error('unsafe URL');
    }
  } catch {
    throw new Error(`Invalid public snapshot: ${name} must be a safe file URL`);
  }
  return value;
}

function validContent(
  mode: unknown,
  body: unknown,
  fileUrl: unknown,
  index: number,
): { content_mode: ContentMode; body_text: string | null; file_drive_url: string | null } {
  if (typeof mode !== 'string' || !CONTENT_MODES.includes(mode as ContentMode)) {
    throw new Error(`Invalid public snapshot: items[${index}].content_mode is invalid`);
  }

  if (mode === 'full_text') {
    if (
      typeof body !== 'string' ||
      body.trim() === '' ||
      Array.from(body).length > FULL_TEXT_LIMIT ||
      fileUrl !== null
    ) {
      throw new Error(`Invalid public snapshot: items[${index}] has invalid full_text fields`);
    }
    return { content_mode: mode, body_text: body, file_drive_url: null };
  }

  if (mode === 'summary_only') {
    if (body !== null || fileUrl !== null) {
      throw new Error(`Invalid public snapshot: items[${index}] has invalid summary_only fields`);
    }
    return { content_mode: mode, body_text: null, file_drive_url: null };
  }

  if (body !== null) {
    throw new Error(`Invalid public snapshot: items[${index}] has invalid file_link_only fields`);
  }
  return {
    content_mode: mode,
    body_text: null,
    file_drive_url: validDriveUrl(fileUrl, `items[${index}].file_drive_url`),
  };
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
    ...validContent(item.content_mode, item.body_text, item.file_drive_url, index),
  };
}

export function loadSnapshot(): KnowledgeSnapshot {
  const dataFile = process.env.KNOWLEDGE_SITE_DATA_FILE ?? resolve(process.cwd(), 'data/public-snapshot.json');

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
  if (snapshot.schema_version !== 2) {
    throw new Error('Invalid public snapshot: unsupported schema_version');
  }
  if (!Array.isArray(snapshot.items)) {
    throw new Error('Invalid public snapshot: items must be an array');
  }

  return {
    schema_version: 2,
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
