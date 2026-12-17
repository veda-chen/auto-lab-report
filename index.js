/**
 * DSH bundle entry for auto-lab-report.
 *
 * v0.1: register the bundled skill (SKILL.md + templates/references/scripts/examples).
 * v0.2: expose one `auto_lab_report` tool that runs the bundled deterministic scripts.
 *
 * The module imports only Node built-ins, so the bundle needs no dependencies or build step.
 */

import { spawn } from 'node:child_process';
import { existsSync, readFileSync, realpathSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import process from 'node:process';
import { fileURLToPath } from 'node:url';

export const name = 'auto-lab-report';
export const inject = ['tools', 'skills', 'workingDirectory', 'sandboxPolicy', 'sandbox'];

const ROOT = path.dirname(fileURLToPath(import.meta.url));
const SCRIPTS = path.join(ROOT, 'scripts');
const TOOL_NAME = 'auto_lab_report';
const SKILL_NAME = 'auto-lab-report';

const ACTIONS = [
  'environment',
  'probe_template',
  'validate',
  'render_docx',
  'extract_metrics',
  'extract_sysid',
  'extract_media',
  'compare_similarity',
  'read_bar_chart',
];

const SCRIPTS_BY_ACTION = {
  probe_template: 'probe_template.py',
  validate: 'validate.py',
  render_docx: 'render_docx.py',
  extract_metrics: 'extract_metrics.py',
  extract_sysid: 'extract_sysid.py',
  extract_media: 'extract_media.py',
  compare_similarity: 'compare_similarity.py',
  read_bar_chart: 'read_bar_chart.py',
};

/** Actions whose scripts accept `--json` and print a machine-readable result on stdout. */
const JSON_ACTIONS = new Set(['validate', 'extract_metrics', 'extract_sysid', 'compare_similarity']);

/** Session projection key: the client reads this through `useProjection('autoLabReport')`. */
const PROJECTION_KEY = 'autoLabReport';

/** Tool actions that count as evidence for one of the five tool-backed checkpoints. */
const STAGE_FOR_ACTION = {
  environment: 'environment',
  probe_template: 'template',
  extract_metrics: 'data',
  extract_sysid: 'data',
  extract_media: 'data',
  read_bar_chart: 'data',
  validate: 'gate',
  render_docx: 'render',
};

let cachedPython;

const DEFAULT_TIMEOUT_MS = 120_000;
const DEFAULT_MAX_OUTPUT_BYTES = 8 * 1024 * 1024;
let runtimeSettings = { timeoutMs: DEFAULT_TIMEOUT_MS, maxOutputBytes: DEFAULT_MAX_OUTPUT_BYTES };
let configuredPython;

/** Child processes get a small allow-listed environment, never the Host's credentials or tokens. */
const CHILD_ENV_KEYS = [
  'PATH', 'PATHEXT', 'SYSTEMROOT', 'WINDIR', 'COMSPEC',
  'TEMP', 'TMP', 'TMPDIR', 'USERPROFILE', 'HOME', 'HOMEDRIVE', 'HOMEPATH',
  'APPDATA', 'LOCALAPPDATA', 'ProgramData', 'ProgramFiles', 'ProgramFiles(x86)',
  'OS', 'PROCESSOR_ARCHITECTURE', 'NUMBER_OF_PROCESSORS', 'LANG', 'LC_ALL', 'LC_CTYPE',
];

function buildChildEnv() {
  const env = {};
  const allowed = new Set(CHILD_ENV_KEYS.map((key) => key.toLowerCase()));
  for (const [key, value] of Object.entries(process.env)) {
    if (value !== undefined && allowed.has(key.toLowerCase())) env[key] = value;
  }
  env.PYTHONUTF8 = '1';
  env.PYTHONIOENCODING = 'utf-8';
  return env;
}

// ---------------------------------------------------------------------------
// Skill registration
// ---------------------------------------------------------------------------

function loadSkill() {
  const file = path.join(ROOT, 'SKILL.md');
  const raw = readFileSync(file, 'utf8');
  let content = raw;
  let description = '';
  if (raw.startsWith('---')) {
    const match = raw.match(/^---\r?\n([\s\S]*?)\r?\n---\r?\n?/);
    if (match) {
      content = raw.slice(match[0].length);
      const descLine = match[1].split(/\r?\n/).find((line) => line.startsWith('description:'));
      if (descLine) description = descLine.slice('description:'.length).trim().replace(/^["']|["']$/g, '');
    }
  }
  if (!description) throw new Error('auto-lab-report: SKILL.md 缺少 frontmatter description');
  return { content, description };
}

// ---------------------------------------------------------------------------
// Child process + Python resolution
// ---------------------------------------------------------------------------

function runProcess(command, argv, { cwd, signal } = {}) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(signal.reason ?? Object.assign(new Error('auto_lab_report aborted'), { name: 'AbortError' }));
      return;
    }
    const timeoutMs = runtimeSettings.timeoutMs;
    const maxOutputBytes = runtimeSettings.maxOutputBytes;
    let child;
    try {
      child = spawn(command, argv, {
        cwd,
        env: buildChildEnv(),
        windowsHide: true,
        signal,
        stdio: ['ignore', 'pipe', 'pipe'],
      });
    } catch (error) {
      reject(error);
      return;
    }
    let stdout = '';
    let stderr = '';
    let outputBytes = 0;
    let failure = null;
    let settled = false;
    let timer;
    const fail = (error) => {
      if (settled || failure) return;
      failure = error;
      try { child.kill(); } catch { /* already gone */ }
    };
    const finishReject = (error) => {
      if (settled) return;
      settled = true;
      if (timer) clearTimeout(timer);
      signal?.removeEventListener('abort', onAbort);
      reject(error);
    };
    const finishResolve = (value) => {
      if (settled) return;
      settled = true;
      if (timer) clearTimeout(timer);
      signal?.removeEventListener('abort', onAbort);
      resolve(value);
    };
    function onAbort() {
      const reason = signal?.reason;
      fail(reason instanceof Error ? reason : Object.assign(new Error('auto_lab_report aborted'), { name: 'AbortError' }));
    }
    timer = setTimeout(() => {
      fail(Object.assign(new Error(`auto_lab_report: 子进程超过 ${timeoutMs} ms 超时，已终止：${command}`), {
        code: 'AUTO_LAB_REPORT_TIMEOUT',
      }));
    }, timeoutMs);
    signal?.addEventListener('abort', onAbort, { once: true });

    const collect = (chunk, isStdout) => {
      if (settled || failure) return;
      outputBytes += Buffer.byteLength(chunk, 'utf8');
      if (outputBytes > maxOutputBytes) {
        fail(Object.assign(
          new Error(`auto_lab_report: 子进程输出超过 ${maxOutputBytes} 字节上限，已终止：${command}`),
          { code: 'AUTO_LAB_REPORT_OUTPUT_LIMIT' },
        ));
        return;
      }
      if (isStdout) stdout += chunk;
      else stderr += chunk;
    };
    child.stdout.setEncoding('utf8');
    child.stderr.setEncoding('utf8');
    child.stdout.on('data', (chunk) => collect(chunk, true));
    child.stderr.on('data', (chunk) => collect(chunk, false));
    child.on('error', (error) => {
      finishReject(failure ?? error);
    });
    child.on('close', (code, sig) => {
      if (failure) {
        finishReject(failure);
        return;
      }
      finishResolve({ exitCode: typeof code === 'number' ? code : -1, stdout, stderr, signal: sig });
    });
  });
}

