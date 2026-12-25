"""
modules/trader.py — режим TRADING v2 (автономные сундуки + память).

Спавн/респавн днём -> DAY_POINT -> задачи.
Утро -> обход сундуков ПО ПАМЯТИ (сначала известные ресурсные) -> ресурс ->
жители -> изумруды -> сундук (авто-запоминание). Новые сундуки находит сам.
Ночь -> кровать (авто-поиск) или закапывается через shelter.
"""
import time
import math
from modules import shelter
from knowledge import knowledge

MAX_RESOURCES = 5
_s = {}


def reset():
    global _s
    _s = {
        'state': 'START', 'fresh_spawn': True,
        'queue': [], 'visited_today': set(), 'current': None, 'phase': None,
        'taken_here': 0, 'chest_cd': 0,
        'villager_id': None, 'villager_tried': set(), 'villager_attempts': 0, 'trade_sent': False,
        'deposit_target': None,
        'sleeping': False, 'sleep_cd': 0, 'wake_cd': 0, 'bed_tries': 0, 'bed_blacklist': set(),
        'last_cycle_day': -1, 'recent_farm': {}, 'tasks_idx': 0,
    }


reset()


# ---------- геометрия / ключи ----------
def _dist(a, b):
    return math.sqrt((a['x'] - b['x']) ** 2 + (a['y'] - b['y']) ** 2 + (a['z'] - b['z']) ** 2)


def _key(p):
    return (math.floor(p['x']), math.floor(p['y']), math.floor(p['z']))


def _ks(p):
    return '%d,%d,%d' % _key(p)


def _kp(k):
    x, y, z = (int(v) for v in k.split(','))
    return {'x': x, 'y': y, 'z': z}


def _pt(t):
    return {'x': t[0], 'y': t[1], 'z': t[2]}


def _cfg(ctx, name, default=None):
    return (ctx['config'] or {}).get(name, default)


def _resources(ctx):
    return list((_cfg(ctx, 'RESOURCES') or [])[:MAX_RESOURCES])


def _carried(ctx):
    for r in _resources(ctx):
        if ctx['inventory'].get(r, 0) > 0:
            return r
    return None


def _is_night(t):
    return 12542 <= t <= 23459


def _mem(ctx):
    return ctx['memory'] if ctx.get('memory') is not None else {}


def _chest_map(ctx):
    m = _mem(ctx)
    if 'chest_map' not in m:
        m['chest_map'] = {}
    return m['chest_map']


def _state(ctx):
    d = ctx['data']
    return {'pos': ctx['pos'], 'inventory': ctx['inventory'], 'time': ctx['time'],
            'health': d.get('health', 20), 'food': d.get('food', 20),
            'entities': d.get('entities', []), 'equipped': d.get('equipped_item'),
            'world_map': ctx['world_map']}


def _has_untried_villagers(ctx):
    r = _cfg(ctx, 'VILLAGER_RADIUS', 32)
    pos = ctx['pos']
    return any(e.get('name') == 'villager' and e.get('id') not in _s['villager_tried']
               and _dist(pos, e['pos']) <= r for e in ctx['data'].get('entities', []))


# ---------- память сундуков ----------
def _discover(ctx):
    cm = _chest_map(ctx)
    changed = False
    for c in ctx['data'].get('chests') or []:
        k = _ks(c)
        if k not in cm:
            cm[k] = {'items': {}, 'seen': 0, 'fresh': True}
            changed = True
    if changed:
        ctx['save_memory']()


def _record_chest(ctx, k, items):
    cm = _chest_map(ctx)
    e = cm.get(k) or {}
    e['fresh'] = False
    e['seen'] = time.time()
    if items is not None:
        e['items'] = dict(items)
    cm[k] = e
    ctx['save_memory']()


def _build_queue(ctx, pos):
    cm = _chest_map(ctx)
    res = _resources(ctx)
    limit = _cfg(ctx, 'CHEST_RADIUS', 32) * 2
    known, fresh = [], []
    for k, v in cm.items():
        d = _dist(pos, _kp(k))
        if d > limit:
            continue
        if v.get('fresh'):
            fresh.append((d, k))
        elif any(v.get('items', {}).get(r, 0) > 0 for r in res):
            known.append((d, k))
    known.sort()
    fresh.sort()
    return [k for _, k in known] + [k for _, k in fresh]


