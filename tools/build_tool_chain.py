# -*- coding: utf-8 -*-
"""
把一次 Hy4 运行（一个 pass 目录）的全部工具调用按顺序渲染成一个独立的 HTML 页面。

页面有两种视图：
  - 时间线：每个轨道（主智能体 / 子智能体）一条泳道，横轴是时间，点按工具着色，点之间连线表示调用顺序；
  - 顺序链：每个轨道的调用排成一条带箭头的链，节点内是该轨道内的调用序号。

用法：
    python -I build_tool_chain.py <pass目录> <输出html>

注意：数据集把每次工具调用在 markdown 里渲染了两遍，这里按调用 ID 去重，只取第一次出现。
"""
import sys
import os
import re
import json
import collections
from datetime import datetime

BT = chr(96)
NL = chr(10)
Q = chr(34)
MARKER = '**Tool Call: ' + BT
FENCE = BT * 3

COLORS = {
    'mcp__search_tools__search': '#3b82f6',
    'mcp__search_tools__open': '#06b6d4',
    'mcp__search_tools__find': '#ec4899',
    'mcp__search_tools__visit': '#8b5cf6',
    'Bash': '#f97316',
    'Read': '#22c55e',
    'Write': '#16a34a',
    'Edit': '#15803d',
    'Agent': '#ef4444',
    'SendMessage': '#f43f5e',
    'TaskCreate': '#78716c',
    'TaskUpdate': '#57534e',
    'TaskGet': '#a8a29e',
    'TaskList': '#292524',
    'TaskStop': '#44403c',
    'Skill': '#eab308',
}
SHORT = {
    'mcp__search_tools__search': 'search',
    'mcp__search_tools__open': 'open',
    'mcp__search_tools__find': 'find',
    'mcp__search_tools__visit': 'visit',
    'SendMessage': 'SendMsg',
}
VERDICT = {'solved': '通过', 'unsolved': '未通过', 'partial': '部分通过'}


def short(name):
    return SHORT.get(name, name if len(name) <= 11 else name[:11])


def flat(x, n):
    return ' '.join(str(x).split())[:n]


def agent_desc(name, args):
    """Agent 调用的 description，从完整参数里取（工具条目里的 args 会被截断，长 prompt 会让 json 解析失败）。"""
    if name != 'Agent':
        return ''
    try:
        a = json.loads(args) if isinstance(args, str) else args
        return str((a or {}).get('description', '')).strip()
    except Exception:
        return ''


def brief(name, args):
    """给提示框用的一句话摘要。"""
    try:
        d = json.loads(args)
    except Exception:
        d = None
    if not isinstance(d, dict):
        return ''
    e = name.rsplit('_', 1)[-1]
    if e == 'search':
        return flat(d.get('query'), 90)
    if e == 'open':
        s = 'id=' + str(d.get('id'))
        if d.get('cursor') is not None:
            s += ', cursor=' + str(d.get('cursor'))
        return s
    if e == 'find':
        return flat(d.get('pattern'), 60)
    if e == 'visit':
        s = flat(d.get('url'), 90)
        if d.get('goal'):
            s += '  —  ' + flat(d.get('goal'), 80)
        return s
    if name == 'Bash':
        return flat(d.get('command'), 120)
    if name in ('Read', 'Write'):
        return flat(d.get('file_path'), 90)
    if name == 'Edit':
        return flat(d.get('file_path'), 60) + '  ←  ' + flat(d.get('old_string'), 50)
    if name == 'Agent':
        return flat(d.get('description'), 80)
    if name == 'SendMessage':
        return '→ ' + flat(d.get('to'), 30) + ': ' + flat(d.get('summary'), 60)
    if name == 'TaskCreate':
        return flat(d.get('subject'), 80)
    if name == 'TaskUpdate':
        return '#' + flat(d.get('taskId'), 6) + ' → ' + flat(d.get('status'), 20)
    if name == 'TaskGet':
        return '#' + flat(d.get('taskId'), 6)
    if name == 'TaskStop':
        return flat(d.get('task_id'), 60)
    if name == 'Skill':
        return flat(d.get('skill'), 40) + ' ' + flat(d.get('args'), 60)
    if name == 'TaskList':
        return ''
    return flat(json.dumps(d, ensure_ascii=False), 100)


def cut(x, n):
    s = flat(x, n + 2)
    return s[:n] + '…' if len(s) > n else s