function pythonCandidates() {
  const out = [];
  const add = (value) => {
    if (typeof value === 'string' && value.trim() && !out.includes(value)) out.push(value);
  };
  add(configuredPython);
  add(process.env.ALR_PYTHON);
  const exe = process.platform === 'win32' ? 'python.exe' : 'python3';
  const rels = process.platform === 'win32' ? [exe] : [path.join('bin', exe), exe];
  if (process.env.DSH_HOME) {
    for (const rel of rels) add(path.join(process.env.DSH_HOME, 'dsh-runtimes', 'dsh-primary-runtime', 'dependencies', 'python', rel));
  }
  for (const rel of rels) add(path.join(os.homedir(), '.dsh', 'dsh-runtimes', 'dsh-primary-runtime', 'dependencies', 'python', rel));
  if (process.resourcesPath) {
    for (const rel of rels) add(path.join(process.resourcesPath, 'runtime', 'primary-runtime', 'dependencies', 'python', rel));
  }
  for (const rel of rels) add(path.join(path.dirname(process.execPath), 'resources', 'runtime', 'primary-runtime', 'dependencies', 'python', rel));
  add('python3');
  add('python');
  return out;
}

const PY_PROBE = [
  'import json, sys',
  'mods = {}',
  'for m in ("docx", "PIL", "pandas", "numpy", "openpyxl", "matplotlib"):',
  '    try:',
  '        mod = __import__(m)',
  '        mods[m] = getattr(mod, "__version__", "") or "present"',
  '    except Exception:',
  '        mods[m] = None',
  'print(json.dumps({"executable": sys.executable, "version": sys.version.split()[0], "modules": mods}, ensure_ascii=True))',
].join('\n');

async function probePython(command, signal) {
  try {
    const r = await runProcess(command, ['-X', 'utf8', '-c', PY_PROBE], { signal });
    if (r.exitCode !== 0) return null;
    const lines = r.stdout.trim().split(/\r?\n/).filter(Boolean);
    const info = JSON.parse(lines[lines.length - 1]);
    return info && typeof info === 'object' ? info : null;
  } catch (error) {
    if (error && error.name === 'AbortError') throw error;
    return null;
  }
}

async function resolvePython(signal) {
  if (cachedPython) return cachedPython;
  const attempts = [];
  let partial = null;
  const preferred = ['docx', 'PIL', 'pandas', 'numpy', 'openpyxl'];
  for (const candidate of pythonCandidates()) {
    if ((path.isAbsolute(candidate) || candidate.includes(path.sep)) && !existsSync(candidate)) {
      attempts.push(`${candidate}: 不存在`);
      continue;
    }
    let info;
    try {
      info = await probePython(candidate, signal);
    } catch (error) {
      if (error && error.name === 'AbortError') throw error;
      attempts.push(`${candidate}: ${error.message}`);
      continue;
    }
    if (info && info.modules && info.modules.docx) {
      const missing = preferred.filter((name) => !info.modules[name]);
      if (missing.length === 0) {
        cachedPython = { command: candidate, info };
        return cachedPython;
      }
      if (!partial) partial = { command: candidate, info };
      attempts.push(`${candidate}: 可运行但缺 ${missing.join('/')}`);
      continue;
    }
    attempts.push(`${candidate}: ${info ? '可运行但缺 python-docx' : '不可用'}`);
  }
  if (partial) {
    cachedPython = partial;
    return cachedPython;
  }
  const error = new Error(
    'auto_lab_report: 找不到带 python-docx 的 Python 解释器。可以用 Config.python 或环境变量 ALR_PYTHON 指向它。已尝试：'
      + attempts.join('；'),
  );
  error.attempts = attempts;
  throw error;
}

// ---------------------------------------------------------------------------
// Small utilities
// ---------------------------------------------------------------------------

function parseJsonText(text) {
  const raw = String(text || '').trim();
  if (!raw) return undefined;
  try {
    return JSON.parse(raw);
  } catch {
    // Python's json.dumps emits NaN / Infinity when a metric is undefined; make it valid JSON.
    try {
      return JSON.parse(raw.replace(/\bNaN\b/g, 'null').replace(/\b-?Infinity\b/g, 'null'));
    } catch {
      return undefined;
    }
  }
}

/** Keep model-visible data bounded: long numeric arrays become a short preview. */
function compactValue(value, depth = 0) {
  if (depth > 12) return value;
  if (Array.isArray(value)) {
    if (value.length > 24) {
      return {
        __omitted_array_length__: value.length,
        first: value.slice(0, 3).map((v) => compactValue(v, depth + 1)),
        last: value.slice(-2).map((v) => compactValue(v, depth + 1)),
      };
    }
    return value.map((v) => compactValue(v, depth + 1));
  }
  if (value && typeof value === 'object') {
    const out = {};
    for (const [key, child] of Object.entries(value)) out[key] = compactValue(child, depth + 1);
    return out;
  }
  return value;
}

function argError(message) {
  throw new Error(`auto_lab_report 参数错误：${message}`);
}

function stringArg(args, key, fallback) {
  const value = args[key];
  if (value === undefined || value === null) return fallback;
  if (typeof value !== 'string') argError(`${key} 必须是字符串`);
  return value;
}

function requireString(args, key) {
  const value = stringArg(args, key);
  if (!value || !value.trim()) argError(`缺少必填参数 ${key}`);
  return value;
}

function numberArg(args, key) {
  const value = args[key];
  if (value === undefined || value === null) return undefined;
  const number = typeof value === 'number' ? value : Number(value);
  if (!Number.isFinite(number)) argError(`${key} 必须是数字`);
  return number;
}

function stringListArg(args, key) {
  const value = args[key];
  if (value === undefined || value === null) return [];
  if (typeof value === 'string') return value.trim() ? [value] : [];
  if (!Array.isArray(value) || value.some((v) => typeof v !== 'string')) argError(`${key} 必须是字符串数组`);
  return value.filter((v) => v.trim());
}

