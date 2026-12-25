#!/usr/bin/env python3
"""
BASE MODULE — Инфраструктура и логистика (v4).
Логика расстановки факелов, расширение сундуков, строительство стен.
С поддержкой get_utility_score() и execute() для Utility AI.
Добавлено: chest deposit sequence (OPEN → DEPOSIT → CLOSE), torch fix, barrel support.
"""
import math
import time
from knowledge import knowledge
from modules.shelter import _find_building_block

# --- КОНФИГУРАЦИЯ БАЗЫ ---
LIGHT_THRESHOLD = 7
BASE_RADIUS = 128

# Состояние депозита (для последовательности OPEN → DEPOSIT → CLOSE)
_deposit_state = {
    "phase": None,  # None, "opening", "depositing", "closing"
    "chest_pos": None,
    "items_to_deposit": [],
    "current_item_index": 0
}

# Состояние снятия вещей из сундука (OPEN → WITHDRAW → CLOSE)
_withdraw_state = {
    "phase": None,  # None, "opening", "withdrawing", "closing"
    "chest_pos": None,
    "items_to_withdraw": [],  # [(item_name, amount), ...]
    "current_item_index": 0,
    "reason": None  # "combat", "hunger", "tools"
}

# Память сундуков: {(x,y,z): {"items": {item: count}, "last_seen": timestamp, "name": str}}
_chest_memory = {}

def _remember_chest(pos, items):
    """Запоминаем содержимое сундука."""
    global _chest_memory
    key = (int(pos[0]), int(pos[1]), int(pos[2]))
    _chest_memory[key] = {
        "items": dict(items),
        "last_seen": time.time(),
        "name": f"chest_{key[0]}_{key[1]}_{key[2]}"
    }

def _update_chest_memory(pos, item, amount_taken):
    """Обновляем память после взятия предмета."""
    global _chest_memory
    key = (int(pos[0]), int(pos[1]), int(pos[2]))
    if key in _chest_memory:
        chest = _chest_memory[key]
        if item in chest["items"]:
            chest["items"][item] -= amount_taken
            if chest["items"][item] <= 0:
                del chest["items"][item]
        chest["last_seen"] = time.time()

def _is_chest_useful(pos, need_food, need_weapon, need_tools, need_resources):
    """Проверяем, есть ли в сундуке то, что нам нужно."""
    global _chest_memory
    key = (int(pos[0]), int(pos[1]), int(pos[2]))
    if key not in _chest_memory:
        return True  # Не знаем что внутри — проверим
    
    items = _chest_memory[key]["items"]
    
    if need_food and any(knowledge.is_food(item) for item in items):
        return True
    if need_weapon and any(w in items for w in ["wooden_sword", "stone_sword", "iron_sword", "diamond_sword", "wooden_axe", "stone_axe", "iron_axe", "diamond_axe"]):
        return True
    if need_tools and any(t in items for t in ["wooden_hoe", "stone_hoe", "iron_hoe", "wooden_shovel", "stone_shovel", "iron_shovel", "wooden_pickaxe", "stone_pickaxe", "iron_pickaxe"]):
        return True
    if need_resources and any(r in items for r in ["torch", "stick", "oak_log", "spruce_log", "birch_log", "jungle_log", "oak_planks", "dirt", "cobblestone", "wheat_seeds"]):
        return True
    
    return False  # Сундук пустой для наших нужд

def _find_best_chest(state, world_map, need_food, need_weapon, need_tools, need_resources):
    """Ищем лучший сундук (с нужными предметами, ближайший)."""
    global _chest_memory
    pos = state["pos"]
    
    # Ищем все сундуки в радиусе
    chest = world_map.find_nearest(pos, "chest", max_dist=BASE_RADIUS)
    barrel = world_map.find_nearest(pos, "barrel", max_dist=BASE_RADIUS)
    
    candidates = []
    if chest:
        candidates.append((chest[0], chest[1], chest[2]))
    if barrel:
        candidates.append((barrel[0], barrel[1], barrel[2]))
    
    # Проверяем каждый сундук
    best = None
    best_dist = float('inf')
    for cx, cy, cz in candidates:
        if _is_chest_useful((cx, cy, cz), need_food, need_weapon, need_tools, need_resources):
            dist = math.sqrt((pos["x"]-cx)**2 + (pos["y"]-cy)**2 + (pos["z"]-cz)**2)
            if dist < best_dist:
                best_dist = dist
                best = (cx, cy, cz)
    
    return best

