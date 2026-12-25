#!/usr/bin/env python3
"""
FARMER — Логика фермера.
Работа с полем: сканирование, определение пригодности блоков, поиск задач.
"""

import time

WHEAT_ID = 191
FARMLAND_ID = 192


def scan_field(world_map, field_bounds):
    """
    Сканирует поле. Возвращает (harvest_spots, plant_spots).
    harvest_spots — созревшая пшеница (y=field['y']).
    plant_spots — пустой farmland для посадки (y=field['y']).
    """
    harvest_spots = []
    plant_spots = []
    y = field_bounds['y']
    for x in range(field_bounds['x_min'], field_bounds['x_max'] + 1):
        for z in range(field_bounds['z_min'], field_bounds['z_max'] + 1):
            block = world_map.get_block(x, y, z)
            if block and block[0] == WHEAT_ID and block[1] >= 7:
                harvest_spots.append((x, y, z))
            elif block and block[0] == FARMLAND_ID:
                plant_spots.append((x, y, z))
            elif not block or block[0] == 0:
                below = world_map.get_block(x, y - 1, z)
                if below and below[0] == FARMLAND_ID:
                    plant_spots.append((x, y, z))
    return harvest_spots, plant_spots


def is_workable(world_map, x, y, z):
    """
    Можно ли работать на этом блоке?
    - Не workable если над блоком препятствие (компостница, камень, забор)
    - Не workable если блок = вода, камень, и т.д.
    """
    block = world_map.get_block(x, y, z)
    if block:
        bid = block[0]
        name = world_map.block_names.get(bid, '')
        if bid == 0:
            pass
        elif bid == FARMLAND_ID:
            pass
        elif bid == WHEAT_ID:
            pass
        elif 'water' in name or 'stone' in name or 'cobble' in name or 'bedrock' in name:
            return False
        elif 'compost' in name:
            return False

    above = world_map.get_block(x, y + 1, z)
    if above:
        bid = above[0]
        name = world_map.block_names.get(bid, '')
        if bid != 0:
            if 'compost' in name or 'chest' in name or 'stone' in name:
                return False
            if 'fence' in name and 'gate' not in name:
                return False

    below = world_map.get_block(x, y - 1, z)
    if below:
        bid = below[0]
        name = world_map.block_names.get(bid, '')
        if bid == FARMLAND_ID:
            return True
        if 'dirt' in name or 'grass' in name:
            return True

    return True


def find_workable_spots(world_map, field_bounds):
    """
    Находит все точки поля где можно работать.
    Возвращает список (x, y, z, action) где action = 'harvest'|'plant'|'hoe'
    """
    result = []
    y = field_bounds['y']
    for x in range(field_bounds['x_min'], field_bounds['x_max'] + 1):
        for z in range(field_bounds['z_min'], field_bounds['z_max'] + 1):
            if not is_workable(world_map, x, y, z):
                continue
            block = world_map.get_block(x, y, z)
            if block and block[0] == WHEAT_ID and block[1] >= 7:
                result.append((x, y, z, 'harvest'))
            elif (block and block[0] == FARMLAND_ID) or (not block or block[0] == 0):
                below = world_map.get_block(x, y - 1, z)
                if below and below[0] == FARMLAND_ID:
                    result.append((x, y, z, 'plant'))
                elif below and below[0] in (8, 9):
                    has_water = False
                    for dx, dz in [(-1, 0), (1, 0), (0, -1), (0, 1)]:
                        w = world_map.get_block(x + dx, y, z + dz)
                        if w and w[0] == 35:
                            has_water = True
                            break
                    if has_water:
                        result.append((x, y, z, 'hoe'))
    return result


