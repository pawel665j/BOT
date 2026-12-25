#!/usr/bin/env python3
"""
RESOURCE MODULE — Модуль добычи ресурсов (v4).
Логика поиска, подхода, копания и сбора руды, дерева, камня.
С поддержкой get_utility_score() и execute() для Utility AI.
Добавлено: tool equip, разные типы ресурсов, pre-condition validation.
"""
import math
from knowledge import knowledge

# --- КОНФИГУРАЦИЯ ДОБЫЧИ ---
MINING_REACH = 5

# =========================================================================
# UTILITY AI INTERFACE
# =========================================================================

def get_utility_score(state):
    """
    Возвращает Utility Score (0.0-1.0) для resource модуля.
    Основан на заполненности инвентаря и наличии целей.
    """
    inventory = state.get("inventory", {})
    total_items = sum(inventory.values())
    # 36 слотов * 64 = 2304 максимум, но мы используем порог 500
    fill_ratio = min(total_items / 500.0, 1.0)
    
    # Если инвентарь полон (>80%) — снижаем приоритет добычи
    if fill_ratio > 0.8:
        return 0.2  # Низкий приоритет — нужно разгружать
    
    # Базовый score: всегда хотим добывать ресурсы (если инвентарь не полон)
    # Но не слишком высокий, чтобы не блокировать survival
    return max(0.3, fill_ratio)

def execute(state, world_map, resource_type=None):
    """
    Выполняет добычу ресурса с pre-condition validation.
    Возвращает: dict (команда) или "REPLAN".
    """
    # Определяем тип ресурса автоматически, если не указан
    if resource_type is None:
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
        result = world_map.find_nearest(pos, target, max_dist=64)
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
                    below_name = None
                    for name, bid in world_map.block_names.items():
                        if bid == below[0]:
                            below_name = name
                            break
                    if below_name and (below_name.endswith("_log") or below_name.endswith("_stem")):
                        lowest_y -= 1
                    elif below_name == 'air':
                        lowest_y -= 1  # Пропускаем air (дерево на лианах)
                    else:
                        # Нашли не-log и не-air — это основание
                        break
                # lowest_y теперь указывает на НИЖНИЙ log (или на air под ним)
                # Но нам нужен самый нижний log, а не air под ним
                # Поднимаемся вверх пока не найдём log
                while lowest_y < 320:
                    check = world_map.get_block(x, lowest_y, z)
                    if check is None:
                        break
                    check_name = None
                    for name, bid in world_map.block_names.items():
                        if bid == check[0]:
                            check_name = name
                            break
                    if check_name and (check_name.endswith("_log") or check_name.endswith("_stem")):
                        y = lowest_y  # Нашли нижний log!
                        break
                    lowest_y += 1
            
            # Проверка: цель не слишком высоко/низко относительно бота?
            py = pos.get("y", 64)
            if abs(y - py) > 10:
                continue
            
            # Пересчитываем расстояние до основания
            dist = ((x - pos["x"])**2 + (y - pos["y"])**2 + (z - pos["z"])**2)**0.5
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
    
    dist = math.sqrt((pos['x'] - bx)**2 + (pos['y'] - by)**2 + (pos['z'] - bz)**2)
    if dist > MINING_REACH:
        # Подходим к блоку СБОКУ, не внутрь него
        # Выбираем соседнюю точку на той же высоте что и бот
        target_y = int(pos['y'])
        # Смещаемся на 1 блок от дерева (сбоку)
        dx = bx - pos['x']
        dz = bz - pos['z']
        # Нормализуем
        length = math.sqrt(dx**2 + dz**2) if (dx**2 + dz**2) > 0 else 1
        # Цель: рядом с деревом, но не внутри
        approach_x = bx + (dx / length) * 1.5  # Сбоку от дерева
        approach_z = bz + (dz / length) * 1.5
        return {
            "action": "ROUTE",
            "steps": [{"x": approach_x, "y": target_y, "z": approach_z}],
            "reason": f"Approaching block at {bx},{by},{bz}"
        }
    return {
        "action": "DIG",
        "x": bx, "y": by, "z": bz,
        "reason": f"Mining block at {bx},{by},{bz}"
    }

def check_inventory_full(state, threshold=0.8):
    """Проверка заполненности инвентаря."""
    inventory = state.get("inventory", {})
    occupied_slots = sum(math.ceil(count / 64) for count in inventory.values())
    fill_ratio = occupied_slots / 36
    return fill_ratio >= threshold