def label(name, args, n=26):
    """文字版调用链里一个调用的写法：工具名(关键参数)。"""
    try:
        d = json.loads(args)
    except Exception:
        d = None
    if not isinstance(d, dict):
        return short(name)
    e = name.rsplit('_', 1)[-1]
    if e == 'search':
        return 'search(%s)' % cut(d.get('query'), n)
    if e == 'open':
        s = 'open(id=%s' % cut(d.get('id'), 30)
        if d.get('cursor') is not None:
            s += ',c=%s' % d.get('cursor')
        return s + ')'
    if e == 'find':
        return 'find(%s)' % cut(d.get('pattern'), 16)
    if e == 'visit':
        return 'visit(%s)' % cut(re.sub(r'^https?://(www\.)?', '', str(d.get('url'))), n + 6)
    if name == 'Bash':
        return 'Bash(%s)' % cut(d.get('command'), n + 6)
    if name in ('Read', 'Write', 'Edit'):
        return '%s(%s)' % (name, cut(str(d.get('file_path')).replace(os.sep, '/'), 24))
    if name == 'Agent':
        return 'Agent(%s)' % cut(d.get('description'), n + 4)
    if name == 'SendMessage':
        return 'SendMessage(%s)' % cut(d.get('summary'), 24)
    if name == 'TaskCreate':
        return 'TaskCreate(%s)' % cut(d.get('subject'), n + 4)
    if name == 'TaskUpdate':
        return 'TaskUpdate(#%s→%s)' % (d.get('taskId'), d.get('status'))
    if name == 'TaskGet':
        return 'TaskGet(#%s)' % d.get('taskId')
    if name == 'TaskStop':
        return 'TaskStop(%s)' % cut(d.get('task_id'), 20)
    if name == 'Skill':
        return 'Skill(%s)' % cut(d.get('skill'), 20)
    return short(name)


def result_text(block):
    try:
        d = json.loads(block.strip().rstrip(',').strip())
    except Exception:
        return block
    if isinstance(d, list):
        return NL.join(str(x.get('text', '')) for x in d if isinstance(x, dict))
    if isinstance(d, dict):
        return str(d.get('text', d))
    return block


def collect(L, i):
    """从 L[i] 起收集代码块内容，直到不在 JSON 字符串里的结束围栏。返回 (文本, 下一个下标, 是否正常结束)。"""
    buf = []
    in_str = False
    esc = False
    n = len(L)
    while i < n:
        line = L[i]
        if not in_str and line.rstrip() == FENCE:
            return NL.join(buf), i + 1, True
        buf.append(line)
        i += 1
        for ch in line:
            if esc:
                esc = False
            elif ch == '\\':
                esc = True
            elif ch == Q:
                in_str = not in_str
    return NL.join(buf), i, False


def parse(path):
    """解析一个轨道文件，返回模型调用、去重后的工具调用，以及工具结果。"""
    raw = open(path, encoding='utf-8', errors='replace').read()
    L = raw.split(NL)
    title = L[0].lstrip('#').strip() if L else os.path.basename(path)
    calls = []
    tools = []
    tmap = {}
    res = collections.defaultdict(list)
    st = {'cur': None, 'sec': None, 'dep': 0, 'fo': False, 'tc': None, 'tid': None,
          'blk': None, 'fu': ''}

    def close():
        cur = st['cur']
        if cur is None:
            return
        pick = None
        for b in reversed(cur['blocks']):
            if b['new']:
                pick = b
                break
        if pick is None and cur['blocks']:
            pick = cur['blocks'][-1]
        if pick:
            cur['text'] = pick['text']

    i = 0
    n = len(L)
    while i < n:
        line = L[i]
        s = line.strip()
        i += 1
        if line.startswith('<a id=' + Q + 'call-'):
            close()
            st['cur'] = {'n': len(calls) + 1, 'ts': '', 'fin': '', 'text': '', 'blocks': []}
            calls.append(st['cur'])
            st['sec'] = None
            st['dep'] = 0
            st['tc'] = None
            st['blk'] = None
            continue
        if st['cur'] is None:
            continue
        if line.startswith('Timestamp (UTC):'):
            p = line.split(BT)
            st['cur']['ts'] = p[1]
            st['cur']['fin'] = p[3]
            continue
        if line.startswith('### '):
            st['sec'] = s[4:]
            st['dep'] = 0
            st['tc'] = None
            if st['sec'] == 'assistant':
                st['blk'] = {'text': '', 'new': False, 'tools': 0}
                st['cur']['blocks'].append(st['blk'])
            continue
        if s.startswith('<details>'):
            st['dep'] += 1
            continue
        if s == '</details>':
            st['dep'] -= 1
            continue
        if (st['sec'] == 'user' and not st['fu'] and s.startswith(Q + 'text' + Q)
                and 'REDACTED' not in s):
            st['fu'] = s[len(Q + 'text' + Q):].lstrip(' :')[:700]
            continue
        if st['sec'] == 'assistant' and st['dep'] == 0 and st['blk'] is not None:
            if s.startswith(FENCE):
                st['fo'] = not st['fo']
                continue
            if line.startswith(MARKER):
                p = line[len(MARKER):].split(BT)
                nm = p[0]
                kid = p[2].strip().strip('()') if len(p) > 2 else ''
                isnew = not (kid and kid in tmap)
                if isnew:
                    tc = {'kid': kid, 'name': nm, 'call': st['cur']['n'],
                          'ts': st['cur']['ts'], 'args': ''}
                    st['blk']['tools'] += 1
                    st['blk']['new'] = True
                    tc['row'] = st['blk']['tools'] - 1
                    tmap[kid] = tc
                    tools.append(tc)
                else:
                    tc = tmap[kid]
                st['tc'] = tc
                ok = False
                while i < n:
                    l2 = L[i]
                    if l2.strip() == FENCE + 'json':
                        i += 1
                        ok = True
                        break
                    i += 1
                    if l2.startswith(MARKER) or l2.startswith('<a id='):
                        break
                if ok:
                    text, i, ok2 = collect(L, i)
                    if isnew and ok2:
                        tc['args'] = text
                continue
            if not st['fo'] and st['tc'] is None and s and not st['blk']['text']:
                st['blk']['text'] = s[:700]
                continue
        if st['sec'] == 'tool':
            if line.startswith('Tool call ID:'):
                st['tid'] = line.split(BT)[1]
                continue
            if s == FENCE + 'json' and st['tid']:
                text, i, _ok = collect(L, i)
                res[st['tid']].append(text)
                continue
    close()
    return {'title': title, 'calls': calls, 'tools': tools, 'res': res, 'firstuser': st['fu']}


