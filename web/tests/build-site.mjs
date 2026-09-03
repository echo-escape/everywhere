import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { cpSync, existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';

const webRoot = resolve(import.meta.dirname, '..');
const fixture = join(webRoot, 'tests', 'fixtures', 'snapshot.json');
const dist = join(webRoot, 'dist');
const privateSentinel = 'PRIVATE_BASE_RECORD_ID_SHOULD_NOT_BE_PUBLIC';
const buildEnv = {
  ...process.env,
  KNOWLEDGE_SITE_DATA_FILE: fixture,
  SITE_PUBLIC_URL: 'https://everywhere.example',
};

rmSync(dist, { recursive: true, force: true });
execFileSync(join(webRoot, 'node_modules', '.bin', 'astro'), ['build'], {
  cwd: webRoot,
  env: buildEnv,
  stdio: 'inherit',
});

const read = (path) => readFileSync(join(dist, path), 'utf8');
const homepage = read('index.html');
const fullTextDetail = read('notes/k-alpha/index.html');
const summaryOnlyDetail = read('notes/k-beta/index.html');
const julyDetail = read('notes/k-gamma/index.html');
const fileDetail = julyDetail;

assert(existsSync(join(dist, 'index.html')));
assert(existsSync(join(dist, 'notes/k-alpha/index.html')));
assert(existsSync(join(dist, 'notes/k-gamma/index.html')));
assert(existsSync(join(dist, '404.html')));
assert.match(homepage, /八月的第一条摘要/);
assert.match(homepage, /八月的第二条文件摘要/);
assert.match(homepage, /2026年8月/);
assert.match(homepage, /2026年7月/);
assert.match(homepage, /rel="canonical" href="https:\/\/everywhere\.example\/"/);
assert.match(homepage, /class="content-kind"[^>]*>文件<\/span>/);
assert.doesNotMatch(homepage, /box_fixture/);
assert.match(fullTextDetail, /完整短正文/);
assert.match(fullTextDetail, /第二段/);
assert.match(fullTextDetail, /class="detail-section article-body"/);
assert.match(summaryOnlyDetail, /八月的第二条文件摘要/);
assert.match(summaryOnlyDetail, /文件正文只在处理期间供 AI 使用/);
assert.match(summaryOnlyDetail, /按需回到 Base 查看原附件/);
assert.doesNotMatch(summaryOnlyDetail, /class="article-body"/);
assert.doesNotMatch(summaryOnlyDetail, /在飞书云盘打开文件/);
assert.match(fileDetail, /在飞书云盘打开文件/);
assert.match(fileDetail, /rel="noopener noreferrer"/);
assert.match(fileDetail, /target="_blank"/);
assert.doesNotMatch(fileDetail, /box_fixture[^"<]*正文/);
assert.match(julyDetail, /七月的记录/);
assert.doesNotMatch(julyDetail, /关键观点/);
assert.doesNotMatch(julyDetail, /后续研究/);
assert.doesNotMatch(julyDetail, /局限性说明/);
assert.match(julyDetail, /rel="noopener noreferrer"/);
assert.doesNotMatch(read('index.html'), new RegExp(privateSentinel));
assert.doesNotMatch(read('404.html'), /KNOWLEDGE_SITE_DATA_FILE/);
assert.equal(existsSync(join(dist, 'tests', 'fixtures', 'snapshot.json')), false);

const emojiSnapshot = JSON.parse(readFileSync(fixture, 'utf8'));
emojiSnapshot.items[1].body_text = '😀'.repeat(1500);
emojiSnapshot.items[1].content_mode = 'full_text';
const emojiFixtureRoot = mkdtempSync(join(tmpdir(), 'everywhere-emoji-limit-'));
const emojiFixture = join(emojiFixtureRoot, 'snapshot.json');
writeFileSync(emojiFixture, JSON.stringify(emojiSnapshot));
execFileSync(join(webRoot, 'node_modules', '.bin', 'astro'), ['build'], {
  cwd: webRoot,
  env: { ...buildEnv, KNOWLEDGE_SITE_DATA_FILE: emojiFixture },
  stdio: 'ignore',
});

const overLimitEmojiSnapshot = JSON.parse(readFileSync(fixture, 'utf8'));
overLimitEmojiSnapshot.items[1].body_text = `${'😀'.repeat(1500)}🧨`;
overLimitEmojiSnapshot.items[1].content_mode = 'full_text';
const overLimitEmojiFixtureRoot = mkdtempSync(join(tmpdir(), 'everywhere-emoji-over-limit-'));
const overLimitEmojiFixture = join(overLimitEmojiFixtureRoot, 'snapshot.json');
writeFileSync(overLimitEmojiFixture, JSON.stringify(overLimitEmojiSnapshot));
assert.throws(
  () => execFileSync(join(webRoot, 'node_modules', '.bin', 'astro'), ['build'], {
    cwd: webRoot,
    env: { ...buildEnv, KNOWLEDGE_SITE_DATA_FILE: overLimitEmojiFixture },
    encoding: 'utf8',
    stdio: ['ignore', 'pipe', 'pipe'],
  }),
  (error) => {
    assert.notEqual(error.status, 0);
    const output = `${error.stdout ?? ''}${error.stderr ?? ''}`;
    assert.doesNotMatch(output, /🧨/);
    return true;
  },
);
rmSync(emojiFixtureRoot, { recursive: true, force: true });
rmSync(overLimitEmojiFixtureRoot, { recursive: true, force: true });

const invalidSnapshot = JSON.parse(readFileSync(fixture, 'utf8'));
invalidSnapshot.items[1].body_text = 'INVALID_BODY_SENTINEL';
const invalidFixtureRoot = mkdtempSync(join(tmpdir(), 'everywhere-invalid-snapshot-'));
const invalidFixture = join(invalidFixtureRoot, 'snapshot.json');
writeFileSync(invalidFixture, JSON.stringify(invalidSnapshot));
const invalidBuildEnv = { ...buildEnv, KNOWLEDGE_SITE_DATA_FILE: invalidFixture };
assert.throws(
  () => execFileSync(join(webRoot, 'node_modules', '.bin', 'astro'), ['build'], {
    cwd: webRoot,
    env: invalidBuildEnv,
    encoding: 'utf8',
    stdio: ['ignore', 'pipe', 'pipe'],
  }),
  (error) => {
    assert.notEqual(error.status, 0);
    const output = `${error.stdout ?? ''}${error.stderr ?? ''}`;
    assert.doesNotMatch(output, /INVALID_BODY_SENTINEL/);
    return true;
  },
);
rmSync(invalidFixtureRoot, { recursive: true, force: true });

const unsafeUrlSnapshot = JSON.parse(readFileSync(fixture, 'utf8'));
unsafeUrlSnapshot.items[1].body_text = null;
unsafeUrlSnapshot.items[1].content_mode = 'file_link_only';
unsafeUrlSnapshot.items[1].file_drive_url = 'https://example.feishu.cn:443/file/unsafe-port';
const unsafeUrlFixtureRoot = mkdtempSync(join(tmpdir(), 'everywhere-unsafe-url-'));
const unsafeUrlFixture = join(unsafeUrlFixtureRoot, 'snapshot.json');
writeFileSync(unsafeUrlFixture, JSON.stringify(unsafeUrlSnapshot));
assert.throws(
  () => execFileSync(join(webRoot, 'node_modules', '.bin', 'astro'), ['build'], {
    cwd: webRoot,
    env: { ...buildEnv, KNOWLEDGE_SITE_DATA_FILE: unsafeUrlFixture },
    encoding: 'utf8',
    stdio: ['ignore', 'pipe', 'pipe'],
  }),
  (error) => error.status !== 0,
);
rmSync(unsafeUrlFixtureRoot, { recursive: true, force: true });

const emptyUserinfoUrl = 'https://@example.feishu.cn/file/empty-userinfo';
const emptyUserinfoSnapshot = JSON.parse(readFileSync(fixture, 'utf8'));
emptyUserinfoSnapshot.items[1].body_text = null;
emptyUserinfoSnapshot.items[1].content_mode = 'file_link_only';
emptyUserinfoSnapshot.items[1].file_drive_url = emptyUserinfoUrl;
const emptyUserinfoFixtureRoot = mkdtempSync(join(tmpdir(), 'everywhere-empty-userinfo-'));
const emptyUserinfoFixture = join(emptyUserinfoFixtureRoot, 'snapshot.json');
writeFileSync(emptyUserinfoFixture, JSON.stringify(emptyUserinfoSnapshot));
assert.throws(
  () => execFileSync(join(webRoot, 'node_modules', '.bin', 'astro'), ['build'], {
    cwd: webRoot,
    env: { ...buildEnv, KNOWLEDGE_SITE_DATA_FILE: emptyUserinfoFixture },
    encoding: 'utf8',
    stdio: ['ignore', 'pipe', 'pipe'],
  }),
  (error) => {
    assert.notEqual(error.status, 0);
    const output = `${error.stdout ?? ''}${error.stderr ?? ''}`;
    assert.doesNotMatch(output, new RegExp(emptyUserinfoUrl.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')));
    return true;
  },
);
rmSync(emptyUserinfoFixtureRoot, { recursive: true, force: true });

const temporaryRoot = mkdtempSync(join(tmpdir(), 'everywhere-site-test-'));
cpSync(dist, join(temporaryRoot, 'dist'), { recursive: true });
rmSync(temporaryRoot, { recursive: true, force: true });

const defaultBuildEnv = { ...process.env, SITE_PUBLIC_URL: 'https://everywhere.example' };
delete defaultBuildEnv.KNOWLEDGE_SITE_DATA_FILE;
rmSync(dist, { recursive: true, force: true });
execFileSync(join(webRoot, 'node_modules', '.bin', 'astro'), ['build'], {
  cwd: webRoot,
  env: defaultBuildEnv,
  stdio: 'inherit',
});

const pageFiles = [join(dist, 'index.html')];
if (existsSync(join(dist, 'page', '2', 'index.html'))) {
  pageFiles.push(join(dist, 'page', '2', 'index.html'));
}
const defaultPages = pageFiles.map((file) => readFileSync(file, 'utf8')).join('\n');
assert.match(defaultPages, /Example Domain/);
assert.match(defaultPages, /Knowledge Worker/);
assert.match(defaultPages, /canonical/);

console.log('static site build checks passed');