function numberListArg(args, key) {
  const value = args[key];
  if (value === undefined || value === null) return [];
  const list = Array.isArray(value) ? value : [value];
  return list.map((v) => {
    const n = typeof v === 'number' ? v : Number(v);
    if (!Number.isFinite(n)) argError(`${key} 必须是数字数组`);
    return n;
  });
}

function pushOpt(argv, flag, value) {
  if (value !== undefined && value !== null) argv.push(flag, String(value));
}

function pushList(argv, flag, values) {
  for (const value of values) argv.push(flag, value);
}

function frontArgs(front) {
  if (front === undefined || front === null) return [];
  if (Array.isArray(front)) return front.map((v) => String(v));
  if (typeof front === 'object') {
    return Object.entries(front).map(([key, value]) => `${key}=${value}`);
  }
  argError('front 必须是对象（如 {"实验名称":"系统辨识与模型验证"}）');
  return [];
}

function joinOutput(value) {
  return String(value || '').trimEnd();
}

// ---------------------------------------------------------------------------
// Tool definition
// ---------------------------------------------------------------------------

const TOOL_DESCRIPTION = [
  '运行 auto-lab-report 技能自带的确定性脚本（不自己拼 python 命令）。先按 SKILL.md 的阶段流程决定下一步。',
  'action 选择动作；dir 是所有相对路径的基准，默认是 Session 工作目录。',
  '返回结构化结果：ok/exit_code/summary/data。脚本退出码 1（NEEDS_FIXES）或 2（UNVERIFIED）是有效结论，不是工具调用失败。',
  '遵循当前会话沙箱：read-only 拒绝写盘动作；受限模式的所有路径必须在工作区或额外可写根内，子进程默认 120 秒超时、输出上限 8 MiB。',
  '常用：environment；probe_template（template）；validate（dir，默认文件名见字段）；render_docx（template）；extract_metrics；extract_sysid（mode）；extract_media；compare_similarity；read_bar_chart。',
].join(' ');

const PARAMETERS = {
  type: 'object',
  properties: {
    action: {
      type: 'string',
      enum: ACTIONS,
      description: 'environment=检查 Python 环境；probe_template=探测课程模板并写格式基线；validate=三态门禁；render_docx=渲染 docx；extract_metrics=阶跃指标；extract_sysid=辨识指标；extract_media=抽 docx 截图；compare_similarity=雷同检查；read_bar_chart=量柱状图。',
    },
    dir: {
      type: 'string',
      description: '动作的工作目录（相对 Session 当前工作目录或绝对路径）；省略 = Session 当前工作目录。其余相对路径都相对它解析。',
    },
    args: {
      type: 'array',
      items: { type: 'string' },
      description: '高级：直接传给目标脚本的原始 argv（不含 python 与脚本名），提供后忽略该 action 的专用字段；工具按动作自动补 --json。',
    },

    template: { type: 'string', description: '课程模板 .docx 路径（probe_template、render_docx 必填）。' },
    out: { type: 'string', description: '输出路径：probe_template 默认 格式基线.md；render_docx 默认 实验报告.docx；extract_media 默认 贴图。' },
    draft: { type: 'string', description: '报告草稿路径；validate/render_docx/compare_similarity 默认 报告草稿.md。' },
    card: { type: 'string', description: '指标卡片路径，validate 默认 指标卡片.md。' },
    rubric: { type: 'string', description: '评分点清单路径，validate 默认 评分点清单.md。' },
    selfcheck: { type: 'string', description: '自查说明路径，validate 默认 自查说明.md。' },
    review: { type: 'string', description: '审查记录路径，validate 默认 审查记录.md。' },
    docx: { type: 'string', description: '已渲染 docx 路径。validate 会先看它，没给则自动试 实验报告.docx；extract_media 必填。' },
    format_baseline: { type: 'string', description: '格式基线路径，validate 默认 格式基线.md。' },
    baseline: { type: 'array', items: { type: 'string' }, description: '往年他人报告或目录（可多个）；validate、compare_similarity 用。' },
    reuse_source: { type: 'array', items: { type: 'string' }, description: '可复用素材（预习报告等）路径，可多个；validate 用。' },
    reuse_forbid: { type: 'array', items: { type: 'string' }, description: '不得照搬的章节关键词，validate 用（默认：结果/分析/总结/结论）。' },
    mode: { type: 'string', description: 'render_docx: sections（默认）|anchor；extract_sysid: mseq|bode|dc|sine。' },
    front: { type: 'object', description: '模板前置信息键值对象，如 {"实验名称":"系统辨识与模型验证"}；render_docx 用。' },
    image_width_cm: { type: 'number', description: 'render_docx 图片宽度（cm），默认 11。' },
    no_table_borders: { type: 'boolean', description: 'render_docx：不加直接表格边框。' },
    no_page_restart: { type: 'boolean', description: 'render_docx anchor 模式：不做分节与页码重编。' },
    keep_anchor: { type: 'boolean', description: 'render_docx anchor 模式：保留正文锚点段落。' },
    toc_anchor: { type: 'string', description: 'render_docx anchor 模式的目录锚点，默认 目录。' },
    body_anchor: { type: 'string', description: 'render_docx anchor 模式的正文锚点，默认 {{正文}}。' },

    input: { type: 'string', description: 'extract_metrics 的 CSV/Excel；extract_sysid mseq 的输入输出 txt。' },
    value_col: { type: 'array', items: { type: 'string' }, description: 'extract_metrics 响应列名（必填，可多个）。' },
    time_col: { type: 'string', description: 'extract_metrics 时间列名。' },
    sheet: { type: 'string', description: 'extract_metrics Excel 工作表名。' },
    step: { type: 'number', description: 'extract_metrics 阶跃幅值。' },
    setpoint: { type: 'number', description: 'extract_metrics 设定值。' },
    band: { type: 'number', description: 'extract_metrics 调节时间带宽，默认 0.02。' },
    rise_low: { type: 'number', description: 'extract_metrics 上升时间下阈值，默认 0.1。' },
    rise_high: { type: 'number', description: 'extract_metrics 上升时间上阈值，默认 0.9。' },

    ts: { type: 'number', description: 'extract_sysid 采样周期（秒）。' },
    file: { type: 'string', description: 'extract_sysid bode 的 5 列数据文件。' },
    velpos: { type: 'string', description: 'extract_sysid dc/sine 的速度-位置文件。' },
    cmd: { type: 'string', description: 'extract_sysid sine 的指令/速度文件。' },
    dc_velpos: { type: 'string', description: 'extract_sysid sine 的同补偿状态纯直流速度-位置文件。' },
    probe_freq: { type: 'array', items: { type: 'number' }, description: 'extract_sysid bode 要读数的频点 Hz，可多个。' },
    label_a: { type: 'string', description: 'extract_sysid bode A 列标签。' },
    label_b: { type: 'string', description: 'extract_sysid bode B 列标签。' },
    freq_hz: { type: 'number', description: 'extract_sysid sine 的正弦频率 Hz。' },
    pulse_per_deg: { type: 'number', description: 'extract_sysid dc/sine 脉冲当量（位置单位/度）。' },
    bin_deg: { type: 'number', description: 'extract_sysid dc/sine 位置分箱宽度（度），默认 5。' },
    bode: { type: 'string', description: 'extract_sysid sine 的 Bode 对照文件。' },
    label: { type: 'string', description: 'extract_sysid sine 指标名后缀。' },

    manifest: { type: 'string', description: 'extract_media 清单输出路径，默认 <out>/贴图清单.md。' },
    image: { type: 'string', description: 'read_bar_chart 的柱状图截图路径（必填）。' },
    ticks: { type: 'string', description: 'read_bar_chart 的 y 轴刻度，自上而下、逗号分隔、含 0 基线（必填）。' },
    region: { type: 'string', description: 'read_bar_chart 绘图区像素范围 x0,y0,x1,y1。' },
    bar_rgb: { type: 'string', description: 'read_bar_chart 柱子颜色，如 31,56,120。' },
    sig: { type: 'number', description: 'read_bar_chart 有效数字位数，默认 2。' },
    no_subpixel: { type: 'boolean', description: 'read_bar_chart：只用整数像素（旧行为）。' },
    no_calibrate: { type: 'boolean', description: 'read_bar_chart：不做首柱自校准。' },
  },
  required: ['action'],
  additionalProperties: false,
};

