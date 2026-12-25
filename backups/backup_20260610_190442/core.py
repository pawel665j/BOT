#!/usr/bin/env python3
"""
CORE — Оркестратор.
Получает состояние от JS, обновляет карту и инвентарь.
Решает куда идти, что делать. Знает всё: карту, конфиг, инвентарь.
"""
import sys
import json
import os
import time
import traceback

if hasattr(sys.stdin, 'reconfigure'):
    sys.stdin.reconfigure(encoding='utf-8')
    sys.stdout.reconfigure(encoding='utf-8')

from backups.hlam.map_core import WorldMap
from step import build_route, build_blind_route, add_blocked_position, can_stand_at, clear_blocked_positions, block_coord
from modules.farmer import (
    scan_field, find_workable_spots, is_workable,
    pick_next_farming_action, decide_start_state,
    get_hoe_to_withdraw, get_hoe_to_deposit,
    WHEAT_ID, FARMLAND_ID
)

world_map = WorldMap()

# === КОНФИГ ===
config_path = os.path.join(os.path.dirname(__file__), 'config.json')
try:
    with open(config_path, 'r', encoding='utf-8') as f:
        raw = json.load(f)
    config = {}
    for k, v in raw.items():
        ck = k.strip()
        if isinstance(v, dict):
            config[ck] = {sk.strip(): sv for sk, sv in v.items()}
        else:
            config[ck] = v
except Exception as e:
    print(f"[CORE] Config error: {e}", file=sys.stderr)
    config = {}

if not config:
    print("[CORE] FATAL: config.json not found or empty", file=sys.stderr)
    sys.exit(1)

CHESTS = config.get('CHESTS')
if not CHESTS:
    print("[CORE] FATAL: CHESTS section missing in config.json", file=sys.stderr)
    sys.exit(1)

SUPPLY = CHESTS.get('supply')
HARVEST = CHESTS.get('harvest')
if not SUPPLY or not HARVEST:
    print("[CORE] FATAL: supply or harvest chest missing in config.json", file=sys.stderr)
    sys.exit(1)

FIELD = config.get('FIELD_BOUNDS')
if not FIELD:
    print("[CORE] FATAL: FIELD_BOUNDS missing in config.json", file=sys.stderr)
    sys.exit(1)

LOGIC = config.get('LOGIC', {})
SEEDS_KEEP = LOGIC.get('SEEDS_KEEP_MINIMUM', 10)
WHEAT_DEPOSIT = LOGIC.get('WHEAT_DEPOSIT_LIMIT', 32)

# === СОСТОЯНИЕ ===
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

LAST_COMMAND = None
LAST_COMMAND_TIME = 0
LAST_CHEST_OPEN_TIME = 0
RECENT_ACTIONS = {}


def update_inventory(data):
    global INVENTORY, EQUIPPED_ITEM, WHEAT_COUNT, SEEDS_COUNT, HOE_AVAILABLE
    INVENTORY = data.get('inventory', {})
    EQUIPPED_ITEM = data.get('equipped_item')
    WHEAT_COUNT = INVENTORY.get('wheat', 0)
    SEEDS_COUNT = INVENTORY.get('wheat_seeds', 0)
    HOE_AVAILABLE = any(h in INVENTORY for h in ['wooden_hoe', 'stone_hoe', 'iron_hoe', 'diamond_hoe'])


def update_map(data):
    chunks = data.get('chunks')
    changed = False
    if chunks:
        for chunk in chunks:
            blocks = [(b['x'], b['y'], b['z'], b['id'], b['metadata']) for b in chunk['blocks']]
            if world_map.update_chunk({"cx": chunk['cx'], "cy": chunk['cy'], "cz": chunk['cz'], "blocks": blocks}):
                changed = True
    # Fallback для старого формата (один chunk)
    chunk = data.get('chunk')
    if chunk:
        blocks = [(b['x'], b['y'], b['z'], b['id'], b['metadata']) for b in chunk['blocks']]
        if world_map.update_chunk({"cx": chunk['cx'], "cy": chunk['cy'], "cz": chunk['cz'], "blocks": blocks}):
            changed = True
    if changed:
        world_map.save()


def is_stuck(bot_pos, current_cmd_type):
    global LAST_BOT_POS, STUCK_COUNT
    if current_cmd_type in ('WAIT', 'DIG', 'PLACE', 'EQUIP'):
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


def is_close(p1, p2, dist=2.5):
    return abs(p1['x'] - p2['x']) < dist and abs(p1['z'] - p2['z']) < dist and abs(p1['y'] - p2['y']) < dist