def _nearest_fresh(ctx, pos):
    cm = _chest_map(ctx)
    r = _cfg(ctx, 'CHEST_RADIUS', 32)
    best, bd = None, 1e9
    for k, v in cm.items():
        if not v.get('fresh') or _key(_kp(k)) in _s['visited_today']:
            continue
        d = _dist(pos, _kp(k))
        if d <= r and d < bd:
            bd, best = d, k
    return best


def _finish_chest(ctx):
    if _s['current']:
        _s['visited_today'].add(_key(_kp(_s['current'])))
    _s['current'] = None
    _s['phase'] = None


def _open_chest(ctx, target, reason):
    now = time.time()
    if now - _s['chest_cd'] < 5:
        return {'action': 'WAIT', 'ms': 700, 'reason': 'CHEST_COOLDOWN'}
    _s['chest_cd'] = now
    return {'action': 'CHEST_OPEN', 'x': target['x'], 'y': target['y'], 'z': target['z'], 'reason': reason}


def _after_trade(ctx):
    if ctx['inventory'].get('emerald', 0) > 0:
        return 'DEPOSIT_EMERALDS'
    if _carried(ctx) and _has_untried_villagers(ctx):
        return 'FIND_VILLAGER'
    if _s['queue'] or _s['current'] or _nearest_fresh(ctx, ctx['pos']):
        return 'CHEST_SCAN'
    return 'CYCLE_DONE'


def _start_morning(ctx, day):
    _discover(ctx)
    _s['last_cycle_day'] = day
    _s['fresh_spawn'] = False
    _s['queue'] = _build_queue(ctx, ctx['pos'])[:_cfg(ctx, 'MAX_CHESTS', 60)]
    _s['visited_today'] = set()
    _s['current'] = None
    _s['phase'] = None
    _s['taken_here'] = 0
    _s['villager_tried'] = set()
    _s['villager_id'] = None
    _s['trade_sent'] = False
    _s['deposit_target'] = None
    _s['bed_blacklist'] = set()
    _s['bed_tries'] = 0
    _s['state'] = 'CHEST_SCAN'


# ---------- ночь: кровать или нора ----------
def _find_bed(ctx, pos):
    bed = _cfg(ctx, 'BED')
    if bed and _key(bed) not in _s['bed_blacklist']:
        return bed
    beds = [b for b in (ctx['data'].get('beds') or []) if _key(b) not in _s['bed_blacklist']]
    return min(beds, key=lambda b: _dist(pos, b)) if beds else None


def _night_flow(ctx, pos, t):
    data = ctx['data']
    if ctx['chest_open']:
        return {'action': 'CHEST_CLOSE', 'reason': 'NIGHT_CLOSE_CHEST'}
    if shelter.is_in_shelter():
        return shelter.execute(_state(ctx), ctx['world_map']) or {'action': 'WAIT', 'ms': 2000, 'reason': 'SHELTER_WAIT'}
    bed = _find_bed(ctx, pos)
    if bed:
        if data.get('sleep_done') or data.get('sleeping'):
            _s['sleeping'] = True
            return {'action': 'WAIT', 'ms': 2000, 'reason': 'FELL_ASLEEP'}
        err = data.get('sleep_error')
        if err:
            _s['bed_tries'] += 1
            e = str(err).lower()
            if _s['bed_tries'] >= 3 or 'monster' in e or 'occupied' in e:
                _s['bed_blacklist'].add(_key(bed))
                _s['bed_tries'] = 0
            else:
                return {'action': 'WAIT', 'ms': 1500, 'reason': 'SLEEP_RETRY'}
        else:
            if not ctx['is_close'](pos, bed, 2.5):
                return ctx['go_to']({'x': bed['x'], 'y': bed['y'], 'z': bed['z']}, 'GO_TO_BED')
            if t < 12542:
                danger = any(knowledge.get_entity_role(e.get('name', '')) == 'hostile'
                             and _dist(pos, e['pos']) < 6 for e in data.get('entities', []))
                if not danger:
                    return {'action': 'WAIT', 'ms': 2000, 'reason': 'DUSK_WAIT_NEAR_BED'}
            now = time.time()
            if now - _s['sleep_cd'] < 8:
                return {'action': 'WAIT', 'ms': 1500, 'reason': 'SLEEP_COOLDOWN'}
            _s['sleep_cd'] = now
            return {'action': 'SLEEP', 'x': int(bed['x']), 'y': int(bed['y']), 'z': int(bed['z']), 'reason': 'NIGHT_SLEEP'}
    cmd = shelter.execute(_state(ctx), ctx['world_map'])
    return cmd or {'action': 'WAIT', 'ms': 2000, 'reason': 'NIGHT_WAIT'}