// ---------------------------------------------------------------------------
// Actions
// ---------------------------------------------------------------------------

const WRITE_ACTIONS = new Set(['probe_template', 'render_docx', 'extract_media']);

/** Declared path-bearing tool fields, checked against the session's sandbox policy. */
const PATH_FIELDS_BY_ACTION = {
  probe_template: ['template', 'out'],
  validate: ['draft', 'card', 'rubric', 'selfcheck', 'review', 'docx', 'format_baseline', 'baseline', 'reuse_source'],
  render_docx: ['template', 'draft', 'out'],
  extract_metrics: ['input'],
  extract_sysid: ['input', 'file', 'velpos', 'cmd', 'dc_velpos', 'bode'],
  extract_media: ['docx', 'out', 'manifest'],
  compare_similarity: ['draft', 'baseline'],
  read_bar_chart: ['image'],
};

function allowedRoots(policy) {
  if (policy.mode === 'danger-full-access') return null;
  const roots = [path.resolve(policy.workspaceRoot)];
  for (const root of policy.additionalWritableRoots ?? []) roots.push(path.resolve(root));
  return roots;
}

function realishPath(target) {
  let current = path.resolve(target);
  const tail = [];
  while (!existsSync(current)) {
    const parent = path.dirname(current);
    if (parent === current) break;
    tail.unshift(path.basename(current));
    current = parent;
  }
  try {
    current = realpathSync.native(current);
  } catch {
    try { current = realpathSync(current); } catch { /* keep the lexical path */ }
  }
  return tail.length ? path.join(current, ...tail) : current;
}

function isInsideRoot(root, candidate) {
  const normalize = (value) => (process.platform === 'win32' ? value.toLowerCase() : value);
  const relative = path.relative(normalize(root), normalize(candidate));
  return relative === '' || (relative !== '..' && !relative.startsWith(`..${path.sep}`) && !path.isAbsolute(relative));
}

function assertInsideRoots(target, roots, label) {
  if (roots === null) return;
  const resolved = realishPath(target);
  if (!roots.some((root) => isInsideRoot(root, resolved))) {
    throw new Error(`auto_lab_report: ${label} 越出当前会话的可写边界：${target}`);
  }
}

function assertDeclaredPaths(action, args, base, roots) {
  if (roots === null) return;
  for (const field of PATH_FIELDS_BY_ACTION[action] ?? []) {
    const value = args[field];
    if (typeof value === 'string' && value.trim()) {
      assertInsideRoots(path.resolve(base, value), roots, `${field}`);
    } else if (Array.isArray(value)) {
      for (const item of value) {
        if (typeof item === 'string' && item.trim()) {
          assertInsideRoots(path.resolve(base, item), roots, `${field}[]`);
        }
      }
    }
  }
}

function assertRawArgvPaths(rawArgv, base, roots) {
  if (roots === null) return;
  for (const token of rawArgv) {
    let value = null;
    if (token.startsWith('--')) {
      const eq = token.indexOf('=');
      if (eq >= 0) value = token.slice(eq + 1);
    } else if (!token.startsWith('-')) {
      value = token;
    }
    if (value) assertInsideRoots(path.resolve(base, value), roots, 'args');
  }
}

async function resolveBase(ctx, exec, dirArg, roots) {
  if (!exec.agent) throw new Error('auto_lab_report 需要在一个 Agent Session 中调用');
  let sessionDir;
  try {
    sessionDir = await ctx.workingDirectory.ensure(exec.agent, exec.signal);
  } catch (error) {
    throw new Error(`auto_lab_report 无法读取 Session 工作目录：${error.message}`);
  }
  let base = sessionDir;
  if (dirArg !== undefined && dirArg !== null && dirArg !== '') {
    if (typeof dirArg !== 'string') argError('dir 必须是字符串');
    base = path.isAbsolute(dirArg) ? path.normalize(dirArg) : path.resolve(sessionDir, dirArg);
  }
  if (!existsSync(base)) throw new Error(`auto_lab_report: 工作目录不存在：${base}`);
  assertInsideRoots(base, roots, 'dir');
  return base;
}

async function runScriptArgv(rt, argv, cwd) {
  let full = [rt.command, ...argv];
  if (rt.policy.mode !== 'danger-full-access') {
    const confined = await rt.ctx.sandbox.confine(full, { ...rt.policy, mode: rt.policy.mode }, rt.exec.signal);
    full = confined.argv;
  }
  return runProcess(full[0], full.slice(1), { cwd, signal: rt.exec.signal });
}

function result(action, exitCode, extra = {}) {
  const out = { ok: exitCode === 0, action, exit_code: exitCode, summary: extra.summary || `${action} 退出码 ${exitCode}` };
  if (extra.ok !== undefined) out.ok = extra.ok;
  if (extra.data !== undefined) out.data = extra.data;
  if (extra.stdout !== undefined && extra.stdout !== '') out.stdout = extra.stdout;
  if (extra.stderr !== undefined && extra.stderr !== '') out.stderr = extra.stderr;
  if (extra.artifacts !== undefined && extra.artifacts.length) out.artifacts = extra.artifacts;
  return out;
}