def go_to(target, reason):
    """Построить маршрут к цели."""
    route = build_route(world_map, pos, target, max_steps=50, blocked_positions=BLOCKED_POSITIONS_SET)
    if route:
        return {"action": "ROUTE", "steps": route, "reason": reason}
    blind = build_blind_route(world_map, pos, target, blocked=False, max_dist=20)
    if blind:
        return {"action": "ROUTE", "steps": blind, "reason": f"BLIND_{reason}"}
    return {"action": "WAIT", "ms": 1000, "reason": f"NO_PATH_{reason}"}


def think(data):
    global STATE, CURRENT_TARGET, CONSECUTIVE_STUCK, BLOCKED_POSITIONS_SET
    global CHEST_OPEN, CHEST_ITEMS, LAST_COMMAND, LAST_COMMAND_TIME
    global RECENT_ACTIONS, LAST_CHEST_OPEN_TIME, pos

    if data.get('map_only', False):
        update_map(data)
        return None

    update_map(data)
    update_inventory(data)

    if 'chest_open' in data:
        CHEST_OPEN = data['chest_open']
        if CHEST_OPEN:
            CHEST_ITEMS = data.get('chest_items', {})
        else:
            CHEST_ITEMS = {}

    pos = data.get('bot_pos', {'x': 0, 'y': 0, 'z': 0})
    stuck_flag = data.get('stuck', False)
    route_in_progress = data.get('route_in_progress', False)

    last_cmd_type = None
    if LAST_COMMAND is not None:
        last_cmd_type = LAST_COMMAND.get('action')

    # === ОБРАБОТКА ЗАСТРЕВАНИЯ ===
    if stuck_flag or is_stuck(pos, last_cmd_type):
        CONSECUTIVE_STUCK += 1
        key = (block_coord(pos['x']), block_coord(pos['y']), block_coord(pos['z']))
        BLOCKED_POSITIONS_SET.add(key)
        add_blocked_position(pos['x'], pos['y'], pos['z'])
        blind = build_blind_route(world_map, pos, CURRENT_TARGET or SUPPLY, blocked=True, max_dist=20, blocked_positions=BLOCKED_POSITIONS_SET)
        if blind:
            return {"action": "ROUTE", "steps": blind, "reason": "ESCAPE"}
        if CONSECUTIVE_STUCK > 10:
            clear_blocked_positions()
            BLOCKED_POSITIONS_SET.clear()
            CONSECUTIVE_STUCK = 0
        return {"action": "WAIT", "ms": 1000, "reason": "STUCK_WAIT"}
    else:
        CONSECUTIVE_STUCK = 0

    # Не спамим команды если бот уже идёт
    if route_in_progress and not stuck_flag:
        if STATE not in ('FARMING', 'START', 'TO_FIELD'):
            pass
        elif STATE == 'FARMING':
            pass
        else:
            return None

    # === КОНЕЧНЫЙ АВТОМАТ ===

    # 0. START — принимаем решение
    if STATE == 'START':
        new_state, target_key = decide_start_state(INVENTORY, SEEDS_KEEP, WHEAT_DEPOSIT)
        STATE = new_state
        if target_key == 'supply':
            CURRENT_TARGET = SUPPLY
        elif target_key == 'harvest':
            CURRENT_TARGET = HARVEST
        elif target_key is None and STATE == 'TO_FIELD':
            CURRENT_TARGET = {'x': (FIELD['x_min'] + FIELD['x_max']) // 2,
                              'y': FIELD['y'],
                              'z': (FIELD['z_min'] + FIELD['z_max']) // 2}

    # 1. Сдача лишних мотыг
    if STATE == 'TO_HARVEST_DEPOSIT_HOE':
        if is_close(pos, HARVEST):
            if not CHEST_OPEN and time.time() - LAST_CHEST_OPEN_TIME > 5:
                LAST_CHEST_OPEN_TIME = time.time()
                return {"action": "CHEST_OPEN", "x": HARVEST['x'], "y": HARVEST['y'], "z": HARVEST['z']}
            hoe_name, hoe_amount = get_hoe_to_deposit(INVENTORY)
            if hoe_name is None:
                if CHEST_OPEN:
                    return {"action": "CHEST_CLOSE"}
                STATE = 'START'
                CURRENT_TARGET = None
                return {"action": "WAIT", "ms": 200, "reason": "NO_HOE_TO_DEPOSIT"}
            return {"action": "CHEST_DEPOSIT", "item": hoe_name, "amount": hoe_amount}
        else:
            return go_to(HARVEST, 'DEPOSIT_HOE')

    # 2. Поход за мотыгой
    if STATE == 'TO_SUPPLY_HOE':
        if is_close(pos, SUPPLY):
            if not CHEST_OPEN and time.time() - LAST_CHEST_OPEN_TIME > 5:
                LAST_CHEST_OPEN_TIME = time.time()
                return {"action": "CHEST_OPEN", "x": SUPPLY['x'], "y": SUPPLY['y'], "z": SUPPLY['z']}
            hoe_name = get_hoe_to_withdraw(CHEST_ITEMS)
            if hoe_name:
                return {"action": "CHEST_WITHDRAW", "item": hoe_name, "amount": 1}
            else:
                return {"action": "CHEST_CLOSE"}
        else:
            return go_to(SUPPLY, 'GO_FOR_HOE')

    # 3. Поход за семенами
    if STATE == 'TO_SUPPLY_SEEDS':
        if is_close(pos, SUPPLY):
            if not CHEST_OPEN and time.time() - LAST_CHEST_OPEN_TIME > 5:
                LAST_CHEST_OPEN_TIME = time.time()
                return {"action": "CHEST_OPEN", "x": SUPPLY['x'], "y": SUPPLY['y'], "z": SUPPLY['z']}
            if SEEDS_COUNT < SEEDS_KEEP:
                amount = min(128 - SEEDS_COUNT, SEEDS_KEEP - SEEDS_COUNT + 16)
                return {"action": "CHEST_WITHDRAW", "item": "wheat_seeds", "amount": amount}
            else:
                return {"action": "CHEST_CLOSE"}
        else:
            return go_to(SUPPLY, 'GO_FOR_SEEDS')

    # 4. Сдача урожая
    if STATE == 'TO_HARVEST':
        if is_close(pos, HARVEST):
            if not CHEST_OPEN and time.time() - LAST_CHEST_OPEN_TIME > 5:
                LAST_CHEST_OPEN_TIME = time.time()
                return {"action": "CHEST_OPEN", "x": HARVEST['x'], "y": HARVEST['y'], "z": HARVEST['z']}
            if WHEAT_COUNT > 0:
                return {"action": "CHEST_DEPOSIT", "item": "wheat", "amount": WHEAT_COUNT}
            else:
                return {"action": "CHEST_CLOSE"}
        else:
            return go_to(HARVEST, 'DEPOSIT_WHEAT')

    # 5. Движение к полю
    if STATE == 'TO_FIELD':
        center = CURRENT_TARGET
        if is_close(pos, center, dist=4):
            STATE = 'FARMING'
            CURRENT_TARGET = None
            RECENT_ACTIONS.clear()
            return {"action": "WAIT", "ms": 200, "reason": "ARRIVED"}
        else:
            return go_to(center, 'GO_TO_FIELD')

    # 6. ФАРМИНГ
    if STATE == 'FARMING':
        action = pick_next_farming_action(
            world_map, pos, FIELD, INVENTORY, EQUIPPED_ITEM,
            RECENT_ACTIONS, SEEDS_KEEP, WHEAT_DEPOSIT
        )
        if action is None:
            return {"action": "WAIT", "ms": 1000, "reason": "IDLE"}

        act = action['action']
        if act == 'SWITCH_STATE':
            STATE = action['new_state']
            if STATE == 'TO_HARVEST':
                CURRENT_TARGET = HARVEST
            elif STATE == 'TO_SUPPLY_SEEDS':
                CURRENT_TARGET = SUPPLY
            return {"action": "WAIT", "ms": 200, "reason": action['reason']}
        elif act == 'GOTO':
            return go_to(action['target'], action['reason'])
        elif act == 'DIG':
            return {"action": "DIG", "x": action['x'], "y": action['y'], "z": action['z']}
        elif act == 'PLACE':
            return {"action": "PLACE", "x": action['x'], "y": action['y'], "z": action['z'], "face": action.get('face', 1)}
        elif act == 'EQUIP':
            return {"action": "EQUIP", "item": action['item']}
        elif act == 'WAIT':
            return {"action": "WAIT", "ms": action.get('ms', 1000), "reason": action['reason']}

    # Если сундук закрыт — возвращаемся в START
    if not CHEST_OPEN and STATE in ('TO_SUPPLY_HOE', 'TO_SUPPLY_SEEDS', 'TO_HARVEST', 'TO_HARVEST_DEPOSIT_HOE'):
        STATE = 'START'
        CURRENT_TARGET = None
        return {"action": "WAIT", "ms": 500, "reason": "CHEST_CLOSED"}

    # Fallback
    if CURRENT_TARGET and STATE not in ('FARMING', 'START'):
        return go_to(CURRENT_TARGET, STATE)

    return {"action": "WAIT", "ms": 1000, "reason": "IDLE"}


if __name__ == "__main__":
    print("[CORE] Orchestrator started", file=sys.stderr)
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
            print(f"[CORE] Error: {e}", file=sys.stderr)
            traceback.print_exc(file=sys.stderr)
            time.sleep(1)