# =========================================================================
# UTILITY AI INTERFACE
# =========================================================================

def get_utility_score(state):
    """
    Возвращает Utility Score (0.0-1.0) для base модуля.
    Высокий приоритет если нет еды, оружия, инструментов или ресурсов — лутаем сундук!
    """
    inventory = state.get("inventory", {})
    total_items = sum(inventory.values())
    fill_ratio = min(total_items / 500.0, 1.0)
    
    # Проверяем что есть в инвентаре
    has_weapon = any(w in inventory for w in ["wooden_sword", "stone_sword", "iron_sword", "diamond_sword"])
    has_food = any(knowledge.is_food(item) for item in inventory)
    has_tools = any(t in inventory for t in ["wooden_hoe", "stone_hoe", "iron_hoe", "wooden_shovel", "stone_shovel", "iron_shovel"])
    has_resources = any(r in inventory for r in ["torch", "stick", "oak_log", "spruce_log", "birch_log", "jungle_log", "oak_planks"])
    
    # ПРОВЕРКА: Если мы не знаем, где сундук, мы не хотим "желать" его найти
    # Это предотвращает бессмысленную беготню
    time_val = state.get("time", 0)
    if 12500 <= time_val <= 23500:
        return 0.0 # Ночью база спит

    known_chest = None
    world_map = state.get('world_map')
    if world_map and state.get('pos'):
        known_chest = find_chest(state, world_map)

    # Если нет чего-то важного — нужен сундук (высокий приоритет)
    missing = 0
    if not has_food: missing += 1
    if not has_weapon: missing += 1
    if not has_tools: missing += 1
    if not has_resources: missing += 1
    
    # Если сундуков не знаем — приоритет 0
    # (Для простоты здесь используем state["entities"] для поиска)
    chests_nearby = any(e.get("name") in ["chest", "barrel"] for e in state.get("entities", []))
    if not chests_nearby and missing > 0:
        need_chest = 0.1 # Очень слабое желание "вдруг найду"
    else:
        need_chest = 0.4 + missing * 0.1

    if missing == 0:
        need_chest = 0.0
    need_chest = min(need_chest, 1.0)  # Ограничиваем до 1.0
    
    # Если инвентарь полон — нужно разгрузить (но это ниже чем лут)
    deposit_score = 0.9 if fill_ratio > 0.8 else fill_ratio * 0.3
    
    return max(deposit_score, need_chest)