# ---------- обход сундуков ----------
def _scan_tick(ctx, pos, data):
    _discover(ctx)
    take = _cfg(ctx, 'TAKE_PER_CHEST', 64)
    batch = _cfg(ctx, 'TRADE_BATCH', 64)
    if data.get('chest_withdraw') and data.get('withdrawn_item') in _resources(ctx):
        _s['taken_here'] += data.get('withdrawn_amount', 0)
    carried = sum(ctx['inventory'].get(r, 0) for r in _resources(ctx))
    if carried >= batch and _has_untried_villagers(ctx):
        if ctx['chest_open']:
            return {'action': 'CHEST_CLOSE', 'reason': 'BATCH_CLOSE'}
        if _s['current'] and _key(_kp(_s['current'])) not in _s['visited_today']:
            _s['queue'].insert(0, _s['current'])
        _s['current'] = None
        _s['phase'] = None
        _s['state'] = 'FIND_VILLAGER'
        return {'action': 'WAIT', 'ms': 200, 'reason': 'BATCH_READY'}
    if _s['current'] is None:
        while _s['queue']:
            k = _s['queue'].pop(0)
            if k not in _s['visited_today']:
                _s['current'] = k
                _s['phase'] = 'goto'
                _s['taken_here'] = 0
                break
        if _s['current'] is None:
            nk = _nearest_fresh(ctx, pos)
            if nk:
                _s['queue'].append(nk)
                return {'action': 'WAIT', 'ms': 150, 'reason': 'DISCOVER_MORE'}
            _s['state'] = _after_trade(ctx)
            return {'action': 'WAIT', 'ms': 200, 'reason': 'SCAN_DONE'}
    target = _kp(_s['current'])
    ph = _s['phase']
    if ph == 'goto':
        if not ctx['is_close'](pos, target, 3):
            return ctx['go_to'](target, 'SCAN_GOTO')
        _s['phase'] = 'opening'
        return _open_chest(ctx, target, 'SCAN_OPEN')
    if ph == 'opening':
        if data.get('chest_not_found') or (data.get('chest_error') and not ctx['chest_open']):
            _record_chest(ctx, _s['current'], None)
            _finish_chest(ctx)
            return {'action': 'WAIT', 'ms': 150, 'reason': 'CHEST_UNAVAILABLE'}
        if not ctx['chest_open']:
            return _open_chest(ctx, target, 'SCAN_OPEN')
        _record_chest(ctx, _s['current'], ctx['chest_items'])
        _s['phase'] = 'taking'
        return {'action': 'WAIT', 'ms': 120, 'reason': 'CHEST_OPENED'}
    if ph == 'taking':
        if not ctx['chest_open']:
            _finish_chest(ctx)
            return {'action': 'WAIT', 'ms': 120, 'reason': 'CLOSED_EARLY'}
        if data.get('chest_error'):
            _s['phase'] = 'closing'
            return {'action': 'CHEST_CLOSE', 'reason': 'TAKE_ERR'}
        items = ctx['chest_items'] or {}
        for r in _resources(ctx):
            avail = items.get(r, 0)
            if avail > 0 and _s['taken_here'] < take:
                return {'action': 'CHEST_WITHDRAW', 'item': r,
                        'amount': min(avail, take - _s['taken_here']), 'reason': 'TAKE_RESOURCE'}
        _s['phase'] = 'closing'
        return {'action': 'CHEST_CLOSE', 'reason': 'SCAN_CLOSE'}
    if not ctx['chest_open']:
        _finish_chest(ctx)
    return {'action': 'WAIT', 'ms': 120, 'reason': 'CLOSING'}