def pick_next_farming_action(world_map, pos, field_bounds, inventory, equipped_item,
                             recent_actions, seeds_keep, wheat_deposit):
    """
    Определяет следующее действие в режиме FARMING.
    Возвращает dict с action или None если работы нет.
    """
    harvest_spots, plant_spots = scan_field(world_map, field_bounds)
    seeds_count = inventory.get('wheat_seeds', 0)
    wheat_count = inventory.get('wheat', 0)

    # СБОР УРОЖАЯ — приоритет
    if harvest_spots:
        best = min(harvest_spots, key=lambda s: abs(pos['x'] - s[0]) + abs(pos['z'] - s[2]))
        hx, hy, hz = best
        dist = ((pos['x'] - hx) ** 2 + (pos['z'] - hz) ** 2) ** 0.5
        if dist < 2.5:
            return {'action': 'DIG', 'x': hx, 'y': hy, 'z': hz, 'reason': 'HARVEST'}
        else:
            return {'action': 'GOTO', 'target': {'x': hx, 'y': hy, 'z': hz}, 'reason': 'HARVEST'}

    # ПОСАДКА
    if seeds_count > 0 and plant_spots:
        now = time.time()
        # Чистим старые записи
        for k in list(recent_actions.keys()):
            if now - recent_actions[k] > 30:
                del recent_actions[k]

        for spot in sorted(plant_spots, key=lambda s: abs(pos['x'] - s[0]) + abs(pos['z'] - s[2])):
            if spot not in recent_actions or now - recent_actions[spot] > 5:
                px, py, pz = spot
                if not is_workable(world_map, px, py, pz):
                    continue
                dist = ((pos['x'] - px) ** 2 + (pos['z'] - pz) ** 2) ** 0.5
                if dist < 2.5:
                    if equipped_item != 'wheat_seeds':
                        return {'action': 'EQUIP', 'item': 'wheat_seeds', 'reason': 'EQUIP_SEEDS'}
                    recent_actions[spot] = now
                    return {'action': 'PLACE', 'x': px, 'y': py, 'z': pz, 'face': 1, 'reason': 'PLANT'}
                else:
                    return {'action': 'GOTO', 'target': {'x': px, 'y': py, 'z': pz}, 'reason': 'PLANT'}

    # Проверяем нужно ли уйти
    if wheat_count >= wheat_deposit:
        return {'action': 'SWITCH_STATE', 'new_state': 'TO_HARVEST', 'reason': 'SWITCH_TO_DEPOSIT'}
    elif seeds_count < seeds_keep:
        return {'action': 'SWITCH_STATE', 'new_state': 'TO_SUPPLY_SEEDS', 'reason': 'SWITCH_TO_SUPPLY'}
    elif not harvest_spots and not plant_spots:
        return {'action': 'WAIT', 'ms': 5000, 'reason': 'GROWING'}
    else:
        return {'action': 'WAIT', 'ms': 1000, 'reason': 'NO_WORK'}


def decide_start_state(inventory, seeds_keep, wheat_deposit):
    """
    Определяет начальное состояние на основе инвентаря.
    Возвращает (state_name, target_key) где target_key = 'supply'|'harvest'|None.
    """
    seeds_count = inventory.get('wheat_seeds', 0)
    wheat_count = inventory.get('wheat', 0)
    hoe_count = sum(inventory.get(h, 0) for h in ['wooden_hoe', 'stone_hoe', 'iron_hoe', 'diamond_hoe'])
    hoe_available = hoe_count > 0

    if hoe_count > 1:
        return 'TO_HARVEST_DEPOSIT_HOE', 'harvest'
    if not hoe_available:
        return 'TO_SUPPLY_HOE', 'supply'
    if seeds_count < seeds_keep:
        return 'TO_SUPPLY_SEEDS', 'supply'
    if wheat_count >= wheat_deposit:
        return 'TO_HARVEST', 'harvest'
    return 'TO_FIELD', None


def get_hoe_to_withdraw(chest_items):
    """Выбирает лучшую мотыгу из сундука."""
    for h in ['diamond_hoe', 'iron_hoe', 'stone_hoe', 'wooden_hoe']:
        if h in chest_items and chest_items[h] > 0:
            return h
    return None


def get_hoe_to_deposit(inventory):
    """Выбирает мотыгу для сдачи (лишние)."""
    hoe_count = sum(inventory.get(h, 0) for h in ['wooden_hoe', 'stone_hoe', 'iron_hoe', 'diamond_hoe'])
    if hoe_count <= 1:
        return None, 0
    for h in ['diamond_hoe', 'iron_hoe', 'stone_hoe', 'wooden_hoe']:
        cnt = inventory.get(h, 0)
        if cnt > 1:
            return h, cnt - 1
        elif cnt == 1 and hoe_count > 1:
            return h, 1
    return None, 0
