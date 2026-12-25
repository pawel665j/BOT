"""
modules/trader.py — режим TRADING.

Спавн/респавн днём -> DAY_POINT -> простые задачи.
Утро (раз в игровые сутки) -> рекурсивный DFS-обход сундуков -> забор ресурса
из RESOURCES (до 5) -> жители -> обмен на изумруды -> изумруды в сундук.
Ночь (12542..23459) -> кровать -> SLEEP, обязательно.

Протокол: существующие ROUTE / CHEST_* / WAIT + новые SLEEP / WAKE / VILLAGER_TRADE.
"""
import time
import math
from modules import shelter

MAX_RESOURCES = 5

_s = {}


def reset():
    """Полный сброс (спавн/респавн)."""
    global _s
    _s = {
        'state': 'START',
        'fresh_spawn': True,
        # обход сундуков
        'scan_queue': [],
        'scan_visited': set(),
        'scan_current': None,
        'scan_phase': None,       # goto | opening | taking | closing
        'taken_here': 0,
        'chest_cd': 0,
        # торговля
        'villager_id': None,
        'villager_tried': set(),
        'villager_attempts': 0,
        'trade_sent': False,
        # депозит изумрудов
        'deposit_target': None,
        # сон
        'sleeping': False,
        'sleep_cd': 0,
        'wake_cd': 0,
        'bed_tries': 0,
        'bed_blacklist': set(),
        # прочее
        'last_cycle_day': -1,
        'recent_farm': {},
        'tasks_idx': 0,
    }


reset()


def _dist(a, b):
    return math.sqrt((a['x'] - b['x']) ** 2 + (a['y'] - b['y']) ** 2 + (a['z'] - b['z']) ** 2)


def _key(p):
    return (int(p['x']), int(p['y']), int(p['z']))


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


def _has_untried_villagers(ctx):
    r = _cfg(ctx, 'VILLAGER_RADIUS', 32)
    pos = ctx['pos']
    return any(e.get('name') == 'villager'
               and e.get('id') not in _s['villager_tried']
               and _dist(pos, e['pos']) <= r
               for e in ctx['data'].get('entities', []))


def _after_trade(ctx):
    """Куда идти после торговли/депозита."""
    if ctx['inventory'].get('emerald', 0) > 0:
        return 'DEPOSIT_EMERALDS'
    if _carried(ctx) and _has_untried_villagers(ctx):
        return 'FIND_VILLAGER'
    if _s['scan_queue'] or _s['scan_current']:
        return 'CHEST_SCAN'
    return 'CYCLE_DONE'


def _start_morning(ctx, day):
    scan = _cfg(ctx, 'SCAN') or {}
    start = scan.get('START') or _cfg(ctx, 'DAY_POINT') or ctx['pos']
    _s['last_cycle_day'] = day
    _s['fresh_spawn'] = False
    _s['scan_queue'] = [_key(start)]
    _s['scan_visited'] = set()
    _s['scan_current'] = None
    _s['scan_phase'] = None
    _s['villager_tried'] = set()
    _s['villager_id'] = None
    _s['trade_sent'] = False
    _s['deposit_target'] = None
    _s['bed_blacklist'] = set()
    _s['bed_tries'] = 0
    _s['state'] = 'CHEST_SCAN'


def _open_chest(ctx, target, reason):
    now = time.time()
    if now - _s['chest_cd'] < 5:
        return {'action': 'WAIT', 'ms': 700, 'reason': 'CHEST_COOLDOWN'}
    _s['chest_cd'] = now
    return {'action': 'CHEST_OPEN', 'x': target['x'], 'y': target['y'], 'z': target['z'], 'reason': reason}


def _finish_chest(ctx, data):
    """Помечаем сундук посещённым и рекурсивно порождает соседей (DFS)."""
    cur = _s['scan_current']
    if cur:
        _s['scan_visited'].add(cur)
        radius = (_cfg(ctx, 'SCAN') or {}).get('RADIUS', 24)
        known = {_key(c) for c in (data.get('chests') or [])}
        mem = ctx.get('memory')
        if mem is not None:
            known |= {tuple(c) for c in mem.get('known_chests', [])}
        curd = _pt(cur)
        queued = set(_s['scan_queue'])
        neighbors = [c for c in known
                     if c not in _s['scan_visited'] and c not in queued
                     and _dist(curd, _pt(c)) <= radius]
        neighbors.sort(key=lambda c: _dist(curd, _pt(c)))
        _s['scan_queue'][0:0] = neighbors  # в голову очереди = обход в глубину
        if mem is not None:
            merged = {tuple(c) for c in mem.get('known_chests', [])} | known | _s['scan_visited']
            mem['known_chests'] = [list(c) for c in merged]
            ctx['save_memory']()
    _s['scan_current'] = None
    _s['scan_phase'] = None


