"""Replay the pinned, publicly shipped Bestdori optimizer in an isolated Node process.

This predicts Bestdori's score model, not a live score. Team/power are explicit
user inputs. No device access or automatic plan activation occurs here.
"""
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import urllib.request

UNIT = 'bestdori_frame_60'
SEMANTICS = 'bestdori-83867b14-v1'
OFFICIAL_URL = 'https://bestdori.com/tool/songoptimizer'
SOURCES = {
    'ToolSongOptimizer.83867b14.js': ('https://bestdori.com/js/ToolSongOptimizer.83867b14.js', 'be85084f86d42d81ff0a2d1f521570769c2772a1f1338ed0cf51516a1b99ad3b'),
    'app.d390adb1.js': ('https://bestdori.com/js/app.d390adb1.js', 'ac84605d7889e53c0144ab7c41e379c174b94b8dc31edae07f3483b8a0610778'),
    'skills-all.10.json': ('https://bestdori.com/api/skills/all.10.json', '6a9c4ed3f35b8a6d9ee9cad6d7ba01f0c6d2179c191a985d46c0601a5b79157c'),
    'cards-all.5.json': ('https://bestdori.com/api/cards/all.5.json', '788b9134193d01d15d7f8f5de6ad6063755299a26f1516dd490c8aae195d6098'),
    'characters-all.2.json': ('https://bestdori.com/api/characters/all.2.json', '93d45c3aa51379c8d6d5a1b3e3104f8474a1c0d275cc263218039c92d4bde33f'),
}
# Internal index -> visible team slot. The leader is visible slot 3.
INTERNAL_SLOTS = (3, 2, 4, 1, 5)


