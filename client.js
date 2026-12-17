/**
 * DSH Client half for auto-lab-report v0.3.
 *
 * A compact progress dock above the composer. It reads the Host session projection
 * `autoLabReport` (derived from auto_lab_report tool results) and shows the five
 * tool-backed checkpoints, the latest validate() gate, and its unverified items.
 */

window.__ModuleLoader__.load({
  id: 'dsh-auto-lab-report',
  factory(require) {
    const React = require('react');
    const h = React.createElement;
    const NS = 'autoLabReport';

    const zh = {
      'title': '实验报告进展',
      'evidenceOnly': '只统计 auto_lab_report 留下的工具证据：命令成功 ≠ 报告合格；写作与独立审查不在此面板内。',
      'step.environment': 'P 环境探测',
      'step.template': '0 模板探测',
      'step.data': '2 数据/读图',
      'step.gate': '5 机械校验',
      'step.render': '7 DOCX 渲染',
      'state.pending': '未留证',
      'state.done': '命令成功',
      'state.attention': '需处理',
      'state.stale': '待复核',
      'verdict.pass': '通过',
      'verdict.fix': '待修',
      'verdict.unverified': '未验证',
      'progress': '工具证据 {done}/{total}',
      'gate.title': '最近门禁',
      'gate.none': '还没有运行 validate。',
      'gate.invalid': '最近一次 validate 没有可解析的结果（退出码 {exit}）。',
      'gate.stale': '这次校验之后报告文件或输出被修改过；请重新运行 validate。',
      'gate.scope': '只代表最近一次 validate 的结果，不代表当前文件。',
      'gate.staleBadge': '待复核',
      'counts': '通过 {pass} · 未验证 {unverified} · 待修 {fix}',
      'unverified.title': '未验证项',
      'unverified.none': '无未验证项。',
      'fix.title': '待修项',
      'fix.none': '无待修项。',
      'detailsMore': '另有 {count} 条，见完整校验结果。',
    };

    const en = {
      'title': 'Lab report progress',
      'evidenceOnly': 'Counts only auto_lab_report tool evidence: a successful command does not mean the report passes. Drafting and independent review are not shown here.',
      'step.environment': 'P Environment',
      'step.template': '0 Template check',
      'step.data': '2 Data / chart',
      'step.gate': '5 Validation gate',
      'step.render': '7 DOCX render',
      'state.pending': 'No evidence',
      'state.done': 'Command succeeded',
      'state.attention': 'Needs attention',
      'state.stale': 'Recheck',
      'verdict.pass': 'Pass',
      'verdict.fix': 'Needs fixes',
      'verdict.unverified': 'Unverified',
      'progress': 'Tool evidence {done}/{total}',
      'gate.title': 'Latest gate',
      'gate.none': 'validate has not been run yet.',
      'gate.invalid': 'The latest validate produced no parseable result (exit {exit}).',
      'gate.stale': 'Report files or output changed after this validation; run validate again.',
      'gate.scope': 'Shows the latest validate result only, not the current files.',
      'gate.staleBadge': 'Recheck',
      'counts': '{pass} passed · {unverified} unverified · {fix} needs fixes',
      'unverified.title': 'Unverified',
      'unverified.none': 'No unverified items.',
      'fix.title': 'Needs fixes',
      'fix.none': 'No fix items.',
      'detailsMore': '{count} more item(s) in the full validation result.',
    };

    const STEPS = [
      { key: 'environment', label: 'step.environment' },
      { key: 'template', label: 'step.template' },
      { key: 'data', label: 'step.data' },
      { key: 'gate', label: 'step.gate' },
      { key: 'render', label: 'step.render' },
    ];

    // Geometry and surfaces follow the host TodoPanel/GoalBar dock cards:
    // the same composer width formula, cap and stack gap (the stack owns spacing).
    const CSS = [
      '.alr-report-dock{box-sizing:border-box;flex:none;overflow:hidden;margin:0 auto;width:calc(100% - var(--dsh-composer-side-clearance,0px) - var(--dsh-composer-side-clearance,0px) - var(--dsh-composer-dock-inset,0px) - var(--dsh-composer-dock-inset,0px) - var(--dsh-composer-dock-inset,0px) - var(--dsh-composer-dock-inset,0px));max-width:calc(var(--dsh-composer-card-max-width,720px) - var(--dsh-composer-dock-inset,0px) - var(--dsh-composer-dock-inset,0px) - var(--dsh-composer-dock-inset,0px) - var(--dsh-composer-dock-inset,0px));border:1px solid var(--dsw-alias-border-l1);border-radius:var(--dsw-radius-lg,12px);background:var(--dsw-specific-menu,var(--dsw-alias-bg-layer-1));backdrop-filter:var(--dsw-menu-backdrop-filter,none);box-shadow:var(--dsw-elevation-panel,none);color:var(--dsw-alias-label-primary);font-size:13px;line-height:1.5;}',
      '.alr-report-head{display:flex;align-items:center;gap:10px;width:100%;padding:6px 12px;border:0;background:transparent;color:inherit;font:inherit;cursor:pointer;text-align:left;}',
      '.alr-report-head:hover{background:var(--dsw-alias-bg-layer-2);}',
      '.alr-report-head:focus-visible{outline:2px solid var(--dsw-alias-brand-primary);outline-offset:-2px;border-radius:var(--dsw-radius-lg,12px);}',
      '.alr-report-title{flex:none;font-size:13px;line-height:24px;font-weight:500;}',
      '.alr-report-progress{flex:1 1 auto;min-width:0;overflow:hidden;color:var(--dsw-alias-label-secondary);font-size:13px;line-height:20px;text-overflow:ellipsis;white-space:nowrap;}',
      '.alr-report-verdict{flex:none;padding:1px 7px;border:1px solid currentColor;border-radius:999px;font-size:11px;font-weight:600;letter-spacing:.02em;}',
      '.alr-report-verdict[data-verdict="PASS"]{color:var(--dsw-alias-state-success-primary);}',
      '.alr-report-verdict[data-verdict="NEEDS_FIXES"]{color:var(--dsw-alias-state-error-primary);}',
      '.alr-report-verdict[data-verdict="UNVERIFIED"]{color:var(--dsw-alias-state-warn-primary);}',
      '.alr-report-verdict[data-stale="true"]{opacity:.55;}',
      '.alr-report-chevron{flex:none;color:var(--dsw-alias-label-secondary);font-size:11px;}',
      '.alr-report-body{max-height:220px;overflow-y:auto;overscroll-behavior:contain;padding:6px 12px 8px;border-top:1px solid var(--dsw-alias-border-l1);}',
      '.alr-report-note{margin:2px 0 8px;color:var(--dsw-alias-label-secondary);font-size:12px;line-height:1.5;}',
      '.alr-report-list{display:grid;gap:6px;margin:0 0 8px;padding:0;list-style:none;}',
      '.alr-report-row{display:flex;align-items:center;gap:10px;font-size:13px;line-height:20px;}',
      '.alr-report-dot{flex:none;width:7px;height:7px;border-radius:50%;background:var(--dsw-alias-state-idle-primary);}',
      '.alr-report-step[data-kind="done"] .alr-report-dot{background:var(--dsw-alias-state-success-primary);}',
      '.alr-report-step[data-kind="unverified"] .alr-report-dot{background:var(--dsw-alias-state-warn-primary);}',
      '.alr-report-step[data-kind="fix"] .alr-report-dot{background:var(--dsw-alias-state-error-primary);}',
      '.alr-report-step[data-kind="attention"] .alr-report-dot{background:var(--dsw-alias-state-warn-primary);}',
      '.alr-report-step[data-kind="stale"] .alr-report-dot{background:var(--dsw-alias-state-warn-primary);opacity:.55;}',
      '.alr-report-stepstate{margin-left:auto;color:var(--dsw-alias-label-secondary);}',
      '.alr-report-step[data-kind="unverified"] .alr-report-stepstate{color:var(--dsw-alias-state-warn-primary);}',
      '.alr-report-step[data-kind="fix"] .alr-report-stepstate{color:var(--dsw-alias-state-error-primary);}',
      '.alr-report-step[data-kind="stale"] .alr-report-stepstate{color:var(--dsw-alias-state-warn-primary);}',
      '.alr-report-reason{margin:2px 0 0 17px;color:var(--dsw-alias-label-secondary);font-size:12px;line-height:1.5;word-break:break-word;}',
      '.alr-report-section{margin-top:8px;padding-top:8px;border-top:1px solid var(--dsw-alias-border-l1);}',
      '.alr-report-sectionhead{display:flex;align-items:center;gap:8px;font-weight:600;}',
      '.alr-report-counts{margin:2px 0 4px;color:var(--dsw-alias-label-secondary);}',
      '.alr-report-scope{margin:2px 0;color:var(--dsw-alias-label-secondary);font-size:12px;line-height:1.5;}',
      '.alr-report-stale{margin:2px 0;color:var(--dsw-alias-state-warn-primary);font-size:12px;line-height:1.5;}',
      '.alr-report-issuehead{display:flex;align-items:center;gap:6px;margin-top:6px;color:var(--dsw-alias-label-secondary);font-weight:600;}',
      '.alr-report-issues{display:grid;gap:4px;margin:2px 0 0;padding:0;list-style:none;}',
      '.alr-report-issue{padding-left:8px;border-left:2px solid var(--dsw-alias-border-l2);}',
      '.alr-report-issue[data-status="UNVERIFIED"]{border-left-color:var(--dsw-alias-state-warn-primary);}',
      '.alr-report-issue[data-status="NEEDS_FIXES"]{border-left-color:var(--dsw-alias-state-error-primary);}',
      '.alr-report-issuename{font-weight:600;}',
      '.alr-report-issuedetail{color:var(--dsw-alias-label-secondary);word-break:break-word;}',
      '.alr-report-empty{color:var(--dsw-alias-label-secondary);}',
    ].join('');

    function asList(value) {
      return Array.isArray(value) ? value : [];
    }

    /** One of none | invalid | stale | pass | fix | unverified | unknown. */
    function gateStatus(state) {
      const gate = state && state.gate;
      if (!gate || typeof gate !== 'object') return 'none';
      if (gate.invalid === true) return 'invalid';
      if (gate.stale === true) return 'stale';
      if (gate.verdict === 'PASS') return 'pass';
      if (gate.verdict === 'NEEDS_FIXES') return 'fix';
      if (gate.verdict === 'UNVERIFIED') return 'unverified';
      return 'unknown';
    }

    /** Visual kind for a step row: pending | done | attention | unverified | fix | stale. */
    function stepKind(state, key) {
      const evidence = state && state.evidence && state.evidence[key];
      if (!evidence) return 'pending';
      if (key === 'gate') {
        const gate = gateStatus(state);
        if (gate === 'pass') return 'done';
        if (gate === 'fix') return 'fix';
        if (gate === 'unverified') return 'unverified';
        if (gate === 'stale') return 'stale';
        return 'attention';
      }
      return evidence.ok ? 'done' : 'attention';
    }

    function stepLabel(state, key, t) {
      if (key === 'gate') {
        const gate = gateStatus(state);
        if (gate === 'pass') return t('verdict.pass');
        if (gate === 'fix') return t('verdict.fix');
        if (gate === 'unverified') return t('verdict.unverified');
        if (gate === 'stale') return t('state.stale');
        if (gate === 'none') return t('state.pending');
        return t('state.attention');
      }
      const kind = stepKind(state, key);
      if (kind === 'done') return t('state.done');
      if (kind === 'pending') return t('state.pending');
      return t('state.attention');
    }

    function verdictLabel(t, verdict) {
      if (verdict === 'PASS') return t('verdict.pass');
      if (verdict === 'NEEDS_FIXES') return t('verdict.fix');
      if (verdict === 'UNVERIFIED') return t('verdict.unverified');
      return String(verdict || '');
    }

    function issueList(items, t) {
      return h('ul', { className: 'alr-report-issues' },
        items.map((item, index) => {
          const details = asList(item.details).filter(Boolean);
          const total = typeof item.detailsTotal === 'number' ? item.detailsTotal : details.length;
          const remaining = Math.max(0, total - details.length);
          return h('li', {
            key: `${item.check || 'issue'}-${index}`,
            className: 'alr-report-issue',
            'data-status': item.status,
          },
          h('div', { className: 'alr-report-issuename' }, String(item.check || item.status || '')),
          details.length ? h('div', { className: 'alr-report-issuedetail' }, details.join(' ')) : null,
          remaining > 0 ? h('div', { className: 'alr-report-issuedetail' }, t('detailsMore', { count: remaining })) : null);
        }));
    }

    function LabReportDock(props) {
      const { useProjection, t } = props;
      const state = useProjection(NS);
      const [open, setOpen] = React.useState(false);
      const reactUseId = React.useId;
      const bodyId = typeof reactUseId === 'function' ? reactUseId() : 'alr-report-body';

      if (!state || typeof state !== 'object' || !state.lastAction) return null;
      const hasEvidence = STEPS.some((step) => Boolean(state.evidence && state.evidence[step.key]));
      if (!hasEvidence) return null;

      const done = STEPS.filter((step) => stepKind(state, step.key) === 'done').length;
      const gate = state.gate && typeof state.gate === 'object' ? state.gate : null;
      const gs = gateStatus(state);
      const stale = gs === 'stale';
      const invalid = gs === 'invalid';
      const counts = gate && gate.counts && typeof gate.counts === 'object'
        ? gate.counts
        : { PASS: 0, NEEDS_FIXES: 0, UNVERIFIED: 0 };
      const issues = gate ? asList(gate.issues) : [];
      const unverified = issues.filter((item) => item && item.status === 'UNVERIFIED');
      const fixes = issues.filter((item) => item && item.status === 'NEEDS_FIXES');

      const headerBadge = gate && !invalid && gate.verdict
        ? h('span', {
          className: 'alr-report-verdict',
          'data-verdict': gate.verdict,
          'data-stale': stale ? 'true' : 'false',
          title: stale ? t('gate.stale') : undefined,
        }, verdictLabel(t, gate.verdict))
        : null;

      let gateSection;
      if (!gate) {
        gateSection = h('div', { className: 'alr-report-section alr-report-empty' }, t('gate.none'));
      } else if (invalid) {
        gateSection = h('div', { className: 'alr-report-section' },
          h('div', { className: 'alr-report-stale' }, t('gate.invalid', { exit: Number(gate.exit_code) || 0 })));
      } else {
        const unverifiedBody = unverified.length === 0
          ? h('div', { className: 'alr-report-empty' }, t('unverified.none'))
          : issueList(unverified, t);
        const fixesBody = fixes.length === 0
          ? h('div', { className: 'alr-report-empty' }, t('fix.none'))
          : issueList(fixes, t);
        gateSection = h('div', { className: 'alr-report-section' },
          h('div', { className: 'alr-report-sectionhead' },
            h('span', null, t('gate.title')),
            h('span', { className: 'alr-report-verdict', 'data-verdict': gate.verdict }, verdictLabel(t, gate.verdict))),
          h('div', { className: 'alr-report-counts' }, t('counts', {
            pass: Number(counts.PASS) || 0,
            unverified: Number(counts.UNVERIFIED) || 0,
            fix: Number(counts.NEEDS_FIXES) || 0,
          })),
          stale ? h('div', { className: 'alr-report-stale' }, t('gate.stale')) : null,
          h('div', { className: 'alr-report-scope' }, t('gate.scope')),
          h('div', { className: 'alr-report-issuehead' }, t('unverified.title')),
          unverifiedBody,
          h('div', { className: 'alr-report-issuehead' }, t('fix.title')),
          fixesBody);
      }

      const steps = h('ul', { className: 'alr-report-list' },
        STEPS.map((step) => {
          const kind = stepKind(state, step.key);
          const evidence = state.evidence && state.evidence[step.key];
          const reason = step.key !== 'gate' && kind === 'attention' && evidence && evidence.summary
            ? h('div', { className: 'alr-report-reason' }, String(evidence.summary))
            : null;
          return h('li', { key: step.key, className: 'alr-report-step', 'data-kind': kind },
            h('div', { className: 'alr-report-row' },
              h('span', { className: 'alr-report-dot', 'aria-hidden': 'true' }),
              h('span', { className: 'alr-report-stepname' }, t(step.label)),
              h('span', { className: 'alr-report-stepstate' }, stepLabel(state, step.key, t))),
            reason);
        }));

      return h('section', { className: 'alr-report-dock', 'aria-label': t('title') },
        h('style', null, CSS),
        h('button', {
          type: 'button',
          className: 'alr-report-head',
          'aria-expanded': open,
          'aria-controls': bodyId,
          onClick: () => setOpen((value) => !value),
        },
        h('span', { className: 'alr-report-title' }, t('title')),
        h('span', { className: 'alr-report-progress' }, t('progress', { done, total: STEPS.length })),
        headerBadge,
        stale ? h('span', { className: 'alr-report-verdict', 'data-verdict': 'UNVERIFIED' }, t('gate.staleBadge')) : null,
        h('span', { className: 'alr-report-chevron', 'aria-hidden': 'true' }, open ? '▾' : '▸')),
        open ? h('div', { className: 'alr-report-body', id: bodyId },
          h('p', { className: 'alr-report-note' }, t('evidenceOnly')),
          steps,
          gateSection)
        : null);
    }

    return {
      inject: ['slots', 'locale'],
      apply(ctx) {
        ctx.effect(() => ctx.locale.register(NS, { zh, en }), 'auto-lab-report: locale');
        ctx.slots.inject('conversation.input.dock', () => ctx.slots.register({
          name: 'conversation.input.dock',
          id: 'auto-lab-report',
          order: 30,
          locale: NS,
        }, LabReportDock));
      },
    };
  },
});