async function environmentAction(exec) {
  try {
    cachedPython = undefined; // 显式检查环境时重新探测
    const py = await resolvePython(exec.signal);
    const info = py.info;
    const modules = Object.entries(info.modules || {}).map(([k, v]) => `${k}=${v == null ? '缺失' : v}`).join('、');
    return result('environment', 0, {
      summary: `${py.command}（Python ${info.version}）：${modules}`,
      data: { command: py.command, ...info },
    });
  } catch (error) {
    if (error && error.name === 'AbortError') throw error;
    return result('environment', 2, {
      ok: false,
      summary: '未找到带 python-docx 的 Python 解释器。',
      data: { error: error.message, attempts: error.attempts || [] },
      stderr: error.message,
    });
  }
}

async function probeTemplateAction(py, args, base, exec) {
  const template = requireString(args, 'template');
  const out = stringArg(args, 'out', '格式基线.md');
  const script = path.join(SCRIPTS, 'probe_template.py');
  const argv = ['-X', 'utf8', script, '--template', template, '--out', out];
  const r = await runScriptArgv(py, argv, base);
  let data;
  if (r.exitCode !== 2) {
    const j = await runScriptArgv(py, ['-X', 'utf8', script, '--template', template, '--json'], base);
    if (j.exitCode === 0) data = parseJsonText(j.stdout);
  }
  const outAbs = path.resolve(base, out);
  const artifacts = existsSync(outAbs) ? [outAbs] : [];
  let summary;
  if (data && Array.isArray(data.headings)) {
    summary = `标题 ${data.headings.length} 个；toc_required=${Boolean(data.toc_required)}；body_anchor_found=${Boolean(data.body_anchor_found)}；格式基线：${outAbs}`;
  } else {
    summary = r.exitCode === 0 ? `格式基线已写入：${outAbs}` : `模板探测退出码 ${r.exitCode}（详见 stdout/stderr）`;
  }
  return result('probe_template', r.exitCode, {
    summary,
    data,
    stdout: data ? undefined : joinOutput(r.stdout),
    stderr: joinOutput(r.stderr),
    artifacts,
  });
}

async function validateAction(py, args, base, exec) {
  const argv = ['-X', 'utf8', path.join(SCRIPTS, 'validate.py')];
  const draft = stringArg(args, 'draft', '报告草稿.md');
  const card = stringArg(args, 'card', '指标卡片.md');
  const rubric = stringArg(args, 'rubric', '评分点清单.md');
  const selfcheck = stringArg(args, 'selfcheck', '自查说明.md');
  const review = stringArg(args, 'review', '审查记录.md');
  const formatBaseline = stringArg(args, 'format_baseline', '格式基线.md');
  let docx = stringArg(args, 'docx');
  if (docx === undefined && existsSync(path.resolve(base, '实验报告.docx'))) docx = '实验报告.docx';

  argv.push('--draft', draft, '--card', card, '--rubric', rubric, '--selfcheck', selfcheck, '--review', review);
  argv.push('--format-baseline', formatBaseline);
  if (docx) argv.push('--docx', docx);
  pushList(argv, '--baseline', stringListArg(args, 'baseline'));
  pushList(argv, '--reuse-source', stringListArg(args, 'reuse_source'));
  pushList(argv, '--reuse-forbid', stringListArg(args, 'reuse_forbid'));
  argv.push('--json');

  const r = await runScriptArgv(py, argv, base);
  const parsed = parseJsonText(r.stdout);
  let summary;
  let data;
  if (parsed && parsed.verdict) {
    const checks = Array.isArray(parsed.checks) ? parsed.checks : [];
    const counts = { PASS: 0, NEEDS_FIXES: 0, UNVERIFIED: 0 };
    for (const check of checks) if (counts[check.status] !== undefined) counts[check.status] += 1;
    summary = `总体结论：${parsed.verdict}；PASS ${counts.PASS} / UNVERIFIED ${counts.UNVERIFIED} / NEEDS_FIXES ${counts.NEEDS_FIXES}`;
    data = { ...parsed, counts };
  } else {
    summary = `校验脚本未返回可解析 JSON（退出码 ${r.exitCode}）；详见 stdout/stderr。`;
  }
  return result('validate', r.exitCode, {
    summary,
    data,
    stdout: data ? undefined : joinOutput(r.stdout),
    stderr: joinOutput(r.stderr),
  });
}

async function renderDocxAction(py, args, base, exec) {
  const template = requireString(args, 'template');
  const draft = stringArg(args, 'draft', '报告草稿.md');
  const out = stringArg(args, 'out', '实验报告.docx');
  const argv = ['-X', 'utf8', path.join(SCRIPTS, 'render_docx.py'), '--template', template, '--draft', draft, '--out', out];
  const mode = stringArg(args, 'mode');
  if (mode !== undefined) {
    if (!['sections', 'anchor'].includes(mode)) argError('render_docx 的 mode 只能是 sections 或 anchor');
    argv.push('--mode', mode);
  }
  for (const pair of frontArgs(args.front)) argv.push('--front', pair);
  pushOpt(argv, '--image-width-cm', numberArg(args, 'image_width_cm'));
  for (const [field, flag] of [
    ['no_table_borders', '--no-table-borders'],
    ['no_page_restart', '--no-page-restart'],
    ['keep_anchor', '--keep-anchor'],
  ]) {
    if (args[field] === true) argv.push(flag);
  }
  pushOpt(argv, '--toc-anchor', stringArg(args, 'toc_anchor'));
  pushOpt(argv, '--body-anchor', stringArg(args, 'body_anchor'));

  const r = await runScriptArgv(py, argv, base);
  const outAbs = path.resolve(base, out);
  const artifacts = existsSync(outAbs) ? [outAbs] : [];
  return result('render_docx', r.exitCode, {
    summary: r.exitCode === 0 ? `已渲染：${outAbs}` : `渲染失败（退出码 ${r.exitCode}），详见 stdout/stderr。`,
    stdout: joinOutput(r.stdout),
    stderr: joinOutput(r.stderr),
    artifacts,
  });
}

