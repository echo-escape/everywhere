import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { cpSync, existsSync, mkdtempSync, readFileSync, rmSync } from 'node:fs';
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
const julyDetail = read('notes/k-gamma/index.html');

assert(existsSync(join(dist, 'index.html')));
assert(existsSync(join(dist, 'notes/k-alpha/index.html')));
assert(existsSync(join(dist, 'notes/k-gamma/index.html')));
assert(existsSync(join(dist, '404.html')));
assert.match(homepage, /八月的第一条摘要/);
assert.match(homepage, /八月的第二条摘要/);
assert.match(homepage, /2026年8月/);
assert.match(homepage, /2026年7月/);
assert.match(homepage, /rel="canonical" href="https:\/\/everywhere\.example\/"/);
assert.match(julyDetail, /七月的记录/);
assert.doesNotMatch(julyDetail, /关键观点/);
assert.doesNotMatch(julyDetail, /后续研究/);
assert.doesNotMatch(julyDetail, /局限性说明/);
assert.match(julyDetail, /rel="noopener noreferrer"/);
assert.doesNotMatch(read('index.html'), new RegExp(privateSentinel));
assert.doesNotMatch(read('404.html'), /KNOWLEDGE_SITE_DATA_FILE/);
assert.equal(existsSync(join(dist, 'tests', 'fixtures', 'snapshot.json')), false);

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

const defaultHomepage = readFileSync(join(dist, 'index.html'), 'utf8');
assert.match(defaultHomepage, /Example Domain/);
assert.match(defaultHomepage, /Knowledge Worker/);
assert.match(defaultHomepage, /canonical/);

console.log('static site build checks passed');