def build(pass_dir, out_path):
    meta = {}
    mp = os.path.join(pass_dir, 'metadata.json')
    if os.path.isfile(mp):
        try:
            meta = json.load(open(mp, encoding='utf-8'))
        except Exception:
            meta = {}
    review = {}
    rp = os.path.join(pass_dir, 'review.json')
    if os.path.isfile(rp):
        try:
            review = json.load(open(rp, encoding='utf-8'))
        except Exception:
            review = {}

    defs = [('main', 'main.md', '主智能体')]
    sd = os.path.join(pass_dir, 'subagents')
    if os.path.isdir(sd):
        for f in sorted(os.listdir(sd)):
            m = re.match(r'subagent_(\d+)\.md$', f)
            if m:
                defs.append(('subagent', os.path.join('subagents', f), '子智能体 ' + str(int(m.group(1)))))
    od = os.path.join(pass_dir, 'other_tracks')
    if os.path.isdir(od):
        for f in sorted(os.listdir(od)):
            m = re.match(r'track_(\d+)\.md$', f)
            if m:
                defs.append(('other', os.path.join('other_tracks', f), '其他轨道 ' + str(int(m.group(1)))))

    parsed = []
    for kind, rel, lane_label in defs:
        p = os.path.join(pass_dir, rel)
        if os.path.isfile(p):
            d = parse(p)
            if d['tools']:
                parsed.append((kind, rel, lane_label, d))
    if not parsed:
        raise SystemExit('没有在 %s 里找到工具调用' % pass_dir)

    t0 = min(datetime.fromisoformat(p[3]['calls'][0]['ts']) for p in parsed)
    if parsed[0][0] == 'main':
        parsed[1:] = sorted(parsed[1:], key=lambda p: datetime.fromisoformat(p[3]['calls'][0]['ts']))

    tools = []
    tracks = []
    for k, (kind, rel, lane_label, d) in enumerate(parsed):
        say = {c['n']: flat(c['text'], 700) for c in d['calls']}
        idxs = []
        for seq, tc in enumerate(d['tools'], 1):
            t = (datetime.fromisoformat(tc['ts']) - t0).total_seconds()
            blocks = d['res'].get(tc['kid'], [])
            err = len(blocks) >= 2 and ('"is_error": true' in blocks[1])
            item = {
                'id': len(tools) + 1,
                'track': k,
                'seq': seq,
                'call': tc['call'],
                't': round(t, 1),
                'name': tc['name'],
                'brief': brief(tc['name'], tc['args']),
                'lab': label(tc['name'], tc['args'])[:34],
                'lab22': label(tc['name'], tc['args'], 22),
                'args': tc['args'][:3000] + ('\n…（参数过长，已截断）' if len(tc['args']) > 3000 else ''),
                'spawnDesc': agent_desc(tc['name'], tc['args']),
                'err': err,
                'errmsg': flat(result_text(blocks[0]), 400) if err and blocks else '',
                'say': say.get(tc['call'], ''),
                'row': tc['row'],
                'anchor': '#call-%05d' % tc['call'],
            }
            tools.append(item)
            idxs.append(item['id'])
        ts = [tools[i - 1]['t'] for i in idxs]
        waits = []
        for a, b in zip(ts, ts[1:]):
            if b - a > 120:
                waits.append({'from': a, 'to': b, 'dur': '%.1f 分钟' % ((b - a) / 60)})
        track = {
            'kind': kind,
            'label': lane_label,
            'title': d['title'],
            'file': rel.replace(os.sep, '/'),
            'prompt': d['firstuser'],
            'start': ts[0],
            'end': ts[-1],
            'modelCalls': len(d['calls']),
            'tools': idxs,
            'maxRow': max(tools[i - 1]['row'] for i in idxs),
            'waits': waits,
            'spawnTool': None,
        }
        tracks.append(track)

    # 子智能体与主智能体里派出它的那次 Agent 调用对应起来
    main_tools = tracks[0]['tools']
    for tr in tracks[1:]:
        title = re.sub(r'^Subagent:\s*', '', tr['title']).strip()
        best = None
        for i in main_tools:
            c = tools[i - 1]
            if c['name'] != 'Agent':
                continue
            desc = c.get('spawnDesc') or ''
            if not desc:
                try:
                    desc = str(json.loads(c['args']).get('description', '')).strip()
                except Exception:
                    continue
            if desc == title:
                best = c['id']
                break
            if best is None and (desc and (desc in title or title in desc)):
                best = c['id']
        tr['spawnTool'] = best

    counts = collections.Counter(t['name'] for t in tools)
    legend = [{'name': n, 'short': short(n), 'color': COLORS.get(n, '#9ca3af'), 'count': c}
              for n, c in counts.most_common()]
    per_track = []
    for tr in tracks:
        c = collections.Counter(tools[i - 1]['name'] for i in tr['tools'])
        per_track.append([{'name': n, 'count': c[n]} for n in counts])

    dur = meta.get('duration_seconds')
    span = max(tr['end'] for tr in tracks) + 60
    if isinstance(dur, (int, float)):
        span = max(span, dur)
    verdict = review.get('verdict') or (meta.get('automated_review') or {}).get('verdict')
    problem = meta.get('problem_id') or os.path.basename(os.path.dirname(pass_dir))
    run = {
        'problem': problem,
        'pass': os.path.basename(pass_dir),
        'verdict': VERDICT.get(verdict, verdict or '未知'),
        'duration': dur,
        'modelCalls': sum(tr['modelCalls'] for tr in tracks),
        'toolCalls': len(tools),
        'errors': sum(1 for t in tools if t['err']),
        'summary': review.get('summary', ''),
    }
    data = {'run': run, 'spanSec': int(span), 'tools': tools, 'tracks': tracks,
            'legend': legend, 'perTrack': per_track}
    return data