async function extractMetricsAction(py, args, base, exec) {
  const input = requireString(args, 'input');
  const valueCols = stringListArg(args, 'value_col');
  if (valueCols.length === 0) argError('extract_metrics 需要 value_col（数组或单个列名）');
  const argv = ['-X', 'utf8', path.join(SCRIPTS, 'extract_metrics.py'), '--input', input];
  pushList(argv, '--value-col', valueCols);
  pushOpt(argv, '--time-col', stringArg(args, 'time_col'));
  pushOpt(argv, '--sheet', stringArg(args, 'sheet'));
  pushOpt(argv, '--step', numberArg(args, 'step'));
  pushOpt(argv, '--setpoint', numberArg(args, 'setpoint'));
  pushOpt(argv, '--band', numberArg(args, 'band'));
  pushOpt(argv, '--rise-low', numberArg(args, 'rise_low'));
  pushOpt(argv, '--rise-high', numberArg(args, 'rise_high'));
  argv.push('--json');

  const r = await runScriptArgv(py, argv, base);
  const data = parseJsonText(r.stdout);
  let summary;
  if (data && data.results && typeof data.results === 'object') {
    summary = `提取完成：${Object.keys(data.results).join('、') || '无结果列'}；数据 sha256 前 8 位 ${data.sha256_head || '未知'}`;
  } else {
    summary = `指标提取未返回可解析 JSON（退出码 ${r.exitCode}）；详见 stdout/stderr。`;
  }
  return result('extract_metrics', r.exitCode, {
    summary,
    data,
    stdout: data ? undefined : joinOutput(r.stdout),
    stderr: joinOutput(r.stderr),
  });
}

async function extractSysidAction(py, args, base, exec) {
  const mode = stringArg(args, 'mode');
  if (!mode) argError('extract_sysid 需要 mode：mseq|bode|dc|sine');
  if (!['mseq', 'bode', 'dc', 'sine'].includes(mode)) argError('extract_sysid 的 mode 只能是 mseq/bode/dc/sine');
  const argv = ['-X', 'utf8', path.join(SCRIPTS, 'extract_sysid.py'), mode];

  if (mode === 'mseq') {
    argv.push('--input', requireString(args, 'input'));
    pushOpt(argv, '--ts', numberArg(args, 'ts'));
  } else if (mode === 'bode') {
    argv.push('--file', requireString(args, 'file'));
    pushOpt(argv, '--label-a', stringArg(args, 'label_a'));
    pushOpt(argv, '--label-b', stringArg(args, 'label_b'));
    for (const freq of numberListArg(args, 'probe_freq')) argv.push('--probe-freq', String(freq));
  } else if (mode === 'dc') {
    argv.push('--velpos', requireString(args, 'velpos'));
    pushOpt(argv, '--ts', numberArg(args, 'ts'));
    pushOpt(argv, '--pulse-per-deg', numberArg(args, 'pulse_per_deg'));
    pushOpt(argv, '--bin-deg', numberArg(args, 'bin_deg'));
  } else {
    argv.push('--cmd', requireString(args, 'cmd'));
    argv.push('--velpos', requireString(args, 'velpos'));
    argv.push('--dc-velpos', requireString(args, 'dc_velpos'));
    pushOpt(argv, '--ts', numberArg(args, 'ts'));
    pushOpt(argv, '--freq-hz', numberArg(args, 'freq_hz'));
    pushOpt(argv, '--pulse-per-deg', numberArg(args, 'pulse_per_deg'));
    pushOpt(argv, '--bin-deg', numberArg(args, 'bin_deg'));
    pushOpt(argv, '--bode', stringArg(args, 'bode'));
    pushOpt(argv, '--label', stringArg(args, 'label'));
  }
  argv.push('--json');

  const r = await runScriptArgv(py, argv, base);
  const data = parseJsonText(r.stdout);
  let summary;
  if (data && data.result && typeof data.result === 'object') {
    const warnings = Array.isArray(data.result.warnings) ? data.result.warnings : [];
    summary = `extract_sysid ${mode} 完成：${Object.keys(data.result).length} 个结果字段` + (warnings.length ? `；${warnings.length} 条警告` : '');
  } else {
    summary = `系统辨识指标提取未返回可解析 JSON（退出码 ${r.exitCode}）；详见 stdout/stderr。`;
  }
  return result('extract_sysid', r.exitCode, {
    summary,
    data,
    stdout: data ? undefined : joinOutput(r.stdout),
    stderr: joinOutput(r.stderr),
  });
}

async function extractMediaAction(py, args, base, exec) {
  const docx = requireString(args, 'docx');
  const out = stringArg(args, 'out', '贴图');
  const manifest = stringArg(args, 'manifest');
  const argv = ['-X', 'utf8', path.join(SCRIPTS, 'extract_media.py'), '--docx', docx, '--out', out];
  pushOpt(argv, '--manifest', manifest);
  const r = await runScriptArgv(py, argv, base);
  const m = /已抽出\s+(\d+)\s+张图/.exec(r.stdout);
  const count = m ? Number(m[1]) : undefined;
  const outAbs = path.resolve(base, out);
  const manifestAbs = path.resolve(base, manifest || path.join(out, '贴图清单.md'));
  const artifacts = [outAbs];
  if (existsSync(manifestAbs)) artifacts.push(manifestAbs);
  const data = { docx, out: outAbs, manifest: manifestAbs };
  if (count !== undefined) data.count = count;
  return result('extract_media', r.exitCode, {
    summary: count === undefined ? `截图抽取退出码 ${r.exitCode}` : `已抽出 ${count} 张图到 ${outAbs}`,
    data,
    stdout: joinOutput(r.stdout),
    stderr: joinOutput(r.stderr),
    artifacts: artifacts.filter((p) => existsSync(p)),
  });
}

async function compareSimilarityAction(py, args, base, exec) {
  const draft = stringArg(args, 'draft', '报告草稿.md');
  const baselines = stringListArg(args, 'baseline');
  if (baselines.length === 0) argError('compare_similarity 至少需要一个 baseline（往年他人报告或目录）');
  const argv = ['-X', 'utf8', path.join(SCRIPTS, 'compare_similarity.py'), '--draft', draft];
  pushList(argv, '--baseline', baselines);
  argv.push('--json');
  const r = await runScriptArgv(py, argv, base);
  const data = parseJsonText(r.stdout);
  const summary = data
    ? `相似度检查：${data.needs_revise ? '需改写' : '未超阈值'}（退出码 ${r.exitCode}）`
    : `相似度检查退出码 ${r.exitCode}；详见 stderr。`;
  return result('compare_similarity', r.exitCode, {
    summary,
    data,
    stdout: data ? undefined : joinOutput(r.stdout),
    stderr: joinOutput(r.stderr),
  });
}