def _asset(cache, name, url, expected=None, download=True):
    path = Path(cache) / name
    if not path.exists() and name in SOURCES and SOURCES[name] == (url, expected):
        from runtime_paths import RESOURCE_ROOT
        bundled = RESOURCE_ROOT / 'optimizer' / name
        if bundled.is_file():
            path = bundled
    if not path.exists():
        if not download:
            raise FileNotFoundError(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        req = urllib.request.Request(url, headers={'User-Agent': 'IndependentOptimizer/1.0'})
        try:
            with urllib.request.urlopen(req, timeout=40) as response:
                data = response.read(15_000_001)
        except Exception:
            # Windows system curl can use the machine's working TLS/proxy setup.
            curl = shutil.which('curl.exe') or shutil.which('curl')
            if not curl:
                raise
            with tempfile.TemporaryDirectory(prefix='bd-download-', dir=str(path.parent)) as directory:
                target = Path(directory) / 'asset'
                subprocess.run([curl, '--fail', '--location', '--proto', '=https', '--max-time', '40', '--max-filesize', '15000000', '--silent', '--show-error', '--output', str(target), url], check=True, capture_output=True, timeout=45, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                with target.open('rb') as stream:
                    data = stream.read(15_000_001)
        if len(data) > 15_000_000:
            raise ValueError('Official asset exceeds size limit')
        if expected and hashlib.sha256(data).hexdigest() != expected:
            raise ValueError('Official asset changed; review the new version before using it')
        fd, temporary = tempfile.mkstemp(prefix=path.name + '.', suffix='.part', dir=str(path.parent))
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(data)
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
    with path.open('rb') as stream:
        data = stream.read(15_000_001)
    if len(data) > 15_000_000:
        raise ValueError('Cached official asset exceeds size limit')
    digest = hashlib.sha256(data).hexdigest()
    if expected and digest != expected:
        raise ValueError('Cached official source hash mismatch: ' + name)
    return data, {'url': url, 'sha256': digest}


def _node(path=None):
    from runtime_paths import APP_ROOT
    candidates = [path, APP_ROOT / 'vendor/node/node.exe', shutil.which('node')]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return str(candidate)
    raise RuntimeError('需要 Node.js 18 或以上版本才能运行官网公开算法')


def _run(payload, cache_dir, node_path=None, timeout=120, download=True):
    sources, provenance = {}, {}
    for name, (url, digest) in SOURCES.items():
        data, provenance[name] = _asset(cache_dir, name, url, digest, download)
        sources[name] = data.decode('utf-8')
    text = sources['ToolSongOptimizer.83867b14.js']
    core = text[text.index('function c(t,e){'):text.index('var O=i("2f62")')]
    app = sources['app.d390adb1.js']
    start = app.index('function ut(t){return t<20?')
    combo = app[start:app.index('}', start) + 1]
    # Only the hash-verified pure scoring functions execute, without Vue/network.
    script = '''const fs=require('fs');const vm=require('vm');
const input=JSON.parse(fs.readFileSync(0,'utf8'));
const ctx={s:{a:(o,k,v)=>(o[k]=v,o)},l:{a:Array.from},r:{}};
vm.createContext(ctx);vm.runInContext(input.combo+';r.u=ut;'+input.core,ctx);
const q=input.payload;const events=ctx.b(q.chart);
if(q.mode==='flatten'){process.stdout.write(JSON.stringify(events));process.exit(0)}
if(events.filter(x=>x.skill).length!==6)throw Error('Official optimizer requires six skill activations');
const skills=input.skills;const ids=q.skill_ids,levels=q.skill_levels;
if(q.mode==='fixed_orders'){
  const scores={};
  function visit(order,remaining){
    if(remaining.length){
      for(const slot of remaining)visit([...order,slot],remaining.filter(i=>i!==slot));
      return;
    }
    const seq=[...order,0];
    const result=ctx.k(q.server,skills,seq.map(i=>ids[i]),seq.map(i=>levels[i]),events,q.song_level,q.offsets,q.total_power,q.unification);
    scores[seq.map(i=>q.visible_slots[i]).join('>')]=result.score;
  }
  visit([],[0,1,2,3,4]);
  process.stdout.write(JSON.stringify(scores));process.exit(0);
}
const order=q.order||[0,1,2,3,4];const activation=order.concat([0]);
const baseline=ctx.k(q.server,skills,activation.map(x=>ids[x]),activation.map(x=>levels[x]),events,q.song_level,{},q.total_power,q.unification);
const ranges={};for(const type of Object.keys(ctx.h))ranges[type]=(q.ap_only?ctx.h[type][0]:ctx.h[type][ctx.h[type].length-1]).slice();
const restrict=(base,bound)=>{const lo=Math.max(base[0],bound[0]),hi=Math.min(base[1],bound[1]);if(lo>0||hi<0)throw Error('Search range must include zero');return [lo,hi]};
if(q.ranges)for(const [type,range] of Object.entries(q.ranges))ranges[type]=restrict(ranges[type],range);
for(const [index,bound] of Object.entries(q.restrictions)){if(!events[Number(index)])throw Error('Note index exceeds chart');q.restrictions[index]=restrict(ranges[events[index].type],bound)}
const best=ctx.S(q.server,skills,ids,levels,events,q.song_level,q.total_power,q.unification,q.order,ranges,q.step,q.restrictions);
if(!Number.isFinite(best.score))throw Error('No valid optimization result');
const seq=best.skillOrder;const scored=ctx.k(q.server,skills,seq.map(x=>ids[x]),seq.map(x=>levels[x]),events,q.song_level,best.optimization,q.total_power,q.unification);
const sameOrderBaseline=ctx.k(q.server,skills,seq.map(x=>ids[x]),seq.map(x=>levels[x]),events,q.song_level,{},q.total_power,q.unification);
process.stdout.write(JSON.stringify({best,baseline_score:sameOrderBaseline.score,notes:events.length,judgements:scored.hitInfos.map(x=>x.judgement),skills:scored.skills}));'''
    packet = {'core': core, 'combo': combo, 'payload': payload,
              'skills': json.loads(sources['skills-all.10.json'])}
    node_env={key:value for key,value in os.environ.items() if key.upper() not in ('NODE_OPTIONS','NODE_PATH')}
    result = subprocess.run([_node(node_path), '-e', script], input=json.dumps(packet), text=True,
                            encoding='utf-8', capture_output=True, timeout=timeout,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),env=node_env)
    if result.returncode:
        raise RuntimeError('官网算法计算失败: ' + result.stderr[-2000:])
    return json.loads(result.stdout), provenance


def flatten_chart(chart, cache_dir, node_path=None, download=True):
    """Return official b() hit events, in exact official index order (list index+1)."""
    return _run({'mode': 'flatten', 'chart': chart}, cache_dir, node_path, download=download)[0]


def calculate(request, cache_dir, node_path=None, timeout=120, download=True, *, fixed_offsets=None):
    """Calculate an importable result; caller must check_plan before enabling.

    request: song_id, difficulty, song_level, server (JP/EN/TW/CN/KR or0..4),
    team=[{card_id,skill_level},...] in visible left-to-right order, total_power,
    optional skill_order_slots (five-slot permutation; None searches all120),
    ap_only=True, step=.5, restrictions={1-based index:[min,max] BD frames},
    ranges={official hit type:[min,max]}, unification={bandId,type}, chart.
    Explicit total power already includes the user's actual area/event bonuses.
    chart is required: pass the caller-verified local chart; this function never
    downloads an unpinned chart when that local input is absent.
    """
    q = dict(request)
    if q.get('chart') is None:raise ValueError('必须传入已核验的本地谱面；优化器不会临时下载未绑定哈希的谱面')
    song = int(q['song_id']); difficulty = str(q['difficulty']).lower()
    if song <= 0 or difficulty not in ('easy', 'normal', 'hard', 'expert', 'special'):
        raise ValueError('Invalid song identity')
    level = int(q['song_level'])
    power = int(q['total_power'])
    if not 1 <= level <= 50 or not 1 <= power <= 10_000_000:
        raise ValueError('请填写真实难度等级和综合力')
    server = q.get('server', 'CN')
    if isinstance(server, str):
        server = ['JP', 'EN', 'TW', 'CN', 'KR'].index(server.upper())
    if server not in range(5):
        raise ValueError('Invalid server')
    step = float(q.get('step', .5))
    if step not in (.5, 1):
        raise ValueError('官网步长仅支持0.5或1 BD帧')
    cards_data, cards_prov = _asset(cache_dir, 'cards-all.5.json', *SOURCES['cards-all.5.json'], download)
    skills_data, _ = _asset(cache_dir, 'skills-all.10.json', *SOURCES['skills-all.10.json'], download)
    cards, skills = json.loads(cards_data), json.loads(skills_data)
    team = q['team']
    if len(team) != 5:
        raise ValueError('必须选择五张实际卡牌（按队伍从左到右）')
    ids, levels, characters = [], [], []
    for slot in INTERNAL_SLOTS:
        item = team[slot - 1]
        card = cards[str(int(item['card_id']))]
        sid = card['skillId']; skill = skills[str(sid)]
        skill_level = int(item['skill_level'])
        if not 1 <= skill_level <= len(skill['duration']):
            raise ValueError('技能等级超出卡牌范围')
        release = card.get('releasedAt', [])
        if server >= len(release) or not release[server]:
            raise ValueError('所选服务器没有该卡牌的公开发行数据')
        ids.append(sid); levels.append(skill_level - 1); characters.append(card['characterId'])
    if len(set(characters)) != 5:
        raise ValueError('队伍不可包含同一角色的多张卡')
    character_data, _ = _asset(cache_dir, 'characters-all.2.json', *SOURCES['characters-all.2.json'], download)
    character_map = json.loads(character_data)
    bands = {character_map[str(c)]['bandId'] for c in characters}
    attributes = {cards[str(int(item['card_id']))]['attribute'] for item in team}
    unification = {'bandId': next(iter(bands)) if len(bands) == 1 else None,
                   'type': next(iter(attributes)) if len(attributes) == 1 else None}
    if 'unification' in q and q['unification'] != unification:
        raise ValueError('统一条件与所选真实卡牌不符')
    order = q.get('skill_order_slots')
    if order is not None:
        if sorted(order) != [1, 2, 3, 4, 5]:
            raise ValueError('技能顺序必须为1到5各一次；第六次固定队长（中间第3位）')
        order = [INTERNAL_SLOTS.index(slot) for slot in order]
    chart = q.get('chart')
    chart_prov = None
    chart_prov = {'source': 'caller supplied chart', 'sha256': hashlib.sha256(json.dumps(chart, sort_keys=True).encode()).hexdigest()}
    restrictions = {}
    for key, bounds in q.get('restrictions', {}).items():
        if int(key) < 1:
            raise ValueError('判定编号从1开始')
        restrictions[str(int(key)-1)] = _bounds(bounds)
    ranges = {key: _bounds(value) for key, value in q.get('ranges', {}).items()}
    allowed = ('tap','flick','directionalFlick','longStart','longEnd','longFlick','slideStart','slideTick','slideEnd','slideFlick')
    if any(key not in allowed for key in ranges):
        raise ValueError('Unknown hit type')
    payload = dict(mode='calculate', chart=chart, server=server, song_level=level,
                   total_power=power, skill_ids=ids, skill_levels=levels, order=order,
                   unification=unification,
                   ap_only=bool(q.get('ap_only', True)), step=step, restrictions=restrictions, ranges=ranges)
    if fixed_offsets is not None:
        payload.update(mode='fixed_orders', offsets={str(index-1):frames for index,frames in fixed_offsets},
                       visible_slots=INTERNAL_SLOTS)
        return _run(payload, cache_dir, node_path, timeout, download)[0]
    result, provenance = _run(payload, cache_dir, node_path, timeout, download)
    if any(int(key) >= result['notes'] for key in restrictions):
        raise ValueError('判定编号超出本曲范围')
    best = result['best']
    return dict(song_id=song, difficulty=difficulty, song_level=level, unit=UNIT,
                semantics=SEMANTICS, offsets=[{'index': int(i)+1, 'offset_frames': value} for i, value in sorted(best['optimization'].items(), key=lambda x:int(x[0]))],
                optimization={str(int(i)+1): value for i,value in best['optimization'].items()},
                score=best['score'], baseline_score=result['baseline_score'], expected_notes=result['notes'],
                skill_order_slots=[INTERNAL_SLOTS[i] for i in best['skillOrder']],
                total_power=power, team=team, server=server, step=step, ap_only=payload['ap_only'],
                power=power, unification=unification, predicted_judgement_counts={str(j):result['judgements'].count(j) for j in range(5)},
                provenance=dict(assets=provenance, chart=chart_prov, algorithm='official public JavaScript local replay', tool_url=OFFICIAL_URL),
                limitations=['预测分数遵循固定版本官网模型；不是实际游戏成绩', '判定窗口限制不保证实际AP；设备延迟与滑轨约束需执行前预检', '服务器/队伍/综合力与技能顺序必须符合实际演出'])


def _bounds(value):
    if len(value) != 2:
        raise ValueError('偏移范围须为两个BD帧数')
    lo, hi = map(float, value)
    if not all(math.isfinite(v) and abs(v) <= 30 for v in (lo, hi)) or lo > hi:
        raise ValueError('Invalid offset bounds')
    return [lo, hi]


def card_catalog(cache_dir, download=True):
    """Public card labels for search; no account/team data is read."""
    data, _ = _asset(cache_dir, 'cards-all.5.json', *SOURCES['cards-all.5.json'], download)
    chars, _ = _asset(cache_dir, 'characters-all.2.json', *SOURCES['characters-all.2.json'], download)
    characters = json.loads(chars)
    result = []
    for key, card in json.loads(data).items():
        names = characters[str(card['characterId'])]['characterName']
        prefixes = card.get('prefix', [])
        label = '#%s %s / %s ★%s %s' % (key, names[3] or names[0], (prefixes[3] or prefixes[0]) if prefixes else '', card['rarity'], card['attribute'])
        result.append(dict(card_id=int(key), label=label, search=' '.join(str(x) for x in names + prefixes if x), **card))
    return result
