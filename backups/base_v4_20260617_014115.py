#!/usr/bin/env python3
"""
BASE MODULE — Инфраструктура и логистика (v4).
Логика расстановки факелов, расширение сундуков, строительство стен.
С поддержкой get_utility_score() и execute() для Utility AI.
Добавлено: chest deposit sequence (OPEN → DEPOSIT → CLOSE), torch fix, barrel support.
"""
import math
from knowledge import knowledge

# --- КОНФИГУРАЦИЯ БАЗЫ ---
LIGHT_THRESHOLD = 7
BASE_RADIUS = 20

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

# =========================================================================
# UTILITY AI INTERFACE
# =========================================================================

def get_utility_score(state):
    """
    Возвращает Utility Score (0.0-1.0) для base модуля.
    Основан на заполненности инвентаря (нужно разгружать) ИЛИ
    на необходимости взять еду/оружие из сундука.
    """
    inventory = state.get("inventory", {})
    total_items = sum(inventory.values())
    fill_ratio = min(total_items / 500.0, 1.0)
    
    # Если нет оружия и нет еды — высокий приоритет на сундук
    has_weapon = any(w in inventory for w in ["wooden_sword", "stone_sword", "iron_sword", "diamond_sword"])
    has_food = any(knowledge.is_food(item) for item in inventory)
    
    # Если нет еды или оружия — нужен сундук (высокий приоритет)
    need_withdraw = 0.85 if (not has_weapon or not has_food) else 0.0
    
    # НО: если мы не знаем где сундук (карта пустая), снижаем приоритет
    # Чтобы бот не застрял в ожидании сундука
    if need_withdraw > 0:
        # Проверяем: есть ли сундук в карте? Если нет — снижаем приоритет
        # В реальном вызове world_map не доступен, поэтому используем эвристику
        # Если бот только что спавнился — у него нет сундука рядом
        pass  # Пока оставляем, но execute должен вернуть None если сундук не найден
    
    return max(0.9 if fill_ratio > 0.8 else fill_ratio * 0.5, need_withdraw)

def execute(state, world_map):
    """
    Выполняет обслуживание базы с pre-condition validation.
    Возвращает: dict (команда) или "REPLAN".
    """
    global _deposit_state, _withdraw_state
    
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
    
    # === WITHDRAW: берём еду/оружие из сундука если нужно ===
    inventory = state.get("inventory", {})
    has_weapon = any(w in inventory for w in ["wooden_sword", "stone_sword", "iron_sword", "diamond_sword",
                                               "wooden_axe", "stone_axe", "iron_axe", "diamond_axe"])
    has_food = any(knowledge.is_food(item) for item in inventory)
    
    # Если нужно взять вещи из сундука
    if (not has_weapon or not has_food) and _withdraw_state["phase"] is not None:
        # Продолжаем процесс снятия
        if _withdraw_state["phase"] == "opening":
            if state.get("chest_open"):
                # Сундук открыт! Заполняем список на основе содержимого
                _withdraw_state["items_to_withdraw"] = _get_items_to_withdraw(state, not has_food, not has_weapon)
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
    
    if not has_weapon or not has_food:
        chest_pos = find_chest(state, world_map)
        if chest_pos:
            cx, cy, cz = chest_pos
            # Проверяем: бот уже рядом со сундуком?
            pos = state.get("pos", {})
            dist = math.sqrt((pos.get("x", 0) - cx)**2 + (pos.get("y", 0) - cy)**2 + (pos.get("z", 0) - cz)**2)
            if dist > 3.0:
                # Слишком далеко — сначала подходим
                return {
                    "action": "ROUTE",
                    "steps": [{"x": cx, "y": cy, "z": cz}],
                    "reason": "Approaching chest for withdraw"
                }
            # Бот рядом — открываем сундук
            _withdraw_state["phase"] = "opening"
            _withdraw_state["chest_pos"] = chest_pos
            # НЕ заполняем items_to_withdraw здесь — сделаем это когда узнаем содержимое
            _withdraw_state["items_to_withdraw"] = []  # Пусто пока
            _withdraw_state["current_item_index"] = 0
            _withdraw_state["reason"] = "combat" if not has_weapon else "hunger"
            return {
                "action": "CHEST_OPEN",
                "x": cx, "y": cy, "z": cz,
                "reason": "Opening chest to withdraw items"
            }
        else:
            # Сундук не найден — не блокируем бота, пусть идёт добывать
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
    for cat in ["TOOLS_MINING", "TOOLS_FARMING", "TOOLS_WOODCUTTING", "TOOLS_SHOVEL"]:
        keep_items.update(knowledge.get_category_items(cat))
    
    # Оружие
    keep_items.update(knowledge.get_category_items("WEAPONS"))
    
    # Еда (но не ядовитая)
    for food in knowledge.get_category_items("FOOD"):
        if food not in ["poisonous_potato", "spider_eye", "rotten_flesh"]:
            keep_items.add(food)
    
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