# ---------- торговля ----------
def _villager_tick(ctx, pos, data):
    res = _carried(ctx)
    if res is None:
        _s['state'] = _after_trade(ctx)
        return {'action': 'WAIT', 'ms': 200, 'reason': 'NOTHING_TO_TRADE'}
    r = _cfg(ctx, 'VILLAGER_RADIUS', 32)
    entities = data.get('entities', [])
    cur = next((e for e in entities if e.get('id') == _s['villager_id']), None)
    if cur is None or cur['id'] in _s['villager_tried']:
        cands = [e for e in entities if e.get('name') == 'villager'
                 and e.get('id') not in _s['villager_tried'] and _dist(pos, e['pos']) <= r]
        if not cands:
            _s['state'] = _after_trade(ctx)
            return {'action': 'WAIT', 'ms': 200, 'reason': 'NO_VILLAGERS_LEFT'}
        cur = min(cands, key=lambda e: _dist(pos, e['pos']))
        _s['villager_id'] = cur['id']
        _s['villager_attempts'] = 0
        _s['trade_sent'] = False
    if data.get('villager_trade') is True:
        _s['villager_tried'].add(cur['id'])
        _s['villager_id'] = None
        _s['trade_sent'] = False
        return {'action': 'WAIT', 'ms': 300, 'reason': 'TRADED_%s' % data.get('trades_done', 0)}
    if data.get('villager_trade') is False or data.get('villager_error'):
        _s['villager_attempts'] += 1
        _s['trade_sent'] = False
        if _s['villager_attempts'] >= 3:
            _s['villager_tried'].add(cur['id'])
            _s['villager_id'] = None
        return {'action': 'WAIT', 'ms': 500, 'reason': 'TRADE_RETRY'}
    if not ctx['is_close'](pos, cur['pos'], 2.5):
        return ctx['go_to'](cur['pos'], 'GO_TO_VILLAGER')
    if not _s['trade_sent']:
        _s['trade_sent'] = True
        return {'action': 'VILLAGER_TRADE', 'entityId': cur['id'], 'item': res, 'reason': 'TRADE_RESOURCE'}
    return {'action': 'WAIT', 'ms': 700, 'reason': 'WAIT_TRADE_RESULT'}


# ---------- депозит изумрудов (авто-сундук) ----------
def _deposit_tick(ctx, pos, data):
    inv = ctx['inventory']
    if inv.get('emerald', 0) <= 0:
        if ctx['chest_open']:
            return {'action': 'CHEST_CLOSE', 'reason': 'CLOSE_EMERALD'}
        _s['deposit_target'] = None
        _s['state'] = _after_trade(ctx)
        return {'action': 'WAIT', 'ms': 150, 'reason': 'EMERALDS_STORED'}
    if _s['deposit_target'] is None:
        t = _cfg(ctx, 'EMERALD_CHEST')
        if not t:
            mk = _mem(ctx).get('emerald_chest')
            if mk:
                t = _kp(mk)
        if not t:
            cm = _chest_map(ctx)
            cands = [(_dist(pos, _kp(k)), k) for k in cm]
            if cands:
                t = _kp(min(cands)[1])
        if not t:
            chests = data.get('chests') or []
            if not chests:
                return {'action': 'WAIT', 'ms': 4000, 'reason': 'NO_CHEST_FOR_EMERALDS'}
            t = min(chests, key=lambda c: _dist(pos, c))
        _s['deposit_target'] = t
    t = _s['deposit_target']
    if not ctx['is_close'](pos, t, 3):
        return ctx['go_to'](t, 'GO_DEPOSIT')
    if not ctx['chest_open']:
        if data.get('chest_not_found') or data.get('chest_error'):
            _s['deposit_target'] = None
            return {'action': 'WAIT', 'ms': 2500, 'reason': 'EMERALD_CHEST_ERR'}
        return _open_chest(ctx, t, 'OPEN_EMERALD')
    if data.get('chest_deposit') and data.get('deposited_item') == 'emerald':
        _mem(ctx)['emerald_chest'] = _ks(t)
        ctx['save_memory']()
    return {'action': 'CHEST_DEPOSIT', 'item': 'emerald', 'amount': inv['emerald'], 'reason': 'DEPOSIT_EMERALDS'}


# ---------- задачи в точке + подбор лута ----------
def _pickup_tick(ctx, pos, data):
    want = set(_resources(ctx)) | {'emerald'}
    best, bd = None, 12
    for e in data.get('entities', []):
        if e.get('type') == 'item' or e.get('name') == 'item':
            nm = e.get('itemName')
            if nm and nm in want:
                d = _dist(pos, e['pos'])
                if d < bd:
                    bd, best = d, e
    if best:
        return {'action': 'COLLECT', 'entityId': best['id'], 'reason': 'PICKUP_LOOT'}
    return None