async function readBarChartAction(py, args, base, exec) {
  const image = requireString(args, 'image');
  let ticks = args.ticks;
  if (Array.isArray(ticks)) ticks = ticks.join(',');
  if (typeof ticks !== 'string' || !ticks.trim()) argError('read_bar_chart 需要 ticks（逗号分隔的刻度字符串）');
  const argv = ['-X', 'utf8', path.join(SCRIPTS, 'read_bar_chart.py'), image, '--ticks', ticks];
  let region = args.region;
  if (Array.isArray(region)) region = region.join(',');
  if (region !== undefined) pushOpt(argv, '--region', String(region));
  let barRgb = args.bar_rgb;
  if (Array.isArray(barRgb)) barRgb = barRgb.join(',');
  if (barRgb !== undefined) pushOpt(argv, '--bar-rgb', String(barRgb));
  pushOpt(argv, '--sig', numberArg(args, 'sig'));
  if (args.no_subpixel === true) argv.push('--no-subpixel');
  if (args.no_calibrate === true) argv.push('--no-calibrate');
  const r = await runScriptArgv(py, argv, base);
  return result('read_bar_chart', r.exitCode, {
    summary: r.exitCode === 0 ? '读数完成，表格见 stdout（登记进指标卡片时保留分辨率与校准偏移）。' : `读图脚本退出码 ${r.exitCode}。`,
    stdout: joinOutput(r.stdout),
    stderr: joinOutput(r.stderr),
  });
}

async function rawAction(py, action, rawArgv, base, exec) {
  if (!Array.isArray(rawArgv) || rawArgv.some((v) => typeof v !== 'string')) argError('args 必须是字符串数组');
  let argv = [...rawArgv];
  if (JSON_ACTIONS.has(action) && !argv.includes('--json')) argv.push('--json');
  const script = path.join(SCRIPTS, SCRIPTS_BY_ACTION[action]);
  const r = await runScriptArgv(py, ['-X', 'utf8', script, ...argv], base);
  let data;
  if (JSON_ACTIONS.has(action) || argv.includes('--json')) data = parseJsonText(r.stdout);
  const summary = data && data.verdict ? `总体结论：${data.verdict}` : `${action} 原始参数调用退出码 ${r.exitCode}`;
  return result(action, r.exitCode, {
    summary,
    data,
    stdout: data ? undefined : joinOutput(r.stdout),
    stderr: joinOutput(r.stderr),
  });
}

async function runAction(ctx, args, exec) {
  if (!args || typeof args !== 'object' || Array.isArray(args)) argError('arguments 必须是对象');
  const action = args.action;
  if (typeof action !== 'string' || !ACTIONS.includes(action)) argError(`action 必须是 ${ACTIONS.join('|')} 之一`);

  if (!exec.agent || !exec.agent.session) throw new Error('auto_lab_report 需要一个真实的 Agent Session');
  const session = exec.agent.session;
  if (typeof ctx.workingDirectory.host === 'function' && ctx.workingDirectory.host(session)) {
    throw new Error('auto_lab_report 只支持本机执行宿主；当前会话的工作目录在远端/容器宿主上，不能在 Host 本机代替运行。');
  }
  if (action === 'environment') return environmentAction(exec);

  const policy = ctx.sandboxPolicy.resolve({ session });
  const roots = allowedRoots(policy);
  if (WRITE_ACTIONS.has(action) && policy.mode === 'read-only') {
    throw new Error(`auto_lab_report: 当前会话是只读（read-only）模式，不能执行写盘动作 ${action}。`);
  }
  const base = await resolveBase(ctx, exec, args.dir, roots);

  if (Array.isArray(args.args)) {
    if (!SCRIPTS_BY_ACTION[action]) argError(`${action} 不接受 args 原始参数`);
    if (policy.mode === 'read-only' && WRITE_ACTIONS.has(action)) {
      throw new Error(`auto_lab_report: 当前会话是只读（read-only）模式，不能执行写盘动作 ${action}。`);
    }
    assertRawArgvPaths(args.args, base, roots);
    const runtimePy = { ...(await resolvePython(exec.signal)), ctx, policy, exec };
    return rawAction(runtimePy, action, args.args, base, exec);
  }

  assertDeclaredPaths(action, args, base, roots);
  const py = { ...(await resolvePython(exec.signal)), ctx, policy, exec };
  switch (action) {
    case 'probe_template': return probeTemplateAction(py, args, base, exec);
    case 'validate': return validateAction(py, args, base, exec);
    case 'render_docx': return renderDocxAction(py, args, base, exec);
    case 'extract_metrics': return extractMetricsAction(py, args, base, exec);
    case 'extract_sysid': return extractSysidAction(py, args, base, exec);
    case 'extract_media': return extractMediaAction(py, args, base, exec);
    case 'compare_similarity': return compareSimilarityAction(py, args, base, exec);
    case 'read_bar_chart': return readBarChartAction(py, args, base, exec);
    default: argError(`未知 action：${action}`);
  }
  return undefined;
}

function renderToolResult(_args, value) {
  const lines = [`auto_lab_report ${value.action} · ${value.ok ? 'OK' : '未通过/未完成'} · exit ${value.exit_code}`];
  if (value.summary) lines.push(value.summary);

  if (value.action === 'validate' && value.data && Array.isArray(value.data.checks)) {
    for (const check of value.data.checks) {
      lines.push(`[${check.status}] ${check.check}${check.evidence ? ` — ${check.evidence}` : ''}`);
      if (check.status !== 'PASS' && Array.isArray(check.details)) {
        for (const detail of check.details.slice(0, 20)) lines.push(`    - ${detail}`);
        if (check.details.length > 20) lines.push(`    … 其余 ${check.details.length - 20} 条省略（见 JSON）`);
      }
    }
  } else if (value.data !== undefined) {
    lines.push(JSON.stringify(compactValue(value.data), null, 2));
  }

  if (value.stdout) lines.push(value.stdout);
  if (value.stderr) lines.push(`stderr:\n${value.stderr}`);
  if (Array.isArray(value.artifacts) && value.artifacts.length) {
    lines.push('产物：');
    for (const artifact of value.artifacts) lines.push(`  ${artifact}`);
  }
  return [{ type: 'text', text: lines.join('\n') }];
}

function clipText(value, max) {
  const text = String(value ?? '');
  return text.length > max ? `${text.slice(0, Math.max(0, max - 1))}…` : text;
}

/**
 * Persisted as `tool/result.data.meta` for replay and for the session projection below.
 * It must stay pure (args + canonical value only) and small enough to store for every call.
 */