def _get_items_to_withdraw(state, need_food, need_weapon):
    """Определяет, что взять из сундука (еда, оружие, инструменты)."""
    items = []
    inventory = state.get("inventory", {})
    chest_items = state.get("chest_items", {})  # Что есть в сундуке
    
    # Оружие: берём ЛЮБОЕ доступное оружие из сундука
    if need_weapon:
        weapon_options = ["diamond_sword", "iron_sword", "stone_sword", "wooden_sword",
                         "diamond_axe", "iron_axe", "stone_axe", "wooden_axe"]
        for w in weapon_options:
            if w not in inventory or inventory[w] == 0:
                # Если знаем что в сундуке — проверяем наличие
                if chest_items and w not in chest_items:
                    continue  # Нет в сундуке — пропускаем
                items.append((w, 1))
                break
    
    # Еда: берём ЛЮБУЮ доступную еду из сундука
    if need_food:
        food_options = ["cooked_beef", "cooked_porkchop", "cooked_chicken", "bread", "apple", 
                       "cooked_mutton", "cooked_rabbit", "golden_apple"]
        for food in food_options:
            if food not in inventory or inventory[food] < 16:
                if chest_items and food not in chest_items:
                    continue
                items.append((food, min(16, chest_items.get(food, 16))))
                break
    
    # Инструменты: берём ЛЮБОЙ доступный инструмент из сундука
    tool_options = [
        ("iron_pickaxe", 1), ("stone_pickaxe", 1), ("wooden_pickaxe", 1),
        ("iron_axe", 1), ("stone_axe", 1), ("wooden_axe", 1),
    ]
    for tool, count in tool_options:
        if tool not in inventory or inventory[tool] == 0:
            if chest_items and tool not in chest_items:
                continue
            items.append((tool, count))
            break
    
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
        ground = world_map.get_block(check_x, check_y - 1, check_z)
        if ground is None:
            continue
        has_torch = False
        for tdx in range(-2, 3):
            for tdz in range(-2, 3):
                for tdy in range(-1, 2):
                    torch_block = world_map.get_block(check_x + tdx, check_y + tdy, check_z + tdz)
                    # Исправлено: проверяем по имени блока (строка) или по ID
                    if torch_block:
                        bid = torch_block[0]
                        # bid может быть числом — конвертируем в имя для проверки
                        # или проверяем по block_names
                        torch_id = world_map.block_names.get("torch")
                        if bid == torch_id or bid == 'torch':
                            has_torch = True
                            break
        if not has_torch:
            inventory = state.get("inventory", {})
            if "torch" in inventory and inventory["torch"] > 0:
                return (check_x, check_y, check_z)
    return None

def maintain_base(state, world_map):
    """Главная точка входа для core.py (legacy)."""
    return execute(state, world_map)

def find_chest(state, world_map):
    """Поиск ближайшего сундука или бочки."""
    pos = state["pos"]
    # Ищем сундук
    chest = world_map.find_nearest(pos, "chest", max_dist=BASE_RADIUS)
    if chest:
        return (chest[0], chest[1], chest[2])
    # Ищем бочку
    barrel = world_map.find_nearest(pos, "barrel", max_dist=BASE_RADIUS)
    if barrel:
        return (barrel[0], barrel[1], barrel[2])
    return None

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