def execute(state, world_map):
    """
    Выполняет обслуживание базы с pre-condition validation.
    Возвращает: dict (команда) или "REPLAN".
    """
    global _deposit_state, _withdraw_state
    
    # === WITHDRAW: берём еду/оружие/инструменты/ресурсы из сундука если нужно ===
    inventory = state.get("inventory", {})
    has_weapon = any(w in inventory for w in ["wooden_sword", "stone_sword", "iron_sword", "diamond_sword",
                                               "wooden_axe", "stone_axe", "iron_axe", "diamond_axe"])
    has_food = any(knowledge.is_food(item) for item in inventory)
    has_tools = any(t in inventory for t in ["wooden_hoe", "stone_hoe", "iron_hoe", "wooden_shovel", "stone_shovel", "iron_shovel"])
    has_resources = any(r in inventory for r in ["torch", "stick", "oak_log", "spruce_log", "birch_log", "jungle_log", "oak_planks"])
    
    need_chest = not has_weapon or not has_food or not has_tools or not has_resources
    
    # Pre-condition: проверка освещенности
    torch_pos = check_light_level(state, world_map)
    if torch_pos:
        tx, ty, tz = torch_pos
        return {
            "action": "PLACE",
            "x": tx, "y": ty, "z": tz,
            "face": 1,
            "reason": "Placing torch for light"
        }
    
    # === WITHDRAW: берём еду/оружие/инструменты/ресурсы из сундука если нужно ===
    inventory = state.get("inventory", {})
    has_weapon = any(w in inventory for w in ["wooden_sword", "stone_sword", "iron_sword", "diamond_sword",
                                               "wooden_axe", "stone_axe", "iron_axe", "diamond_axe"])
    has_food = any(knowledge.is_food(item) for item in inventory)
    has_tools = any(t in inventory for t in ["wooden_hoe", "stone_hoe", "iron_hoe", "wooden_shovel", "stone_shovel", "iron_shovel"])
    has_resources = any(r in inventory for r in ["torch", "stick", "oak_log", "spruce_log", "birch_log", "jungle_log", "oak_planks"])
    
    need_chest = not has_weapon or not has_food or not has_tools or not has_resources
    
    # Если нужно взять вещи из сундука
    if need_chest and _withdraw_state["phase"] is not None:
        # Продолжаем процесс снятия
        if _withdraw_state["phase"] == "opening":
            if state.get("chest_open"):
                # Сундук открыт! Запоминаем содержимое
                chest_items = state.get("chest_items", {})
                if _withdraw_state["chest_pos"]:
                    _remember_chest(_withdraw_state["chest_pos"], chest_items)
                
                # Заполняем список на основе содержимого
                _withdraw_state["items_to_withdraw"] = _get_items_to_withdraw(
                    state, not has_food, not has_weapon, not has_tools, not has_resources
                )
                _withdraw_state["current_item_index"] = 0
                _withdraw_state["phase"] = "withdrawing"
                return _next_withdraw_action(state)
            elif state.get("chest_not_found") or state.get("chest_error"):
                _withdraw_state["phase"] = None
                _withdraw_state["chest_pos"] = None
                return "REPLAN"
            return {"action": "WAIT", "ms": 500, "reason": "Waiting for chest to open"}
        
        elif _withdraw_state["phase"] == "withdrawing":
            # Если последний withdraw успешен — продолжаем
            if state.get("chest_withdraw"):
                # Обновляем память сундука
                if _withdraw_state["chest_pos"] and _withdraw_state["current_item_index"] > 0:
                    items = _withdraw_state["items_to_withdraw"]
                    idx = _withdraw_state["current_item_index"] - 1
                    if idx < len(items):
                        item, count = items[idx]
                        _update_chest_memory(_withdraw_state["chest_pos"], item, count)
                
                # Проверяем: все предметы сняты?
                if _withdraw_state["current_item_index"] >= len(_withdraw_state["items_to_withdraw"]):
                    _withdraw_state["phase"] = "closing"
                    return {"action": "CHEST_CLOSE", "reason": "Closing chest after withdraw complete"}
                return _next_withdraw_action(state)
            elif state.get("item_not_found"):
                # Предмет не найден в сундуке — пропускаем его
                _withdraw_state["current_item_index"] += 1
                # Проверяем: все предметы обработаны?
                if _withdraw_state["current_item_index"] >= len(_withdraw_state["items_to_withdraw"]):
                    _withdraw_state["phase"] = "closing"
                    return {"action": "CHEST_CLOSE", "reason": "Closing chest after withdraw complete"}
                return _next_withdraw_action(state)
            elif state.get("chest_error"):
                _withdraw_state["phase"] = "closing"
                return {"action": "CHEST_CLOSE", "reason": "Closing chest after withdraw error"}
            # Проверяем: все предметы обработаны?
            if _withdraw_state["current_item_index"] >= len(_withdraw_state["items_to_withdraw"]):
                _withdraw_state["phase"] = "closing"
                return {"action": "CHEST_CLOSE", "reason": "Closing chest after withdraw complete"}
            return _next_withdraw_action(state)
        
        elif _withdraw_state["phase"] == "closing":
            _withdraw_state["phase"] = None
            _withdraw_state["chest_pos"] = None
            _withdraw_state["items_to_withdraw"] = []
            _withdraw_state["current_item_index"] = 0
            return {"action": "CHEST_CLOSE", "reason": "Closing chest after withdraw"}
    
    if need_chest:
        chest_pos = find_chest(state, world_map, not has_food, not has_weapon, not has_tools, not has_resources)
        if chest_pos:
            cx, cy, cz = chest_pos
            pos = state.get("pos", {})
            px, py, pz = pos.get("x", 0), pos.get("y", 0), pos.get("z", 0)
            
            # Проверяем: стоит ли бот в воде?
            bot_in_water = _is_in_water(world_map, int(px), int(py), int(pz))
            if bot_in_water:
                # Срочно выбираемся на сушу
                dry_pos = _find_nearest_dry_land(world_map, int(px), int(py), int(pz))
                if dry_pos:
                    return {
                        "action": "ROUTE",
                        "steps": [{"x": dry_pos[0], "y": dry_pos[1], "z": dry_pos[2]}],
                        "reason": "BASE_ESCAPE_WATER"
                    }
            
            # Проверяем: сундук стоит в воде?
            chest_in_water = _is_in_water(world_map, cx, cy, cz)
            if chest_in_water:
                # Ищем сухой подход к сундуку (в радиусе 3 блоков)
                approach_pos = _find_chest_approach(world_map, cx, cy, cz)
                if approach_pos:
                    ax, ay, az = approach_pos
                    dist = math.sqrt((px - ax)**2 + (py - ay)**2 + (pz - az)**2)
                    if dist > 2.0:
                        return {
                            "action": "ROUTE",
                            "steps": [{"x": ax, "y": ay, "z": az}],
                            "reason": "Approaching chest dry land"
                        }
                    # Бот на сухом подходе — открываем сундук
                    _withdraw_state["phase"] = "opening"
                    _withdraw_state["chest_pos"] = chest_pos
                    _withdraw_state["items_to_withdraw"] = []
                    _withdraw_state["current_item_index"] = 0
                    _withdraw_state["reason"] = "loot"
                    return {
                        "action": "CHEST_OPEN",
                        "x": cx, "y": cy, "z": cz,
                        "reason": "Opening chest from dry approach"
                    }
                else:
                    # Нет сухого подхода — строим мост
                    bridge_pos = _find_bridge_position(world_map, int(px), int(py), int(pz), cx, cy, cz)
                    if bridge_pos:
                        bx, by, bz = bridge_pos
                        # Ставим блок под ноги
                        block_item = _find_building_block(inventory)
                        if block_item:
                            return {
                                "action": "PLACE",
                                "x": bx, "y": by, "z": bz,
                                "face": 0,
                                "item": block_item,
                                "reason": "Building bridge to chest"
                            }
            
            # Обычный путь: сундук на суше
            dist = math.sqrt((px - cx)**2 + (py - cy)**2 + (pz - cz)**2)
            if dist > 3.0:
                return {
                    "action": "ROUTE",
                    "steps": [{"x": cx, "y": cy, "z": cz}],
                    "reason": "Approaching chest for loot"
                }
            # Бот рядом — открываем сундук
            _withdraw_state["phase"] = "opening"
            _withdraw_state["chest_pos"] = chest_pos
            _withdraw_state["items_to_withdraw"] = []
            _withdraw_state["current_item_index"] = 0
            _withdraw_state["reason"] = "loot"
            return {
                "action": "CHEST_OPEN",
                "x": cx, "y": cy, "z": cz,
                "reason": "Opening chest to loot items"
            }
        else:
            return None
    
    # === DEPOSIT: разгружаем инвентарь если полон ===
    if check_inventory_full(state, threshold=0.8):
        # Продолжаем или начинаем последовательность депозита
        if _deposit_state["phase"] is None:
            chest_pos = find_chest(state, world_map)
            if chest_pos:
                cx, cy, cz = chest_pos
                _deposit_state["phase"] = "opening"
                _deposit_state["chest_pos"] = chest_pos
                # Определяем, что депозитить (всё кроме инструментов и еды)
                _deposit_state["items_to_deposit"] = _get_items_to_deposit(state)
                _deposit_state["current_item_index"] = 0
                return {
                    "action": "CHEST_OPEN",
                    "x": cx, "y": cy, "z": cz,
                    "reason": "Opening chest to deposit items"
                }
            return "REPLAN"  # Нет сундука — нужно найти или построить
        
        elif _deposit_state["phase"] == "opening":
            # Ждём открытия сундука (JS пришлёт chest_open)
            if state.get("chest_open"):
                _deposit_state["phase"] = "depositing"
                return _next_deposit_action(state)
            elif state.get("chest_not_found") or state.get("chest_error"):
                # Сундук не найден или ошибка — сбрасываем
                _deposit_state["phase"] = None
                _deposit_state["chest_pos"] = None
                return "REPLAN"
            # Ещё ждём открытия
            return {"action": "WAIT", "ms": 500, "reason": "Waiting for chest to open"}
        
        elif _deposit_state["phase"] == "depositing":
            return _next_deposit_action(state)
        
        elif _deposit_state["phase"] == "closing":
            # Закрываем сундук и сбрасываем состояние
            _deposit_state["phase"] = None
            _deposit_state["chest_pos"] = None
            _deposit_state["items_to_deposit"] = []
            _deposit_state["current_item_index"] = 0
            return {
                "action": "CHEST_CLOSE",
                "reason": "Closing chest after deposit"
            }
    
    # Если инвентарь не полон — сбрасываем состояние депозита
    if _deposit_state["phase"] is not None:
        _deposit_state["phase"] = None
        _deposit_state["chest_pos"] = None
        _deposit_state["items_to_deposit"] = []
        _deposit_state["current_item_index"] = 0
    
    # Если withdraw завершён — сбрасываем
    if _withdraw_state["phase"] is None and _withdraw_state["items_to_withdraw"]:
        _withdraw_state["items_to_withdraw"] = []
        _withdraw_state["current_item_index"] = 0
    
    return None

