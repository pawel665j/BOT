#!/usr/bin/env python3
"""
RESOURCE MODULE — Модуль добычи ресурсов (v4).
Логика поиска, подхода, копания и сбора руды, дерева, камня.
С поддержкой get_utility_score() и execute() для Utility AI.
Добавлено: tool equip, разные типы ресурсов, pre-condition validation.
"""
import math
import time
from knowledge import knowledge

# --- КОНФИГУРАЦИЯ ДОБЫЧИ ---
MINING_REACH = 5
LOOT_RADIUS = 12  # Радиус подбора выпавших вещей

# Время, до которого игнорируем лут, чтобы дать игре подобрать предмет
_LOOT_WAIT_UNTIL = 0

# =========================================================================
# UTILITY AI INTERFACE
# =========================================================================

def get_utility_score(state):
    """
    Возвращает Utility Score (0.0-1.0) для resource модуля.
    Основан на заполненности инвентаря и наличии целей.
    """
    pos = state.get("pos", {})
    y = pos.get("y", 64)
    
    # Если бот глубоко под землёй (в норе) — не добываем
    if y < 50:
        return 0.0
    
    inventory = state.get("inventory", {})
    
    # 1. Если рядом валяется лут — это самый высокий приоритет (нужно забрать своё)
    nearby_loot = _find_nearby_loot(state)
    if nearby_loot:
        return 0.85

    total_items = sum(inventory.values())
    # 36 слотов * 64 = 2304 максимум, но мы используем порог 500
    fill_ratio = min(total_items / 500.0, 1.0)
    
    # Если инвентарь полон (>80%) — снижаем приоритет добычи
    if fill_ratio > 0.8:
        return 0.2  # Низкий приоритет — нужно разгружать
    
    # Динамический порог: если ломаем рукой, нам нужно всего чуть-чуть
    has_mining_tool = knowledge.has_any_tool("mining", inventory)
    log_count = sum(inventory.get(log, 0) for log in knowledge.get_logs())
    
    # Если нет инструментов, лимит — 5 бревен (хватит на старт)
    # Если есть инструменты, лимит можно поднять до 16-20
    limit = 20 if has_mining_tool else 5
    
    if log_count >= limit:
        # Достаточно для текущей стадии — резко снижаем приоритет
        return 0.15
    
    # Базовый score: всегда хотим добывать ресурсы (если инвентарь не полон)
    # Но не слишком высокий, чтобы не блокировать survival
    return max(0.3, fill_ratio)

def execute(state, world_map, resource_type=None):
    """
    Выполняет добычу ресурса с pre-condition validation.
    Возвращает: dict (команда) или "REPLAN".
    """
    global _LOOT_WAIT_UNTIL
    now = time.time()
    
    # Если бот уже движется по маршруту — не спамим новыми ROUTE, дожидаемся прибытия
    if state.get('route_in_progress') or state.get('moving'):
        return {"action": "WAIT", "ms": 500, "reason": "RESOURCE_WAIT_FOR_ARRIVAL"}
    
    # Определяем тип ресурса автоматически, если не указан
    if resource_type is None:
        # Сначала проверяем лут на земле
        loot = _find_nearby_loot(state)
        if loot:
            lp = loot.get("pos", {})
            bp = state.get("pos", {})
            dist = math.sqrt((lp.get("x", 0) - bp.get("x", 0))**2 +
                             (lp.get("y", 0) - bp.get("y", 0))**2 +
                             (lp.get("z", 0) - bp.get("z", 0))**2)
            if dist < 2.5:
                # Уже вплотную — даём игре время подобрать предмет
                _LOOT_WAIT_UNTIL = now + 2.0
                return {"action": "WAIT", "ms": 1000, "reason": "Waiting to pick up dropped item"}
            if now < _LOOT_WAIT_UNTIL:
                return {"action": "WAIT", "ms": 500, "reason": "Loot pickup cooldown"}
            return {
                "action": "ROUTE",
                "steps": [{"x": lp["x"], "y": lp["y"], "z": lp["z"]}],
                "reason": f"Picking up dropped item: {loot.get('name', 'loot')}"
            }
            
        resource_type = _determine_resource_type(state)
    
    # Pre-condition: есть ли цель для добычи?
    target = find_resource(state, world_map, resource_type)
    if not target:
        return None  # Нет цели — не REPLAN, просто пропускаем модуль
    
    # Pre-condition: есть ли инструмент?
    if resource_type == "wood":
        action_type = "woodcutting"
    elif resource_type in ["stone", "ore"]:
        action_type = "mining"
    else:
        action_type = "digging"
    
    best_tool = knowledge.get_best_tool(action_type, state.get("inventory", {}), state.get("equipped"))
    
    # КРИТИЧЕСКАЯ ПРОВЕРКА: Не копать камень/руду без кирки!
    if action_type == "mining" and not best_tool:
        if state.get("equipped") is not None:
             return {"action": "EQUIP", "item": None, "reason": "Unequipping to stop hand-mining stone"}
        return "REPLAN"

    # Pre-condition: достаточно ли места в инвентаре?
    if check_inventory_full(state, threshold=0.95):
        return None  # Инвентарь полон — не REPLAN, base разберётся
    
    # Выполняем добычу
    result = mine_block(state, world_map, target)
    
    # Если нужно экипировать инструмент — добавляем EQUIP перед DIG
    if best_tool and state.get("equipped") != best_tool:
        # Возвращаем EQUIP первым, затем DIG
        # Но execute должен вернуть одно действие. 
        # Делаем через последовательность: core.py вызовет execute снова после EQUIP
        return {
            "action": "EQUIP",
            "item": best_tool,
            "reason": f"Equipping {best_tool} for {resource_type}"
        }
    
    return result