def _state(ctx):
    d = ctx['data']
    return {'pos': ctx['pos'], 'inventory': ctx['inventory'], 'time': ctx['time'],
            'health': d.get('health', 20), 'food': d.get('food', 20),
            'entities': d.get('entities', []), 'equipped': d.get('equipped_item'),
            'world_map': ctx['world_map']}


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
    if bed and t >= 12542:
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
            now = time.time()
            if now - _s['sleep_cd'] < 8:
                return {'action': 'WAIT', 'ms': 1500, 'reason': 'SLEEP_COOLDOWN'}
            _s['sleep_cd'] = now
            return {'action': 'SLEEP', 'x': int(bed['x']), 'y': int(bed['y']), 'z': int(bed['z']), 'reason': 'NIGHT_SLEEP'}
    cmd = shelter.execute(_state(ctx), ctx['world_map'])
    return cmd or {'action': 'WAIT', 'ms': 2000, 'reason': 'NIGHT_WAIT'}


def _scan_tick(ctx, pos, data):
    scan_cfg = _cfg(ctx, 'SCAN') or {}
    max_chests = scan_cfg.get('MAX_CHESTS', 40)
    take = _cfg(ctx, 'TAKE_PER_CHEST', 64)
    batch = _cfg(ctx, 'TRADE_BATCH', 64)

    if data.get('chest_withdraw') and data.get('withdrawn_item') in _resources(ctx):
        _s['taken_here'] += data.get('withdrawn_amount', 0)

    carried_total = sum(ctx['inventory'].get(r, 0) for r in _resources(ctx))
    if carried_total >= batch and _has_untried_villagers(ctx):
        if ctx['chest_open']:
            return {'action': 'CHEST_CLOSE', 'reason': 'BATCH_READY_CLOSE'}
        if _s['scan_current'] and _s['scan_current'] not in _s['scan_visited']:
            _s['scan_queue'].insert(0, _s['scan_current'])
        _s['scan_current'] = None
        _s['scan_phase'] = None
        _s['state'] = 'FIND_VILLAGER'
        return {'action': 'WAIT', 'ms': 200, 'reason': 'BATCH_READY'}

    if _s['scan_current'] is None:
        while _s['scan_queue']:
            cand = _s['scan_queue'].pop(0)
            if cand not in _s['scan_visited'] and len(_s['scan_visited']) < max_chests:
                _s['scan_current'] = cand
                _s['scan_phase'] = 'goto'
                _s['taken_here'] = 0
                break
        if _s['scan_current'] is None:
            _s['state'] = _after_trade(ctx)
            return {'action': 'WAIT', 'ms': 200, 'reason': 'SCAN_DONE'}

    target = _pt(_s['scan_current'])
    ph = _s['scan_phase']

    if ph == 'goto':
        if not ctx['is_close'](pos, target, 3):
            return ctx['go_to'](target, 'SCAN_GOTO_CHEST')
        _s['scan_phase'] = 'opening'
        return _open_chest(ctx, target, 'SCAN_OPEN')

    if ph == 'opening':
        if data.get('chest_not_found') or (data.get('chest_error') and not ctx['chest_open']):
            _finish_chest(ctx, data)
            return {'action': 'WAIT', 'ms': 200, 'reason': 'CHEST_UNAVAILABLE'}
        if not ctx['chest_open']:
            return _open_chest(ctx, target, 'SCAN_OPEN')
        _s['scan_phase'] = 'taking'
        return {'action': 'WAIT', 'ms': 150, 'reason': 'CHEST_OPENED'}

    if ph == 'taking':
        if not ctx['chest_open']:
            _finish_chest(ctx, data)
            return {'action': 'WAIT', 'ms': 150, 'reason': 'CHEST_CLOSED_EARLY'}
        if data.get('chest_error'):
            _s['scan_phase'] = 'closing'
            return {'action': 'CHEST_CLOSE', 'reason': 'TAKE_ERROR_CLOSE'}
        items = ctx['chest_items'] or {}
        for r in _resources(ctx):
            avail = items.get(r, 0)
            if avail > 0 and _s['taken_here'] < take:
                return {'action': 'CHEST_WITHDRAW', 'item': r,
                        'amount': min(avail, take - _s['taken_here']),
                        'reason': 'TAKE_TRADE_RESOURCE'}
        _s['scan_phase'] = 'closing'
        return {'action': 'CHEST_CLOSE', 'reason': 'SCAN_CLOSE'}

    # closing
    if not ctx['chest_open']:
        _finish_chest(ctx, data)
    return {'action': 'WAIT', 'ms': 150, 'reason': 'SCAN_CLOSING'}