def _get_items_to_deposit(state):
    """Определяет, какие предметы депозитить (всё кроме инструментов, еды, оружия)."""
    inventory = state.get("inventory", {})
    keep_items = set()
    
    # Инструменты
    keep_items.update(knowledge.get_category_items("mining_tools")) # Предполагаем, что такие категории будут в JSON
    keep_items.update(knowledge.get_category_items("woodcutting_tools"))
    keep_items.update(knowledge.get_category_items("digging_tools"))
    
    # Оружие
    keep_items.update(knowledge.get_category_items("WEAPONS"))
    
    # Еда (но не ядовитая)
    for food_item in knowledge.data.get("food_stats", {}):
        if not knowledge.data["food_stats"][food_item].get("poisonous", False):
            keep_items.add(food_item)
    # Факелы
    keep_items.add("torch")
    
    # Палки и доски (для крафта)
    keep_items.add("stick")
    keep_items.add("oak_planks")
    
    to_deposit = []
    for item, count in inventory.items():
        if item not in keep_items:
            to_deposit.append((item, count))
    
    return to_deposit

def _next_deposit_action(state):
    """Возвращает следующее действие депозита."""
    global _deposit_state
    
    items = _deposit_state["items_to_deposit"]
    idx = _deposit_state["current_item_index"]
    
    if idx < len(items):
        item, count = items[idx]
        _deposit_state["current_item_index"] = idx + 1
        return {
            "action": "CHEST_DEPOSIT",
            "item": item,
            "amount": count,
            "reason": f"Depositing {item} x{count}"
        }
    else:
        # Все предметы депозитены — закрываем
        _deposit_state["phase"] = "closing"
        return {
            "action": "CHEST_CLOSE",
            "reason": "Closing chest after deposit"
        }