def text_chain(data, width=104, wait_sec=240):
    """文字版调用链：一个调用接一个调用，用箭头串起来。行首的 [分:秒] 是相对运行开始的时间。"""
    out = []
    tools = data['tools']
    for tr in data['tracks']:
        items = []
        last_t = None
        for i in tr['tools']:
            c = tools[i - 1]
            if last_t is not None and c['t'] - last_t > wait_sec:
                items.append((c['t'], '‖等待 %.1f 分钟‖' % ((c['t'] - last_t) / 60), True))
            last_t = c['t']
            items.append((c['t'], (c.get('lab22') or short(c['name'])) + (' ✗' if c['err'] else ''), False))
        out.append('【%s】%d 次工具调用' % (tr['label'], len(tr['tools'])))
        line = ''
        t_line = None
        cont = False

        def flush():
            if line:
                out.append('    [%02d:%02d] %s%s' % (t_line // 60, t_line % 60, '→ ' if cont else '', line))

        for t, text, is_wait in items:
            if is_wait:
                flush()
                out.append('             %s' % text)
                line = ''
                cont = False
                continue
            piece = text if not line else ' → ' + text
            if line and len(line) + len(piece) > width:
                flush()
                line = text
                t_line = t
                cont = True
            else:
                if not line:
                    t_line = t
                line += piece
        flush()
        out.append('')
    return NL.join(out)


HTML = r'''<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
body { margin:0; font:14px/1.5 system-ui, "Microsoft YaHei", "PingFang SC", sans-serif; color:#1f2937; background:#f8fafc; }
header { padding:16px 24px 12px; background:#fff; border-bottom:1px solid #e5e7eb; }
h1 { margin:0 0 6px; font-size:20px; }
.meta { color:#6b7280; font-size:13px; }
.meta b { color:#1f2937; font-weight:600; }
.tabs { display:flex; gap:8px; margin-top:14px; }
.tab { padding:6px 14px; border:1px solid #d1d5db; border-radius:999px; background:#fff; cursor:pointer; font-size:13px; color:#374151; }
.tab.on { background:#1f2937; color:#fff; border-color:#1f2937; }
main { padding:14px 24px 28px; }
.panel { background:#fff; border:1px solid #e5e7eb; border-radius:10px; padding:12px 14px; margin-bottom:14px; }
.legend { display:flex; flex-wrap:wrap; gap:8px 6px; align-items:center; }
.chip { display:inline-flex; align-items:center; gap:6px; padding:3px 10px; border:1px solid #e5e7eb; border-radius:999px; background:#fff; cursor:pointer; font-size:12.5px; user-select:none; }
.chip .dot { width:10px; height:10px; border-radius:50%; }
.chip .n { color:#6b7280; }
.chip.off { opacity:.4; text-decoration:line-through; }
.bars { margin-top:12px; display:grid; grid-template-columns:150px 1fr 190px; gap:6px 10px; align-items:center; font-size:12.5px; }
.bar { display:flex; height:14px; border-radius:4px; overflow:hidden; background:#f3f4f6; }
.bar i { display:block; height:100%; }
.zoom { margin-top:12px; display:flex; gap:6px; align-items:center; color:#6b7280; font-size:13px; }
.zbtn { padding:3px 10px; border:1px solid #d1d5db; border-radius:6px; background:#fff; cursor:pointer; font-size:12.5px; }
.zbtn.on { background:#1f2937; color:#fff; border-color:#1f2937; }
.tl-scroll { overflow-x:auto; border:1px solid #e5e7eb; border-radius:10px; background:#fff; }
.tl-inner { display:flex; align-items:flex-start; min-width:max-content; }
.tl-labels { position:sticky; left:0; z-index:3; background:#fff; border-right:1px solid #e5e7eb; flex:0 0 auto; }
.tl-labels .lab { display:flex; flex-direction:column; justify-content:center; padding:0 12px; border-bottom:1px solid #f3f4f6; }
.tl-labels .lab b { font-size:13.5px; }
.tl-labels .lab span { font-size:12px; color:#6b7280; }
svg text { font-family:inherit; }
.grid { stroke:#f3f4f6; }
.tick { font-size:11px; fill:#6b7280; text-anchor:middle; }
.lane { fill:#ffffff; stroke:#eef0f3; }
.band { fill:#f1f5f9; }
.wait { fill:#f9fafb; stroke:#e5e7eb; stroke-dasharray:3 3; }
.waitlab { font-size:11px; fill:#9ca3af; text-anchor:middle; }
.chain { fill:none; stroke:#cbd5e1; stroke-width:1.2; }
.pt { cursor:pointer; stroke:#fff; stroke-width:1.2; }
.pt:hover { stroke:#111; }
.pt.sel { stroke:#111; stroke-width:2.5; }
.err { fill:none; stroke:#dc2626; stroke-width:1.5; }
.link { fill:none; stroke:#94a3b8; stroke-width:1.2; stroke-dasharray:4 3; }
.dimmed { opacity:.12; }
.chainbox { background:#fff; border:1px solid #e5e7eb; border-radius:10px; padding:10px 12px 14px; margin-bottom:14px; overflow-x:auto; }
.chainbox h3 { margin:0 0 2px; font-size:15px; }
.chainbox .sub { color:#6b7280; font-size:12.5px; margin:0 0 4px; }
.node { cursor:pointer; }
.node:hover rect { stroke:#111; stroke-width:2; }
.node.sel rect { stroke:#111; stroke-width:2.5; }
.nlab { font-size:11px; fill:#111827; text-anchor:middle; }
.glab { font-size:9.5px; fill:#9ca3af; }
.glab.end { text-anchor:end; }
.arrow { fill:none; stroke:#cbd5e1; stroke-width:1.2; }
#tip { position:fixed; display:none; max-width:440px; background:#111827; color:#fff; padding:8px 10px; border-radius:8px; font-size:12.5px; line-height:1.45; pointer-events:none; z-index:20; box-shadow:0 4px 14px rgba(0,0,0,.25); }
#tip .t { font-weight:600; }
#tip .e { color:#fca5a5; }
#tip .m { color:#cbd5e1; }
#detail { background:#fff; border:1px solid #e5e7eb; border-radius:10px; padding:12px 14px; }
#detail h2 { font-size:15px; margin:0 0 8px; }
#detail .row { display:grid; grid-template-columns:130px 1fr; gap:8px 10px; font-size:13px; }
#detail .k { color:#6b7280; }
#detail pre { margin:0; white-space:pre-wrap; word-break:break-all; background:#f9fafb; border:1px solid #f3f4f6; border-radius:6px; padding:8px; font-size:12px; max-height:260px; overflow:auto; }
#detail .bad { color:#dc2626; }
.hint { color:#9ca3af; font-size:12.5px; margin:10px 0 0; }
.hidden { display:none; }
</style>
</head>
<body>
<header>
  <h1>__HEAD__</h1>
  <div class="meta">__META__</div>
  <div class="tabs">
    <button class="tab on" data-view="chain">文本链视图</button>
    <button class="tab" data-view="timeline">时间线视图</button>
  </div>
</header>
<main>
  <section class="panel">
    <div class="legend" id="legend"></div>
    <div class="bars" id="bars"></div>
    <div class="zoom" id="zoom">时间轴缩放：</div>
  </section>
  <section id="view-chain">
    <div id="chain"></div>
    <p class="hint">每个轨道一条链，箭头是调用顺序，每个框写着“工具名(关键参数)”。上方小字是模型调用序号，红框表示这次调用报错。悬停看完整参数，点击看详情。</p>
  </section>
  <section id="view-timeline" class="hidden">
    <div class="tl-scroll"><div class="tl-inner">
      <div class="tl-labels" id="labels"></div>
      <svg id="tl"></svg>
    </div></div>
    <p class="hint">每个轨道一条泳道，点之间按调用顺序连线；同一时刻上下排开的几个点是同一次模型调用里并行发出的。虚线表示子智能体的派出与返回。</p>
  </section>
  <section id="detail" style="margin-top:14px">
    <div style="color:#6b7280;font-size:13px">点击任意一个调用，这里会显示它的参数、返回的报错和智能体当时的说明。</div>
  </section>
</main>
<div id="tip"></div>
<script>
const DATA = __DATA__;
const TOOLS = DATA.tools, TRACKS = DATA.tracks, LEG = DATA.legend;
const byId = {}; TOOLS.forEach(t => { byId[t.id] = t; });
const color = {}, shortOf = {}; LEG.forEach(l => { color[l.name] = l.color; shortOf[l.name] = l.short; });
const off = {};
let scale = 1, selected = null;
const tip = document.getElementById('tip');
const esc = s => String(s == null ? '' : s).replace(/[&<>]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;'}[c]));
const fmt = t => { t = Math.round(t); return Math.floor(t / 60) + ' 分 ' + String(t % 60).padStart(2, '0') + ' 秒'; };
const MARK = '<defs><marker id="__ID__" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="#94a3b8"/></marker></defs>';

function layout() {
  const axisH = 34;
  let y = axisH;
  const top = [], h = [];
  TRACKS.forEach(tr => {
    const hh = Math.max(58, 26 + (tr.maxRow + 1) * 18 + 16);
    top.push(y); h.push(hh); y += hh;
  });
  return { axisH: axisH, top: top, h: h, H: y + 8 };
}

function renderTimeline() {
  const LY = layout();
  const L = 20, R = 50, S = scale, span = DATA.spanSec;
  const W = Math.ceil(L + span * S + R);
  const x = t => L + t * S;
  const py = c => LY.top[c.track] + 20 + c.row * 18;
  let s = '';
  const step = span > 7200 ? 1200 : span > 3600 ? 600 : span > 1500 ? 300 : 60;
  for (let t = 0; t <= span; t += step) {
    s += `<line class="grid" x1="${x(t)}" y1="${LY.axisH - 8}" x2="${x(t)}" y2="${LY.H}"/>`;
    s += `<text class="tick" x="${x(t)}" y="18">${t / 60} 分</text>`;
  }
  TRACKS.forEach((tr, k) => {
    if (tr.spawnTool == null) return;
    const a = byId[tr.spawnTool];
    if (!a) return;
    const ax = x(a.t), ay = py(a) + 8, sx = x(tr.start), sy = LY.top[k] + 4;
    s += `<path class="link" marker-end="url(#ar)" d="M ${ax} ${ay} C ${ax} ${ay + 60}, ${sx} ${sy - 60}, ${sx} ${sy}"/>`;
    const ex = x(tr.end);
    if (ex > sx) s += `<path class="link" marker-end="url(#ar)" d="M ${ex} ${LY.top[k]} L ${ex} ${LY.top[a.track] + LY.h[a.track] - 2}"/>`;
  });
  TRACKS.forEach((tr, k) => {
    const y0 = LY.top[k], hh = LY.h[k];
    s += `<rect class="lane" x="${L}" y="${y0}" width="${span * S}" height="${hh}"/>`;
    if (k > 0) s += `<rect class="band" x="${x(tr.start)}" y="${y0}" width="${(tr.end - tr.start) * S}" height="${hh}"/>`;
    tr.waits.forEach(w => {
      const x1 = x(w.from), x2 = x(w.to);
      s += `<rect class="wait" x="${x1}" y="${y0 + 4}" width="${x2 - x1}" height="${hh - 8}" rx="6"/>`;
      if (x2 - x1 > 110) s += `<text class="waitlab" x="${(x1 + x2) / 2}" y="${y0 + hh / 2 + 4}">等待 ${esc(w.dur)}</text>`;
    });
    s += `<polyline class="chain" points="${tr.tools.map(id => x(byId[id].t) + ',' + py(byId[id])).join(' ')}"/>`;
    tr.tools.forEach(id => {
      const c = byId[id], cx = x(c.t), cy = py(c);
      const dim = off[c.name] ? ' dimmed' : '';
      s += `<circle class="pt${c.id === selected ? ' sel' : ''}${dim}" data-id="${c.id}" cx="${cx}" cy="${cy}" r="6" fill="${color[c.name] || '#9ca3af'}"/>`;
      if (c.err) s += `<circle class="err${dim}" pointer-events="none" cx="${cx}" cy="${cy}" r="9.5"/>`;
    });
  });
  const svg = document.getElementById('tl');
  svg.setAttribute('width', W); svg.setAttribute('height', LY.H);
  svg.setAttribute('viewBox', `0 0 ${W} ${LY.H}`);
  svg.innerHTML = MARK.replace('__ID__', 'ar') + s;
  const lab = document.getElementById('labels');
  lab.style.height = LY.H + 'px';
  lab.innerHTML = `<div style="height:${LY.axisH}px"></div>` + TRACKS.map((tr, k) =>
    `<div class="lab" style="height:${LY.h[k]}px"><b>${esc(tr.label)}</b><span>${tr.tools.length} 次工具调用 · ${fmt(tr.start)} – ${fmt(tr.end)}</span></div>`).join('');
}

function renderChain() {
  const NH = 24, GAP = 20, GGAP = 26, ROWH = 54, MARG = 34;
  const box = document.getElementById('chain');
  const MAXW = Math.max(860, Math.min(1700, (box.clientWidth || 1200) - MARG - 4));
  const wid = c => Math.max(58, Math.ceil(20 + String(c.lab).length * 6.3));
  box.innerHTML = TRACKS.map((tr, k) => {
    const groups = [];
    let g = null;
    tr.tools.forEach(id => {
      const c = byId[id];
      if (!g || c.call !== g.call) { g = { call: c.call, tools: [] }; groups.push(g); }
      g.tools.push(c);
    });
    const rows = [[]];
    let rw = 0;
    groups.forEach(g => {
      g.w = g.tools.reduce((a, c) => a + wid(c), 0) + (g.tools.length - 1) * GAP;
      if (rw > 0 && rw + g.w > MAXW) { rows.push([]); rw = 0; }
      g.x0 = rw;
      rows[rows.length - 1].push(g);
      rw += g.w + GGAP;
    });
    let s = '';
    let prev = null;
    rows.forEach((row, r) => {
      const y = r * ROWH + 18, dir = r % 2 === 0 ? 1 : -1, yc = y + NH / 2;
      row.forEach(g => {
        const left = dir === 1 ? g.x0 : MAXW - g.x0 - g.w;
        const first = g.tools[0];
        const gap = prev ? first.t - prev.t : 0;
        const lab = '调用 ' + g.call + (gap > 120 ? '（等待了 ' + (gap / 60).toFixed(1) + ' 分钟后）' : '');
        s += `<text class="glab${dir === 1 ? '' : ' end'}" x="${dir === 1 ? left : left + g.w}" y="${y - 5}">${esc(lab)}</text>`;
        let ox = 0;
        g.tools.forEach(c => {
          const w = wid(c);
          const nx = dir === 1 ? left + ox : left + g.w - ox - w;
          ox += w + GAP;
          c._x = nx; c._w = w; c._y = y;
          const dim = off[c.name] ? ' dimmed' : '';
          const col = color[c.name] || '#9ca3af';
          s += `<g class="node${c.id === selected ? ' sel' : ''}${dim}" data-id="${c.id}"><rect x="${nx}" y="${y}" width="${w}" height="${NH}" rx="12" fill="${col}" fill-opacity="${c.err ? '0.1' : '0.16'}" stroke="${c.err ? '#dc2626' : col}"/>` +
               `<text class="nlab" x="${nx + w / 2}" y="${y + 16}">${esc(c.lab)}${c.err ? ' ✗' : ''}</text></g>`;
          if (prev && prev._row === r) {
            const x1 = dir === 1 ? prev._x + prev._w : prev._x, x2 = dir === 1 ? nx : nx + w;
            s += `<line class="arrow" x1="${x1}" y1="${yc}" x2="${x2}" y2="${yc}" marker-end="url(#arc${k})"/>`;
          } else if (prev) {
            const x1 = prev._x + prev._w, x2 = nx + w;
            s += `<path class="arrow" marker-end="url(#arc${k})" d="M ${x1} ${prev._y + NH / 2} H ${MAXW + 14} V ${yc} H ${x2}"/>`;
          }
          c._row = r;
          prev = c;
        });
      });
    });
    const H = rows.length * ROWH + 8;
    return `<div class="chainbox"><h3>${esc(tr.label)}</h3>` +
      `<div class="sub">${tr.tools.length} 次工具调用 · ${fmt(tr.start)} – ${fmt(tr.end)}${tr.spawnTool ? ' · 由主智能体的第 ' + byId[tr.spawnTool].seq + ' 次调用派出' : ''}</div>` +
      `<svg width="${MAXW + MARG}" height="${H}" viewBox="0 0 ${MAXW + MARG} ${H}">${MARK.replace('__ID__', 'arc' + k)}${s}</svg></div>`;
  }).join('');
}

function renderLegend() {
  document.getElementById('legend').innerHTML = LEG.map(l =>
    `<span class="chip${off[l.name] ? ' off' : ''}" data-name="${esc(l.name)}" title="${esc(l.name)}"><span class="dot" style="background:${l.color}"></span>${esc(l.short)} <span class="n">${l.count}</span></span>`).join('');
  document.getElementById('bars').innerHTML = TRACKS.map((tr, k) =>
    `<div>${esc(tr.label)}</div><div class="bar">${DATA.perTrack[k].filter(s => s.count).map(s =>
      `<i style="width:${(s.count / tr.tools.length * 100).toFixed(2)}%;background:${color[s.name]}" title="${esc(s.name)}: ${s.count}"></i>`).join('')}</div>` +
    `<div style="color:#6b7280">${tr.tools.length} 次调用，报错 ${tr.tools.filter(id => byId[id].err).length} 次</div>`).join('');
  const z = document.getElementById('zoom');
  z.querySelectorAll('.zbtn').forEach(b => b.remove());
  [0.5, 1, 2, 4].forEach(v => {
    const b = document.createElement('button');
    b.className = 'zbtn' + (v === scale ? ' on' : '');
    b.textContent = v + '×';
    b.onclick = () => { scale = v; renderTimeline(); renderLegend(); };
    z.appendChild(b);
  });
}

function showDetail(c) {
  const tr = TRACKS[c.track];
  document.getElementById('detail').innerHTML =
    `<h2>第 ${c.seq} 次调用 · ${esc(c.name)}${c.err ? ' <span class="bad">（报错）</span>' : ''}</h2>` +
    `<div class="row"><div class="k">轨道</div><div>${esc(tr.label)}</div>` +
    `<div class="k">时间</div><div>${fmt(c.t)}（第 ${c.call} 次模型调用）</div>` +
    `<div class="k">参数</div><pre>${esc(c.args)}</pre>` +
    (c.err ? `<div class="k">报错信息</div><pre class="bad">${esc(c.errmsg)}</pre>` : '') +
    (c.say ? `<div class="k">智能体当时的说明</div><div>${esc(c.say)}</div>` : '') +
    `<div class="k">源文件</div><div>${esc(tr.file)}${c.anchor}</div></div>`;
}

function tipHtml(c) {
  return `<div class="t">第 ${c.seq} 次 · ${esc(c.name)} <span class="m">· ${esc(TRACKS[c.track].label)} · ${fmt(c.t)}</span></div>` +
    (c.brief ? `<div>${esc(c.brief)}</div>` : '') +
    `<div class="m">第 ${c.call} 次模型调用${c.err ? ' · <span class="e">报错</span>' : ''} · 点击查看详情</div>`;
}

document.addEventListener('mouseover', e => {
  const el = e.target.closest('[data-id]');
  if (!el) return;
  tip.innerHTML = tipHtml(byId[el.dataset.id]);
  tip.style.display = 'block';
});
document.addEventListener('mousemove', e => {
  if (tip.style.display !== 'block') return;
  const w = tip.offsetWidth, h = tip.offsetHeight;
  let x = e.clientX + 14, y = e.clientY + 16;
  if (x + w > window.innerWidth - 8) x = e.clientX - w - 14;
  if (y + h > window.innerHeight - 8) y = e.clientY - h - 16;
  tip.style.left = Math.max(4, x) + 'px';
  tip.style.top = Math.max(4, y) + 'px';
});
document.addEventListener('mouseout', e => {
  if (e.target.closest && e.target.closest('[data-id]')) tip.style.display = 'none';
});
document.addEventListener('click', e => {
  const el = e.target.closest('[data-id]');
  if (!el) return;
  selected = +el.dataset.id;
  showDetail(byId[selected]);
  renderTimeline(); renderChain();
});
document.getElementById('legend').addEventListener('click', e => {
  const chip = e.target.closest('.chip');
  if (!chip) return;
  const n = chip.dataset.name;
  off[n] = !off[n];
  renderLegend(); renderTimeline(); renderChain();
});
document.querySelectorAll('.tab').forEach(b => {
  b.onclick = () => {
    document.querySelectorAll('.tab').forEach(x => x.classList.toggle('on', x === b));
    const tl = b.dataset.view === 'timeline';
    document.getElementById('view-timeline').classList.toggle('hidden', !tl);
    document.getElementById('view-chain').classList.toggle('hidden', tl);
    if (!tl) renderChain();
  };
});
addEventListener('resize', () => renderChain());

renderLegend();
renderTimeline();
renderChain();
</script>
</body>
</html>
'''


def main():
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass
    pass_dir, out_path = sys.argv[1], sys.argv[2]
    data = build(pass_dir, out_path)
    js = (json.dumps(data, ensure_ascii=False, separators=(',', ':'))
          .replace('<', '\\u003c').replace('\u2028', '\\u2028').replace('\u2029', '\\u2029'))
    run = data['run']
    dur = '%.1f 分钟' % (run['duration'] / 60) if isinstance(run['duration'], (int, float)) else '未知'
    page = (HTML
            .replace('__TITLE__', '%s %s 工具调用链' % (run['problem'], run['pass']))
            .replace('__HEAD__', '%s · %s 的工具调用链' % (run['problem'], run['pass']))
            .replace('__META__', '评审结果 <b>%s</b> · 总耗时 <b>%s</b> · 模型调用 <b>%d</b> 次 · 工具调用 <b>%d</b> 次（报错 %d 次）%s' % (
                run['verdict'], dur, run['modelCalls'], run['toolCalls'], run['errors'],
                (' · ' + run['summary']) if run['summary'] else ''))
            .replace('__DATA__', js))
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    open(out_path, 'w', encoding='utf-8').write(page)
    txt_path = os.path.splitext(out_path)[0] + '.txt'
    head = '%s %s 文字版工具调用链（%d 次调用，✗ 表示报错）%s%s' % (
        run['problem'], run['pass'], run['toolCalls'], NL, NL)
    open(txt_path, 'w', encoding='utf-8').write(head + text_chain(data))
    print('已生成 %s（%.0f KB）和 %s' % (out_path, len(page.encode('utf-8')) / 1024, txt_path))
    print('轨道：%s' % '；'.join('%s %d 次' % (t['label'], len(t['tools'])) for t in data['tracks']))
    print('派出关系：%s' % '；'.join('%s ← 调用 #%s' % (t['label'], t['spawnTool']) for t in data['tracks'][1:]))
    if '--text' in sys.argv:
        print(NL + text_chain(data))


if __name__ == '__main__':
    main()