def _villager_tick(ctx, pos, data):
    res = _carried(ctx)
    if res is None:
        _s['state'] = _after_trade(ctx)
        return {'action': 'WAIT', 'ms': 200, 'reason': 'NOTHING_TO_TRADE'}

    r = _cfg(ctx, 'VILLAGER_RADIUS', 32)
    entities = data.get('entities', [])
    cur = next((e for e in entities if e.get('id') == _s['villager_id']), None)

    if cur is None or cur['id'] in _s['villager_tried']:
        candidates = [e for e in entities
                      if e.get('name') == 'villager'
                      and e.get('id') not in _s['villager_tried']
                      and _dist(pos, e['pos']) <= r]
        if not candidates:
            _s['state'] = _after_trade(ctx)
            return {'action': 'WAIT', 'ms': 200, 'reason': 'NO_VILLAGERS_LEFT'}
        cur = min(candidates, key=lambda e: _dist(pos, e['pos']))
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


def _deposit_tick(ctx, pos, data):
    inv = ctx['inventory']
    if inv.get('emerald', 0) <= 0:
        if ctx['chest_open']:
            return {'action': 'CHEST_CLOSE', 'reason': 'CLOSE_EMERALD_CHEST'}
        _s['deposit_target'] = None
        _s['state'] = _after_trade(ctx)
        return {'action': 'WAIT', 'ms': 200, 'reason': 'EMERALDS_STORED'}

    if _s['deposit_target'] is None:
        target = _cfg(ctx, 'EMERALD_CHEST')
        if not target:
            chests = data.get('chests') or []
            if not chests:
                return {'action': 'WAIT', 'ms': 5000, 'reason': 'NO_EMERALD_CHEST'}
            target = min(chests, key=lambda c: _dist(pos, c))
        _s['deposit_target'] = target

    target = _s['deposit_target']
    if not ctx['is_close'](pos, target, 3):
        return ctx['go_to'](target, 'GO_DEPOSIT_EMERALDS')
    if not ctx['chest_open']:
        if data.get('chest_not_found') or data.get('chest_error'):
            _s['deposit_target'] = None
            return {'action': 'WAIT', 'ms': 3000, 'reason': 'EMERALD_CHEST_ERROR'}
        return _open_chest(ctx, target, 'OPEN_EMERALD_CHEST')
    return {'action': 'CHEST_DEPOSIT', 'item': 'emerald', 'amount': inv['emerald'], 'reason': 'DEPOSIT_EMERALDS'}


def _tasks_tick(ctx, pos, data):
    tasks = _cfg(ctx, 'TASKS') or [{'type': 'idle'}]
    task = tasks[_s['tasks_idx'] % len(tasks)]
    _s['tasks_idx'] += 1
    if task.get('type') == 'farm' and task.get('FIELD'):
        from modules import farmer
        act = farmer.pick_next_farming_action(
            ctx['world_map'], pos, task['FIELD'], ctx['inventory'],
            data.get('equipped_item'), _s['recent_farm'],
            task.get('SEEDS_KEEP', 10), 10 ** 9)
        if act and act['action'] == 'GOTO':
            return ctx['go_to'](act['target'], act['reason'])
        if act and act['action'] in ('DIG', 'PLACE', 'EQUIP', 'WAIT'):
            return act
        return {'action': 'WAIT', 'ms': 2000, 'reason': 'FARM_NO_WORK'}
    return {'action': 'WAIT', 'ms': 5000, 'reason': 'IDLE_AT_POINT'}


def tick(ctx):
    """Точка входа из core.py. Возвращает команду для farmer_core.js."""
    data, pos, t = ctx['data'], ctx['pos'], ctx['time']
    if data.get('reset_shelter'):
        reset()
    time_obj = data.get('time')
    day = time_obj.get('day', 0) if isinstance(time_obj, dict) else 0
    now = time.time()

    # --- сон поверх любого состояния ---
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

    # --- утренний цикл: раз в игровые сутки, но не сразу после респавна ---
    if (t < _cfg(ctx, 'MORNING_END', 6000)
            and _s['last_cycle_day'] != day
            and not _s['fresh_spawn']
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

    # CYCLE_DONE
    _s['state'] = 'GO_TO_POINT'
    return {'action': 'WAIT', 'ms': 300, 'reason': 'CYCLE_COMPLETE'}