function buildPresentationMeta(_args, value) {
  const meta = {
    action: String(value.action || ''),
    ok: value.ok === true,
    exit_code: Number.isInteger(value.exit_code) ? value.exit_code : 0,
    summary: clipText(value.summary, 220),
  };
  if (value.action === 'validate' && value.data && Array.isArray(value.data.checks)) {
    const counts = { PASS: 0, NEEDS_FIXES: 0, UNVERIFIED: 0 };
    const issues = [];
    for (const check of value.data.checks) {
      if (counts[check.status] !== undefined) counts[check.status] += 1;
      if (check.status !== 'PASS') {
        const allDetails = Array.isArray(check.details) ? check.details : [];
        issues.push({
          status: String(check.status),
          check: clipText(check.check, 120),
          details: allDetails.slice(0, 4).map((item) => clipText(item, 240)),
          detailsTotal: allDetails.length,
        });
      }
    }
    meta.gate = { verdict: String(value.data.verdict || ''), counts, issues };
  }
  return { autoLabReport: meta };
}

const projectionObjectSchema = {
  parse(value) {
    if (!value || typeof value !== 'object' || Array.isArray(value)) {
      throw new Error('autoLabReport projection expects an object');
    }
    if (value.lastAction !== null && typeof value.lastAction !== 'string') {
      throw new Error('autoLabReport projection: lastAction must be a string or null');
    }
    if (typeof value.lastSeq !== 'number' || !Number.isFinite(value.lastSeq)) {
      throw new Error('autoLabReport projection: lastSeq must be a finite number');
    }
    if (!value.evidence || typeof value.evidence !== 'object' || Array.isArray(value.evidence)) {
      throw new Error('autoLabReport projection: evidence must be an object');
    }
    if (value.gate !== null && (typeof value.gate !== 'object' || Array.isArray(value.gate))) {
      throw new Error('autoLabReport projection: gate must be an object or null');
    }
    return value;
  },
};

function emptyProjectionState() {
  return { lastAction: null, lastSeq: -1, evidence: {}, gate: null };
}

function isFileMutationResult(event) {
  if (!event || event.type !== 'tool/result' || !event.data) return false;
  if (event.data.message && event.data.message.isError === true) return false;
  const meta = event.data.meta;
  if (!meta || typeof meta !== 'object') return false;
  // write results carry operation/path; edit and apply_patch carry non-empty diffs.
  return typeof meta.operation === 'string' || (Array.isArray(meta.diffs) && meta.diffs.length > 0);
}

function foldProjectionEvent(state, event) {
  if (!event || event.type !== 'tool/result') return state;
  const meta = event.data && event.data.meta && event.data.meta.autoLabReport;
  if (!meta || typeof meta !== 'object' || typeof meta.action !== 'string') {
    if (state.gate && !state.gate.invalid && state.gate.stale !== true && isFileMutationResult(event)) {
      return { ...state, gate: { ...state.gate, stale: true } };
    }
    return state;
  }
  const action = meta.action;
  const stage = STAGE_FOR_ACTION[action];
  const seq = typeof event.seq === 'number' ? event.seq : state.lastSeq;

  let evidence = state.evidence;
  if (stage) {
    evidence = {
      ...evidence,
      [stage]: {
        ok: meta.ok === true,
        action,
        exit_code: Number(meta.exit_code) || 0,
        summary: typeof meta.summary === 'string' ? meta.summary : '',
        seq,
      },
    };
  }

  let gate = state.gate;
  if (action === 'validate') {
    if (meta.gate && typeof meta.gate === 'object') {
      gate = {
        verdict: String(meta.gate.verdict || ''),
        counts: meta.gate.counts && typeof meta.gate.counts === 'object'
          ? meta.gate.counts
          : { PASS: 0, NEEDS_FIXES: 0, UNVERIFIED: 0 },
        issues: Array.isArray(meta.gate.issues) ? meta.gate.issues : [],
        seq,
        stale: false,
      };
    } else {
      // A later validate without a parseable result must replace the old gate,
      // not leave an earlier PASS visible as if it were still the latest answer.
      gate = {
        verdict: '',
        counts: { PASS: 0, NEEDS_FIXES: 0, UNVERIFIED: 0 },
        issues: [],
        seq,
        invalid: true,
        exit_code: Number(meta.exit_code) || 0,
        stale: false,
      };
    }
  } else if (
    state.gate && !state.gate.invalid && state.gate.stale !== true
    && WRITE_ACTIONS.has(action)
  ) {
    // Writing the docx/baseline/media after a gate makes that gate a snapshot of
    // an older state. Read-only actions after validate no longer invalidate it.
    gate = { ...state.gate, stale: true };
  }

  return { ...state, lastAction: action, lastSeq: seq, evidence, gate };
}

function positiveNumber(value, fallback) {
  const number = Number(value);
  return Number.isFinite(number) && number > 0 ? Math.floor(number) : fallback;
}

export async function apply(ctx, config = {}) {
  runtimeSettings = {
    timeoutMs: positiveNumber(config?.timeoutMs ?? process.env.ALR_TIMEOUT_MS, DEFAULT_TIMEOUT_MS),
    maxOutputBytes: positiveNumber(config?.maxOutputBytes ?? process.env.ALR_MAX_OUTPUT_BYTES, DEFAULT_MAX_OUTPUT_BYTES),
  };
  configuredPython = typeof config?.python === 'string' && config.python.trim() ? config.python.trim() : undefined;
  const skill = loadSkill();
  ctx.skills.register({
    name: SKILL_NAME,
    description: skill.description,
    content: skill.content,
    source: 'runtime',
    provider: 'auto-lab-report',
    path: path.join(ROOT, 'SKILL.md'),
    resourceBase: { kind: 'directory', path: ROOT },
    invocation: { modelInvocable: true, userInvocable: true },
  });

  ctx.tools.register({
    name: TOOL_NAME,
    description: TOOL_DESCRIPTION,
    parameters: PARAMETERS,
    output: {
      schema: {
        type: 'object',
        additionalProperties: true,
        properties: {
          ok: { type: 'boolean' },
          action: { type: 'string' },
          exit_code: { type: 'integer' },
          summary: { type: 'string' },
          data: { type: 'object', additionalProperties: true },
          stdout: { type: 'string' },
          stderr: { type: 'string' },
          artifacts: { type: 'array', items: { type: 'string' } },
        },
        required: ['ok', 'action', 'exit_code'],
      },
      render: renderToolResult,
      presentationMeta: buildPresentationMeta,
    },
    async execute(args, exec) {
      return runAction(ctx, args, exec);
    },
  });

  const projections = typeof ctx.get === 'function' ? ctx.get('sessionProjections') : undefined;
  if (projections) {
    await projections.register({
      key: PROJECTION_KEY,
      stateSchema: projectionObjectSchema,
      stateVersion: 2,
      init: () => emptyProjectionState(),
      apply: foldProjectionEvent,
      wire: {
        viewSchema: projectionObjectSchema,
        view: (state) => state,
        summary: false,
      },
    });
  }
}