def _get_items_to_withdraw(state, need_food, need_weapon, need_tools=True, need_resources=True):
    """Определяет, что взять из сундука (еда, оружие, инструменты, ресурсы)."""
    items = []
    inventory = state.get("inventory", {})
    chest_items = state.get("chest_items", {})  # Что есть в сундуке
    
    # Оружие: берём ЛЮБОЕ доступное оружие из сундука
    if need_weapon and not any(w in inventory for w in knowledge.get_category_items("WEAPONS")):
        for weapon in knowledge.get_category_items("WEAPONS"):
            if chest_items.get(weapon, 0) > 0:
                items.append((weapon, 1))
                break # Достаточно одного оружия
    
    # Еда: берём ЛЮБУЮ доступную еду из сундука
    if need_food and not any(knowledge.is_food(item) for item in inventory):
        # Сортируем еду по приоритету, чтобы взять лучшую
        food_options = sorted(
            [item for item in knowledge.data.get("food_stats", {}) if not knowledge.data["food_stats"][item].get("poisonous", False)],
            key=knowledge.get_food_priority,
            reverse=True
        )
        for food in food_options:
            if food not in inventory or inventory[food] < 16:
                if chest_items and food not in chest_items:
                    continue
                items.append((food, min(16, chest_items.get(food, 16))))
                break
    
    # Инструменты: берём ВСЕ нужные инструменты из сундука
    if need_tools:
        # Объединяем все типы инструментов
        all_tools = []
        for tool_type in knowledge.data.get("tools", {}):
            all_tools.extend(knowledge.data["tools"][tool_type].keys())
        
        for tool in all_tools:
            if inventory.get(tool, 0) == 0 and chest_items.get(tool, 0) > 0:
                items.append((tool, 1)) # Берем по 1 штуке
    
    # Ресурсы: берём полезные ресурсы из сундука
    if need_resources:
        # Пример: берем факелы, палки, доски, землю, булыжник, семена
        # Можно сделать это более гибким, добавив категории "ESSENTIAL_RESOURCES" в knowledge.json
        essential_resources = {
            "torch": 16, "stick": 16, "dirt": 32, "cobblestone": 16, "wheat_seeds": 16
        }
        for log in knowledge.get_logs(): essential_resources[log] = 8
        for plank in knowledge.get_planks(): essential_resources[plank] = 16

        for res, desired_count in essential_resources.items():
            if inventory.get(res, 0) < desired_count and chest_items.get(res, 0) > 0:
                items.append((res, min(desired_count - inventory.get(res, 0), chest_items.get(res, 0))))
    
    return items