def _find_nearby_loot(state):
    """Ищет ближайшие выпавшие предметы (entities с типом item)."""
    entities = state.get("entities", [])
    pos = state.get("pos", {})
    
    items = []
    for e in entities:
        # В Mineflayer выпавшие предметы часто имеют имя 'item' или поле is_item
        if e.get("name") == "item" or e.get("type") == "item" or "dropped" in e.get("name", ""):
            ep = e.get("pos", {})
            dist = math.sqrt((ep.get("x",0)-pos["x"])**2 + (ep.get("z",0)-pos["z"])**2)
            if dist < LOOT_RADIUS:
                items.append((dist, e))
    
    if items:
        items.sort(key=lambda x: x[0])
        return items[0][1]
    return None

def _determine_resource_type(state):
    """Определяет, какой ресурс нужно добывать на основе текущего состояния."""
    inventory = state.get("inventory", {})
    
    # Приоритет: камень (если есть деревянная кирка) → дерево (если нет инструментов)
    if "wooden_pickaxe" in inventory or "stone_pickaxe" in inventory:
        # Проверяем, нужен ли камень
        if inventory.get("cobblestone", 0) < 16:
            return "stone"
        if inventory.get("stone", 0) < 16:
            return "stone"
    
    # По умолчанию — дерево
    return "wood"

# =========================================================================
# CORE API
# =========================================================================

def find_resource(state, world_map, resource_type):
    """Поиск ближайшего ресурса указанного типа."""
    pos = state["pos"]
    if resource_type == "wood":
        targets = ["oak_log", "spruce_log", "birch_log", "jungle_log",
                   "acacia_log", "dark_oak_log", "mangrove_log", "cherry_log",
                   "pale_oak_log", "crimson_stem", "warped_stem"]
    elif resource_type == "stone":
        targets = ["stone", "cobblestone", "deepslate", "cobbled_deepslate"]
    elif resource_type == "ore":
        targets = knowledge.get_category_items("ORES")
    else:
        targets = [resource_type]
    
    nearest = None
    best_dist = float('inf')
    for target in targets:
        result = world_map.find_nearest(pos, target, max_dist=120)
        if result:
            x, y, z, dist = result
            # Для дерева: ищем НИЖНИЙ log в колонке
            if resource_type == "wood" or target.endswith("_log") or target.endswith("_stem"):
                # Спускаемся вниз, находим все log в колонке
                lowest_y = y
                while lowest_y > -64:
                    below = world_map.get_block(x, lowest_y - 1, z)
                    if below is None:
                        break
                    try:
                        below_name = world_map.get_block_name(below[0])
                    except:
                        below_name = 'air'
                        
                    if below_name in knowledge.get_logs():
                        lowest_y -= 1
                    elif below_name == 'air' or below_name.endswith('_leaves') or 'vine' in below_name:
                        lowest_y -= 1  # Пропускаем air, листву, лианы
                    else:
                        # Нашли не-log и не-air/листья — это основание
                        break
                # lowest_y теперь указывает на НИЖНИЙ log (или на air под ним)
                # Но нам нужен самый нижний log, а не air под ним
                # Поднимаемся вверх пока не найдём log
                while lowest_y < 320:
                    check = world_map.get_block(x, lowest_y, z)
                    if check is None:
                        break
                    check_name = None
                    if world_map.get_block_name(check[0]) in knowledge.get_logs():
                        y = lowest_y  # Нашли нижний log!
                        break
                    lowest_y += 1
            
            # Проверка: цель не слишком высоко/низко относительно бота?
            py = pos.get("y", 64)
            if abs(y - py) > 10:
                continue
            
            # Пересчитываем расстояние до основания
            dist = ((x - pos["x"])**2 + (y - pos["y"])**2 + (z - pos["z"])**2)**0.5

            # ШТРАФ ЗА ВОДУ: Проверяем, нет ли воды между ботом и целью.
            # Если есть, искусственно завышаем дистанцию, чтобы бот не плавал зря.
            if _is_water_path(world_map, pos, (x, y, z)):
                dist *= 5.0 

            if dist < best_dist:
                best_dist = dist
                nearest = (x, y, z)
    return nearest

