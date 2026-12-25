import sys
import json
import os
import traceback
import time

if hasattr(sys.stdin, 'reconfigure'):
    sys.stdin.reconfigure(encoding='utf-8')
    sys.stdout.reconfigure(encoding='utf-8')

from backups.hlam.map_core import WorldMap
from step import build_route, build_blind_route, add_blocked_position, can_stand_at, clear_blocked_positions
from step import PASSABLE_IDS, WATER_ID, DANGEROUS_IDS

world_map = WorldMap()

# Загрузка конфига с защитой от пробелов в ключах
config_path = os.path.join(os.path.dirname(__file__), 'config.json')
try:
    with open(config_path, 'r', encoding='utf-8') as f:
        raw_config = json.load(f)
    
    config = {}
    for k, v in raw_config.items():
        clean_key = k.strip()
        if isinstance(v, dict):
            clean_val = {}
            for sk, sv in v.items():
                clean_val[sk.strip()] = sv
            config[clean_key] = clean_val
        else:
            config[clean_key] = v
            
except Exception as e:
    print(f"[PY] Config error: {e}", file=sys.stderr)
    config = {}

CHESTS = config.get('CHESTS', {})
SUPPLY = CHESTS.get('supply', {'x': -13, 'y': 68, 'z': 2})
HARVEST = CHESTS.get('harvest', {'x': -8, 'y': 68, 'z': 1})
FIELD = config.get('FIELD_BOUNDS', {'x_min': -18, 'x_max': -11, 'z_min': -10, 'z_max': 1, 'y': 67})
LOGIC = config.get('LOGIC', {})
SEEDS_KEEP = LOGIC.get('SEEDS_KEEP_MINIMUM', 10)
WHEAT_DEPOSIT = LOGIC.get('WHEAT_DEPOSIT_LIMIT', 32)

STATE = 'START'
CURRENT_TARGET = None
BLOCKED_POSITIONS_SET = set()
LAST_BOT_POS = None
STUCK_COUNT = 0
CONSECUTIVE_STUCK = 0
INVENTORY = {}
EQUIPPED_ITEM = None
WHEAT_COUNT = 0
SEEDS_COUNT = 0
HOE_AVAILABLE = False
CHEST_OPEN = False
CHEST_ITEMS = {}
WHEAT_ID = 191
FARMLAND_ID = 192

# Отслеживание последней команды чтобы не спамить
LAST_COMMAND = None
LAST_COMMAND_TIME = 0

def update_inventory(data):
    global INVENTORY, EQUIPPED_ITEM, WHEAT_COUNT, SEEDS_COUNT, HOE_AVAILABLE
    INVENTORY = data.get('inventory', {})
    EQUIPPED_ITEM = data.get('equipped_item')
    WHEAT_COUNT = INVENTORY.get('wheat', 0)
    SEEDS_COUNT = INVENTORY.get('wheat_seeds', 0)
    HOE_AVAILABLE = any(h in INVENTORY for h in ['wooden_hoe', 'stone_hoe', 'iron_hoe', 'diamond_hoe'])

def update_map(data):
    chunk = data.get('chunk')
    if not chunk:
        return
    blocks = [(b['x'], b['y'], b['z'], b['id'], b['metadata']) for b in chunk['blocks']]
    world_map.update_chunk({
        "cx": chunk['cx'], "cy": chunk['cy'], "cz": chunk['cz'],
        "blocks": blocks
    })

# Последняя команда — чтобы не считать stuck когда бот ждёт по нашей команде
LAST_COMMAND_TYPE = None

def is_stuck(bot_pos, current_cmd_type):
    global LAST_BOT_POS, STUCK_COUNT, LAST_COMMAND_TYPE
    
    # Если бот ждёт по нашей команде (WAIT) — не считаем stuck
    if current_cmd_type == 'WAIT':
        LAST_BOT_POS = (bot_pos['x'], bot_pos['y'], bot_pos['z'])
        STUCK_COUNT = 0
        return False
    
    if LAST_BOT_POS is None:
        LAST_BOT_POS = (bot_pos['x'], bot_pos['y'], bot_pos['z'])
        return False
    
    dist = abs(bot_pos['x'] - LAST_BOT_POS[0]) + abs(bot_pos['z'] - LAST_BOT_POS[2])
    if dist < 0.1:
        STUCK_COUNT += 1
    else:
        STUCK_COUNT = 0
    LAST_BOT_POS = (bot_pos['x'], bot_pos['y'], bot_pos['z'])
    return STUCK_COUNT >= 4