def _next_withdraw_action(state):
    """Возвращает следующее действие снятия из сундука."""
    global _withdraw_state
    
    items = _withdraw_state["items_to_withdraw"]
    idx = _withdraw_state["current_item_index"]
    
    if idx < len(items):
        item, count = items[idx]
        _withdraw_state["current_item_index"] = idx + 1
        return {
            "action": "CHEST_WITHDRAW",
            "item": item,
            "amount": count,
            "reason": f"Withdrawing {item} x{count}"
        }
    else:
        # Все предметы сняты — закрываем
        _withdraw_state["phase"] = "closing"
        return {
            "action": "CHEST_CLOSE",
            "reason": "Closing chest after withdraw"
        }

def _is_in_water(world_map, x, y, z):
    """Проверяет, находится ли позиция в воде."""
    # Проверяем блок под ногами и сам блок
    for check_y in [y - 1, y]:
        block = world_map.get_block(x, check_y, z)
        if block is not None:
            for name, bid in world_map.block_names.items():
                if bid == block[0] and 'water' in name:
                    return True
    return False

def _find_nearest_dry_land(world_map, x, y, z):
    """Ищет ближайший твёрдый блок (сушу) вокруг."""
    for radius in range(1, 9):
        for dx in range(-radius, radius + 1):
            for dz in range(-radius, radius + 1):
                if abs(dx) != radius and abs(dz) != radius:
                    continue
                tx, tz = x + dx, z + dz
                for ty in range(y - 2, y + 3):
                    block = world_map.get_block(tx, ty, tz)
                    if block is not None and block[0] != 0:
                        is_water = False
                        for name, bid in world_map.block_names.items():
                            if bid == block[0] and 'water' in name:
                                is_water = True
                                break
                        if not is_water:
                            return (tx, ty, tz)
    return None