def _tasks_tick(ctx, pos, data):
    pk = _pickup_tick(ctx, pos, data)
    if pk:
        return pk
    tasks = _cfg(ctx, 'TASKS') or [{'type': 'idle'}]
    task = tasks[_s['tasks_idx'] % len(tasks)]
    if task.get('type') == 'farm' and task.get('FIELD'):
        from modules import farmer
        act = farmer.pick_next_farming_action(
            ctx['world_map'], pos, task['FIELD'], ctx['inventory'],
            data.get('equipped_item'), _s['recent_farm'], task.get('SEEDS_KEEP', 10), 10 ** 9)
        if act:
            a = act['action']
            if a == 'DIG':
                return {'action': 'COLLECT', 'x': act['x'], 'y': act['y'], 'z': act['z'], 'reason': 'HARVEST_COLLECT'}
            if a == 'GOTO' and 'HARVEST' in act.get('reason', ''):
                t = act['target']
                return {'action': 'COLLECT', 'x': t['x'], 'y': t['y'], 'z': t['z'], 'reason': 'HARVEST_COLLECT'}
            if a == 'GOTO':
                return ctx['go_to'](act['target'], act['reason'])
            if a in ('PLACE', 'EQUIP', 'WAIT'):
                return act
        _s['tasks_idx'] += 1
        return {'action': 'WAIT', 'ms': 1000, 'reason': 'FARM_DONE_NEXT'}
    return {'action': 'WAIT', 'ms': 4000, 'reason': 'IDLE_AT_POINT'}


# ---------- главный тик ----------
def tick(ctx):
    data, pos, t = ctx['data'], ctx['pos'], ctx['time']
    if data.get('reset_shelter'):
        reset()
    _discover(ctx)
    to = data.get('time')
    day = to.get('day', 0) if isinstance(to, dict) else 0
    now = time.time()

    if _s['sleeping']:
        if data.get('woke_up') or data.get('wake_done'):
            _s['sleeping'] = False
            _start_morning(ctx, day)
            return {'action': 'WAIT', 'ms': 300, 'reason': 'WOKE_UP'}
        if not _is_night(t):
            if now - _s['wake_cd'] > 8:
                _s['wake_cd'] = now
                return {'action': 'WAKE', 'reason': 'MORNING_WAKE'}
            return {'action': 'WAIT', 'ms': 1000, 'reason': 'WAIT_WAKE'}
        return {'action': 'WAIT', 'ms': 2000, 'reason': 'SLEEPING'}

    if shelter.is_in_shelter():
        cmd = shelter.execute(_state(ctx), ctx['world_map'])
        if cmd:
            return cmd

    if 12000 <= t <= 23459:
        return _night_flow(ctx, pos, t)

    if (t < _cfg(ctx, 'MORNING_END', 6000)
            and _s['last_cycle_day'] != day and not _s['fresh_spawn']
            and _s['state'] not in ('CHEST_SCAN', 'FIND_VILLAGER', 'DEPOSIT_EMERALDS')):
        _start_morning(ctx, day)

    st = _s['state']
    if st == 'START':
        _s['state'] = 'GO_TO_POINT'
        return {'action': 'WAIT', 'ms': 200, 'reason': 'TRADER_START'}
    if st == 'GO_TO_POINT':
        point = _cfg(ctx, 'DAY_POINT')
        if not point:
            return {'action': 'WAIT', 'ms': 5000, 'reason': 'NO_DAY_POINT'}
        if ctx['is_close'](pos, point, 3):
            _s['fresh_spawn'] = False
            _s['state'] = 'AT_POINT'
            return {'action': 'WAIT', 'ms': 300, 'reason': 'AT_DAY_POINT'}
        return ctx['go_to'](point, 'GO_TO_DAY_POINT')
    if st == 'AT_POINT':
        return _tasks_tick(ctx, pos, data)
    if st == 'CHEST_SCAN':
        return _scan_tick(ctx, pos, data)
    if st == 'FIND_VILLAGER':
        return _villager_tick(ctx, pos, data)
    if st == 'DEPOSIT_EMERALDS':
        return _deposit_tick(ctx, pos, data)
    # ПУНКТ 8: дебаг трейдера
    print(f"[DBG] trader state={_s['state']} phase={_s.get('phase')} current={_s.get('current')} shelter={shelter.is_in_shelter()}", file=sys.stderr)
    _s['state'] = 'GO_TO_POINT'
    return {'action': 'WAIT', 'ms': 300, 'reason': 'CYCLE_COMPLETE'}