def mine_block(state, world_map, block_pos):
    """Подготовка к копанию блока."""
    pos = state["pos"]
    bx, by, bz = block_pos
    
    # Pre-condition: проверяем что блок всё ещё существует в карте
    block = world_map.get_block(bx, by, bz)
    if block is None or block[0] == 0:
        return "REPLAN"  # Блок исчез — нужен новый план
    
    # Проверяем, что это дерево (log)
    block_name = world_map.get_block_name(block[0]) if block else ''
    is_tree = block_name.endswith('_log') or block_name.endswith('_stem')
    
    # Вечером/ночью не лезем высоко на деревья/камни — остаёмся на доступной высоте
    if abs(by - pos['y']) > 1 and state.get('time', 0) >= 12000:
        return {"action": "WAIT", "ms": 1000, "reason": "RESOURCE_EVENING_NO_HIGH_TARGETS"}
    
    dist = math.sqrt((pos['x'] - bx)**2 + (pos['y'] - by)**2 + (pos['z'] - bz)**2)
    
    # Если бот далеко (>4.5 блоков) — подходим вплотную
    if dist > 4.5:
        # Подходим к блоку вплотную (0.5 блока от него)
        dx = bx - pos['x']
        dz = bz - pos['z']
        length = math.sqrt(dx**2 + dz**2) if (dx**2 + dz**2) > 0 else 1
        # Цель: вплотную к блоку (0.5 блока от центра)
        approach_x = bx - (dx / length) * 0.5
        approach_z = bz - (dz / length) * 0.5
        # Высота: подходим на уровень цели, чтобы pathfinder мог подняться/спуститься
        target_y = by
        return {
            "action": "ROUTE",
            "steps": [{"x": approach_x, "y": target_y, "z": approach_z}],
            "reason": f"Approaching block at {bx},{by},{bz} (dist={dist:.1f})"
        }
    
    # Бот вплотную — проверяем можем ли достать блок
    py = pos.get("y", 64)
    height_diff = by - py
    
    # Если блок выше чем на 3.5 блока — нужно подняться
    # НО: для дерева просто подходим ближе к стволу
    if height_diff > 3.5 and not is_tree:
        inventory = state.get("inventory", {})
        # Ищем любой "мусорный" блок для подставки
        scaffold = _find_scaffolding_block(inventory)
        if scaffold:
            return {
                "action": "PLACE",
                "x": int(pos["x"]), "y": int(pos["y"]) - 1, "z": int(pos["z"]),
                "item": scaffold,
                "face": 1, # Ставим под себя (нужен прыжок в JS)
                "jump": True,
                "reason": "Pillaring up to reach high block"
            }
    
    # Бот вплотную — ломаем блок
    return {
        "action": "DIG",
        "x": bx, "y": by, "z": bz,
        "reason": f"Mining block at {bx},{by},{bz}"
    }

def _is_water_path(world_map, start, end):
    """Проверяет, есть ли вода на прямой линии к цели."""
    dx = end[0] - start["x"]
    dz = end[2] - start["z"]
    steps = int(math.sqrt(dx**2 + dz**2))
    if steps == 0: return False
    
    for i in range(1, steps):
        tx = int(start["x"] + (dx / steps) * i)
        tz = int(start["z"] + (dz / steps) * i)
        # Проверяем уровень ног и уровень земли
        for ty in [int(start["y"]), int(start["y"]) - 1, int(start["y"]) + 1]:
            block = world_map.get_block(tx, ty, tz)
            if block:
                name = world_map.get_block_name(block[0])
                if "water" in name:
                    return True
    return False

def _find_scaffolding_block(inventory):
    """Ищет блоки для временных подставок."""
    candidates = ["dirt", "cobblestone", "netherrack", "sand", "gravel"]
    for c in candidates:
        if inventory.get(c, 0) > 0:
            return c
    return None

def check_inventory_full(state, threshold=0.8):
    """Проверка заполненности инвентаря."""
    inventory = state.get("inventory", {})
    occupied_slots = sum(math.ceil(count / 64) for count in inventory.values())
    fill_ratio = occupied_slots / 36
    return fill_ratio >= threshold