def _find_chest_approach(world_map, cx, cy, cz):
    """Ищет сухой подход к сундуку (в радиусе 3 блоков)."""
    for radius in range(1, 4):
        for dx in range(-radius, radius + 1):
            for dz in range(-radius, radius + 1):
                if abs(dx) != radius and abs(dz) != radius:
                    continue
                tx, tz = cx + dx, cz + dz
                for ty in range(cy - 2, cy + 3):
                    if not _is_in_water(world_map, tx, ty, tz):
                        block = world_map.get_block(tx, ty - 1, tz)
                        if block is not None and block[0] != 0:
                            return (tx, ty, tz)
    return None

def _find_bridge_position(world_map, px, py, pz, cx, cy, cz):
    """Ищет позицию для постройки моста к сундуку."""
    # Находим первую водную клетку на пути к сундуку
    dx = cx - px
    dz = cz - pz
    dist = math.sqrt(dx**2 + dz**2)
    if dist == 0:
        return None
    # Шаги по пути
    steps = int(dist)
    for i in range(1, steps + 1):
        tx = int(px + (dx / dist) * i)
        tz = int(pz + (dz / dist) * i)
        ty = py
        if _is_in_water(world_map, tx, ty, tz):
            # Нашли воду — ставим блок здесь
            return (tx, ty, tz)
    return None

# =========================================================================
# CORE API
# =========================================================================

def check_light_level(state, world_map):
    """Проверка уровня освещенности вокруг бота."""
    pos = state["pos"]
    for dx, dz in [(0, 0), (1, 0), (-1, 0), (0, 1), (0, -1)]:
        check_x = int(pos['x'] + dx)
        check_z = int(pos['z'] + dz)
        check_y = int(pos['y'])
        
        has_torch = False
        for tdx in range(-2, 3):
            for tdz in range(-2, 3):
                for tdy in range(-1, 2):
                    block_data = world_map.get_block(check_x + tdx, check_y + tdy, check_z + tdz)
                    if block_data and world_map.get_block_name(block_data[0]) == "torch":
                        has_torch = True
                        break # Нашли факел, дальше не ищем
        if not has_torch:
            inventory = state.get("inventory", {})
            if "torch" in inventory and inventory["torch"] > 0:
                return (check_x, check_y, check_z)
    return None

def maintain_base(state, world_map):
    """Главная точка входа для core.py (legacy)."""
    return execute(state, world_map)

def find_chest(state, world_map, need_food=False, need_weapon=False, need_tools=False, need_resources=False):
    """Поиск ближайшего ПОЛЕЗНОГО сундука или бочки."""
    return _find_best_chest(state, world_map, need_food, need_weapon, need_tools, need_resources)

def deposit_items(state, world_map, items_to_deposit=None):
    """Сброс предметов в сундук."""
    chest_pos = find_chest(state, world_map)
    if not chest_pos:
        return None
    cx, cy, cz = chest_pos
    return {
        "action": "CHEST_OPEN",
        "x": cx, "y": cy, "z": cz,
        "reason": "Opening chest to deposit items"
    }

def check_inventory_full(state, threshold=0.8):
    """Проверка заполненности инвентаря."""
    inventory = state.get("inventory", {})
    occupied_slots = sum(math.ceil(count / 64) for count in inventory.values())
    fill_ratio = occupied_slots / 36
    return fill_ratio >= threshold

def build_wall(state, world_map, start_pos, end_pos, block_type="cobblestone"):
    """Строительство стены. Заготовка для будущей реализации."""
    return None