def same_command(a, b):
    if a is None or b is None:
        return False
    if a.get('action') != b.get('action'):
        return False
    if a['action'] == 'ROUTE':
        if len(a.get('steps', [])) != len(b.get('steps', [])):
            return False
        for i in range(len(a['steps'])):
            sa = a['steps'][i]
            sb = b['steps'][i]
            if sa['x'] != sb['x'] or sa['y'] != sb['y'] or sa['z'] != sb['z']:
                return False
        return True
    # Для других команд — сравниваем ключевые поля
    keys = ['x', 'y', 'z', 'item', 'amount', 'face', 'ms']
    for k in keys:
        if a.get(k) != b.get(k):
            return False
    return True

def think(data):
    global STATE, CURRENT_TARGET, CONSECUTIVE_STUCK, BLOCKED_POSITIONS_SET
    global CHEST_OPEN, CHEST_ITEMS, LAST_COMMAND, LAST_COMMAND_TIME
    
    # Если это только карта (без команд) — просто обновляем мир и выходим
    if data.get('map_only', False):
        update_map(data)
        return None
    
    update_map(data)
    update_inventory(data)
    
    if data.get('chest_open', False):
        CHEST_OPEN = True
        CHEST_ITEMS = data.get('chest_items', {})
    else:
        CHEST_OPEN = False
        CHEST_ITEMS = {}

    pos = data.get('bot_pos', {'x': 0, 'y': 0, 'z': 0})
    stuck_flag = data.get('stuck', False)
    route_in_progress = data.get('route_in_progress', False)
    moving = data.get('moving', False)

    # === ОБРАБОТКА ЗАСТРЕВАНИЯ ===
    # Определяем тип последней команды чтобы не считать stuck при WAIT
    last_cmd_type = None
    if LAST_COMMAND is not None:
        last_cmd_type = LAST_COMMAND.get('action')
    
    if stuck_flag or is_stuck(pos, last_cmd_type):
        CONSECUTIVE_STUCK += 1
        key = (int(pos['x']), int(pos['y']), int(pos['z']))
        BLOCKED_POSITIONS_SET.add(key)
        add_blocked_position(pos['x'], pos['y'], pos['z'])
        print(f"[PY] Stuck! Attempting escape. Consecutive: {CONSECUTIVE_STUCK}", file=sys.stderr)
        
        blind = build_blind_route(world_map, pos, CURRENT_TARGET or SUPPLY,
                                   blocked=True, max_dist=4, blocked_positions=BLOCKED_POSITIONS_SET)
        if blind:
            return {"action": "ROUTE", "steps": blind, "reason": "ESCAPE"}
            
        if CONSECUTIVE_STUCK > 10:
            clear_blocked_positions()
            BLOCKED_POSITIONS_SET.clear()
            CONSECUTIVE_STUCK = 0
        return {"action": "WAIT", "ms": 1000, "reason": "STUCK_WAIT"}
    else:
        CONSECUTIVE_STUCK = 0

    # === НЕ СПАМИМ КОМАНДЫ ЕСЛИ БОТ УЖЕ ВЫПОЛНЯЕТ ===
    if route_in_progress and not stuck_flag:
        # Бот уже идёт по маршруту — не шлём новый ROUTE
        # Но если состояние изменилось (например пришли к сундуку), нужно действовать
        if STATE not in ('FARMING', 'START', 'TO_FIELD'):
            pass  # Проверим ниже, может нужно открыть сундук
        elif STATE == 'FARMING':
            pass  # Фарминг требует постоянных действий
        else:
            # Просто идём — не мешаем
            return None
    
    def is_close(p1, p2, dist=2.5):
        return abs(p1['x'] - p2['x']) < dist and abs(p1['z'] - p2['z']) < dist and abs(p1['y'] - p2['y']) < dist

    # === СКАНИРОВАНИЕ ПОЛЯ (используется в FARMING и для принятия решений) ===
    def scan_field():
        harvest_spots = []
        plant_spots = []
        for x in range(FIELD['x_min'], FIELD['x_max'] + 1):
            for z in range(FIELD['z_min'], FIELD['z_max'] + 1):
                block = world_map.get_block(x, FIELD['y'], z)
                if block and block[0] == WHEAT_ID and block[1] >= 7:
                    # Созревшая пшеница — собираем
                    harvest_spots.append((x, FIELD['y'], z))
                elif block and block[0] == FARMLAND_ID:
                    # Пустой farmland — можно сажать. 
                    # Бот стоит НАД farmland (y+1), семена сажаются на farmland (y)
                    # Но бот должен подойти к точке над farmland (y+1)
                    plant_spots.append((x, FIELD['y'] + 1, z))
                elif not block or block[0] == 0:
                    # Пустой блок — проверяем что под ним farmland
                    below = world_map.get_block(x, FIELD['y'] - 1, z)
                    if below and below[0] == FARMLAND_ID:
                        plant_spots.append((x, FIELD['y'], z))
                elif block[0] in PASSABLE_IDS and block[0] != WHEAT_ID:
                    # Проходимый блок (трава, вода) — проверяем что под ним farmland
                    below = world_map.get_block(x, FIELD['y'] - 1, z)
                    if below and below[0] == FARMLAND_ID:
                        plant_spots.append((x, FIELD['y'], z))
        return harvest_spots, plant_spots

    # === КОНЕЧНЫЙ АВТОМАТ ===
    
    if STATE == 'START':
        if not HOE_AVAILABLE:
            STATE = 'TO_SUPPLY_HOE'
            CURRENT_TARGET = SUPPLY
        elif SEEDS_COUNT < SEEDS_KEEP:
            STATE = 'TO_SUPPLY_SEEDS'
            CURRENT_TARGET = SUPPLY
        elif WHEAT_COUNT >= WHEAT_DEPOSIT:
            STATE = 'TO_HARVEST'
            CURRENT_TARGET = HARVEST
        else:
            STATE = 'TO_FIELD'
            CURRENT_TARGET = {'x': (FIELD['x_min']+FIELD['x_max'])//2,
                              'y': FIELD['y'],
                              'z': (FIELD['z_min']+FIELD['z_max'])//2}

    # 1. Поход за мотыгой
    if STATE == 'TO_SUPPLY_HOE':
        if is_close(pos, SUPPLY):
            if not CHEST_OPEN:
                return {"action": "CHEST_OPEN", "x": SUPPLY['x'], "y": SUPPLY['y'], "z": SUPPLY['z']}
            hoe_name = None
            for h in ['diamond_hoe', 'iron_hoe', 'stone_hoe', 'wooden_hoe']:
                if h in CHEST_ITEMS and CHEST_ITEMS[h] > 0:
                    hoe_name = h
                    break
            if hoe_name:
                return {"action": "CHEST_WITHDRAW", "item": hoe_name, "amount": 1}
            else:
                return {"action": "CHEST_CLOSE"}
        else:
            route = build_route(world_map, pos, SUPPLY, max_steps=20, blocked_positions=BLOCKED_POSITIONS_SET)
            if route:
                return {"action": "ROUTE", "steps": route, "reason": "GO_FOR_HOE"}
            return {"action": "WAIT", "ms": 500, "reason": "NO_PATH_TO_SUPPLY"}

    # 2. Поход за семенами
    if STATE == 'TO_SUPPLY_SEEDS':
        if is_close(pos, SUPPLY):
            if not CHEST_OPEN:
                return {"action": "CHEST_OPEN", "x": SUPPLY['x'], "y": SUPPLY['y'], "z": SUPPLY['z']}
            if SEEDS_COUNT < SEEDS_KEEP:
                amount_needed = SEEDS_KEEP - SEEDS_COUNT + 16
                return {"action": "CHEST_WITHDRAW", "item": "wheat_seeds", "amount": amount_needed}
            else:
                return {"action": "CHEST_CLOSE"}
        else:
            route = build_route(world_map, pos, SUPPLY, max_steps=20, blocked_positions=BLOCKED_POSITIONS_SET)
            if route:
                return {"action": "ROUTE", "steps": route, "reason": "GO_FOR_SEEDS"}
            return {"action": "WAIT", "ms": 500, "reason": "NO_PATH_TO_SUPPLY"}

    # 3. Сдача урожая
    if STATE == 'TO_HARVEST':
        if is_close(pos, HARVEST):
            if not CHEST_OPEN:
                return {"action": "CHEST_OPEN", "x": HARVEST['x'], "y": HARVEST['y'], "z": HARVEST['z']}
            if WHEAT_COUNT > 0:
                return {"action": "CHEST_DEPOSIT", "item": "wheat", "amount": WHEAT_COUNT}
            else:
                return {"action": "CHEST_CLOSE"}
        else:
            route = build_route(world_map, pos, HARVEST, max_steps=20, blocked_positions=BLOCKED_POSITIONS_SET)
            if route:
                return {"action": "ROUTE", "steps": route, "reason": "DEPOSIT_WHEAT"}
            return {"action": "WAIT", "ms": 500, "reason": "NO_PATH_TO_HARVEST"}

    # 4. Движение к полю
    if STATE == 'TO_FIELD':
        center = CURRENT_TARGET
        if is_close(pos, center, dist=4):
            STATE = 'FARMING'
            CURRENT_TARGET = None
            return {"action": "WAIT", "ms": 200, "reason": "ARRIVED"}
        else:
            route = build_route(world_map, pos, center, max_steps=20, blocked_positions=BLOCKED_POSITIONS_SET)
            if route:
                return {"action": "ROUTE", "steps": route, "reason": "GO_TO_FIELD"}
            # Если A* не нашёл путь — идём вслепую в сторону поля
            blind = build_blind_route(world_map, pos, center, blocked=False, max_dist=8)
            if blind:
                return {"action": "ROUTE", "steps": blind, "reason": "BLIND_TO_FIELD"}
            # Если и blind не работает — просто идём по прямой к цели (даже без карты)
            dx = center['x'] - pos['x']
            dz = center['z'] - pos['z']
            dist = (dx*dx + dz*dz) ** 0.5
            if dist > 2:
                # Простой шаг в сторону цели
                step_x = int(pos['x']) + (1 if dx > 0 else -1 if dx < 0 else 0)
                step_z = int(pos['z']) + (1 if dz > 0 else -1 if dz < 0 else 0)
                step_y = int(pos['y'])
                # Проверим можно ли там стоять
                if can_stand_at(world_map, step_x, step_y, step_z):
                    return {"action": "ROUTE", "steps": [{"x": step_x, "y": step_y, "z": step_z}], "reason": "WALK_TO_FIELD"}
                # Попробуем найти высоту
                for dy in range(-2, 3):
                    if can_stand_at(world_map, step_x, step_y + dy, step_z):
                        return {"action": "ROUTE", "steps": [{"x": step_x, "y": step_y + dy, "z": step_z}], "reason": "WALK_TO_FIELD"}
            return {"action": "WAIT", "ms": 1000, "reason": "NO_PATH_TO_FIELD"}

    # 5. ФАРМИНГ
    if STATE == 'FARMING':
        harvest_spots, plant_spots = scan_field()
        
        # ДЕБАГ: что видим на поле
        print(f"[PY] FARMING: pos=({pos['x']:.1f},{pos['y']:.1f},{pos['z']:.1f}) "
              f"harvest={len(harvest_spots)} plant={len(plant_spots)} "
              f"seeds={SEEDS_COUNT} wheat={WHEAT_COUNT} hoe={HOE_AVAILABLE}", file=sys.stderr)
        
        # ДЕБАГ: что под ногами и вокруг
        bx, by, bz = int(pos['x']), int(pos['y']), int(pos['z'])
        for dx in [-1, 0, 1]:
            for dz in [-1, 0, 1]:
                block = world_map.get_block(bx+dx, 67, bz+dz)
                if block:
                    print(f"[PY] Block at ({bx+dx},67,{bz+dz}): id={block[0]} meta={block[1]} "
                          f"name={world_map.block_names.get(block[0], '?')}", file=sys.stderr)
                else:
                    print(f"[PY] Block at ({bx+dx},67,{bz+dz}): UNKNOWN", file=sys.stderr)
        
        # СБОР УРОЖАЯ — ближайшая созревшая пшеница
        if harvest_spots:
            best = min(harvest_spots, key=lambda s: abs(pos['x']-s[0]) + abs(pos['z']-s[2]))
            hx, hy, hz = best
            if ((pos['x'] - hx)**2 + (pos['z'] - hz)**2)**0.5 < 2.5:
                return {"action": "DIG", "x": hx, "y": hy, "z": hz}
            else:
                CURRENT_TARGET = {'x': hx, 'y': hy, 'z': hz}
                route = build_route(world_map, pos, CURRENT_TARGET, max_steps=10, blocked_positions=BLOCKED_POSITIONS_SET)
                if route:
                    return {"action": "ROUTE", "steps": route, "reason": "HARVEST"}
                # Если нет пути — пробуем blind
                blind = build_blind_route(world_map, pos, CURRENT_TARGET, blocked=False, max_dist=6)
                if blind:
                    return {"action": "ROUTE", "steps": blind, "reason": "BLIND_HARVEST"}

        # ПОСАДКА — ближайшее пустое место на farmland
        if SEEDS_COUNT > 0 and plant_spots:
            best = min(plant_spots, key=lambda s: abs(pos['x']-s[0]) + abs(pos['z']-s[2]))
            px, py, pz = best
            if ((pos['x'] - px)**2 + (pos['z'] - pz)**2)**0.5 < 2.5:
                if EQUIPPED_ITEM != 'wheat_seeds':
                    return {"action": "EQUIP", "item": "wheat_seeds"}
                return {"action": "PLACE", "x": px, "y": py, "z": pz, "face": 1}
            else:
                CURRENT_TARGET = {'x': px, 'y': py, 'z': pz}
                route = build_route(world_map, pos, CURRENT_TARGET, max_steps=10, blocked_positions=BLOCKED_POSITIONS_SET)
                if route:
                    return {"action": "ROUTE", "steps": route, "reason": "PLANT"}
                blind = build_blind_route(world_map, pos, CURRENT_TARGET, blocked=False, max_dist=6)
                if blind:
                    return {"action": "ROUTE", "steps": blind, "reason": "BLIND_PLANT"}

        # ВСПАХИВАНИЕ — если есть грязь рядом с водой
        # TODO: добавить позже

        # СМЕНА СОСТОЯНИЯ если нужно
        if WHEAT_COUNT >= WHEAT_DEPOSIT:
            STATE = 'TO_HARVEST'
            CURRENT_TARGET = HARVEST
            return {"action": "WAIT", "ms": 200, "reason": "SWITCH_TO_DEPOSIT"}
        elif SEEDS_COUNT < SEEDS_KEEP:
            STATE = 'TO_SUPPLY_SEEDS'
            CURRENT_TARGET = SUPPLY
            return {"action": "WAIT", "ms": 200, "reason": "SWITCH_TO_SUPPLY"}
        elif not harvest_spots and not plant_spots:
            # Всё посажено, ничего не созрело — ждём
            return {"action": "WAIT", "ms": 5000, "reason": "GROWING"}
        else:
            # Есть работа но нет пути — подождём
            return {"action": "WAIT", "ms": 1000, "reason": "NO_PATH"}

    # Если сундук закрыт, возвращаемся в START
    if not CHEST_OPEN and STATE in ('TO_SUPPLY_HOE', 'TO_SUPPLY_SEEDS', 'TO_HARVEST'):
        STATE = 'START'
        CURRENT_TARGET = None
        return {"action": "WAIT", "ms": 500, "reason": "CHEST_CLOSED"}

    # Основной маршрут для переходных состояний
    if CURRENT_TARGET and STATE not in ('FARMING', 'START'):
        route = build_route(world_map, pos, CURRENT_TARGET, max_steps=20, blocked_positions=BLOCKED_POSITIONS_SET)
        if route:
            return {"action": "ROUTE", "steps": route, "reason": STATE}
        blind = build_blind_route(world_map, pos, CURRENT_TARGET, blocked=False, max_dist=8)
        if blind:
            return {"action": "ROUTE", "steps": blind, "reason": "BLIND"}
            
    return {"action": "WAIT", "ms": 1000, "reason": "IDLE"}

if __name__ == "__main__":
    print("[PY] Smart Farmer started", file=sys.stderr)
    sys.stderr.flush()
    while True:
        try:
            line = sys.stdin.readline()
            if not line:
                time.sleep(0.1)
                continue
            data = json.loads(line.strip())
            result = think(data)
            if result is not None:
                LAST_COMMAND = result
                LAST_COMMAND_TIME = time.time()
                print(json.dumps(result))
                sys.stdout.flush()
        except Exception as e:
            print(f"[PY] Error: {e}", file=sys.stderr)
            traceback.print_exc(file=sys.stderr)
            time.sleep(1)
