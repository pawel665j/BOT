#!/usr/bin/env python3
"""
CRAFTING MODULE v2 — Полноценный исполнитель крафта.
Поддерживает цепочки крафта (автоматическое создание промежуточных предметов),
приоритеты, проверку наличия верстака, интеграцию с Utility AI.
"""
from knowledge import knowledge

# --- КОНФИГУРАЦИЯ ---
CRAFT_RADIUS = 12  # Радиус поиска верстака в мире

# Состояние крафта (для многошаговых операций)
_craft_state = {
    "target_item": None,
    "phase": None,  # None, "need_table", "place_table", "goto_table", "craft"
    "table_pos": None
}

def get_utility_score(state):
    """
    Возвращает Utility Score (0.0-1.0) для crafting модуля.
    Высокий приоритет если есть ресурсы для важных предметов, но их нет в инвентаре.
    """
    inventory = state.get("inventory", {})
    
    # Проверяем, что можно скрафтить
    best_score = 0.0
    for item in knowledge.get_all_craftable_items():
        # Пропускаем если уже есть
        if inventory.get(item, 0) > 0:
            continue
        # Проверяем можем ли скрафтить
        if knowledge.can_craft(item, inventory):
            priority = knowledge.get_craft_priority(item)
            score = priority / 100.0
            if score > best_score:
                best_score = score
    
    # Если нет верстака, но есть ресурсы для него — очень высокий приоритет
    if "crafting_table" not in inventory and knowledge.can_craft("crafting_table", inventory):
        best_score = max(best_score, 0.95)
    
    # Если нет палок, но есть доски — тоже важно
    if inventory.get("stick", 0) < 2 and knowledge.can_craft("stick", inventory):
        best_score = max(best_score, 0.6)
    
    return min(best_score, 1.0)

def execute(state, world_map):
    """
    Выполняет крафт с поддержкой цепочек и верстака.
    Возвращает: dict (команда), "REPLAN", или None.
    """
    global _craft_state
    inventory = state.get("inventory", {})
    pos = state.get("pos", {})
    
    # Ищем верстак в мире заранее (нужно для выбора цели)
    table_in_world = world_map.find_nearest(pos, "crafting_table", max_dist=CRAFT_RADIUS)
    
    # === Восстанавливаем цель из состояния если есть ===
    target = _craft_state.get("target_item")
    
    # Если нет активной цели — выбираем новую
    if target is None or inventory.get(target, 0) > 0:
        target = _choose_craft_target(inventory)
        _craft_state["target_item"] = target
        _craft_state["phase"] = None
    
    # Если цель — верстак, но верстак уже в мире рядом — выбираем другую цель
    if target == "crafting_table" and table_in_world:
        target = _choose_craft_target(inventory, skip_table=True)
        _craft_state["target_item"] = target
    
    if not target:
        _craft_state["target_item"] = None
        return None
    
    # === Проверяем промежуточные ингредиенты ===
    intermediate = _find_intermediate_craft(target, inventory)
    if intermediate:
        target = intermediate
        _craft_state["target_item"] = target
    
    # === Проверяем нужен ли верстак ===
    needs_table = knowledge.requires_crafting_table(target)
    has_table = inventory.get("crafting_table", 0) > 0
    
    # Если верстак уже в мире рядом — используем его
    if needs_table and table_in_world:
        tx, ty, tz, dist = table_in_world
        if dist > 3:
            return {
                "action": "ROUTE",
                "steps": [{"x": tx, "y": ty, "z": tz}],
                "reason": f"Crafting: Moving to workbench for {target}"
            }
        # Рядом с верстаком — крафтим и сбрасываем цель
        _craft_state["target_item"] = None
        return _do_craft(target, inventory)
    
    # Если нет верстака вообще — крафтим его (если нужен)
    if needs_table and not has_table:
        if knowledge.can_craft("crafting_table", inventory):
            return {
                "action": "CRAFT",
                "item": "crafting_table",
                "amount": 1,
                "reason": f"Crafting: Need workbench for {target}"
            }
        return "REPLAN"
    
    # Если верстак в инвентаре, но не в мире — ставим
    if needs_table and has_table and not table_in_world:
        place_pos = _find_table_place_pos(world_map, pos)
        if place_pos:
            return {
                "action": "PLACE",
                "x": place_pos[0], "y": place_pos[1], "z": place_pos[2],
                "item": "crafting_table",
                "face": 1,
                "reason": "Crafting: Placing workbench"
            }
        return "REPLAN"
    
    # === Крафт без верстака — сбрасываем цель и крафтим ===
    _craft_state["target_item"] = None
    return _do_craft(target, inventory)

def _choose_craft_target(inventory, skip_table=False):
    """Выбирает лучший предмет для крафта на основе приоритетов и доступности."""
    candidates = []
    
    for item in knowledge.get_all_craftable_items():
        # Пропускаем если уже есть (кроме расходников)
        if inventory.get(item, 0) > 0 and item not in ["torch", "stick"]:
            continue
        # Пропускаем верстак если skip_table
        if skip_table and item == "crafting_table":
            continue
        # Проверяем можем ли скрафтить
        if not knowledge.can_craft(item, inventory):
            continue
        
        priority = knowledge.get_craft_priority(item)
        
        # Если нет верстака, но можно скрафтить инструменты — 
        # верстак крафтим только если он нужен для инструментов
        if item == "crafting_table":
            # Проверяем, нужен ли верстак для чего-то что мы можем скрафтить
            needs_table_for = False
            for other in knowledge.get_all_craftable_items():
                if other == item or inventory.get(other, 0) > 0:
                    continue
                if knowledge.requires_crafting_table(other) and knowledge.can_craft(other, inventory):
                    needs_table_for = True
                    break
            if not needs_table_for:
                continue  # Верстак не нужен
        
        candidates.append((priority, item))
    
    if not candidates:
        return None
    
    # Сортируем по приоритету (убывание)
    candidates.sort(key=lambda x: x[0], reverse=True)
    return candidates[0][1]

def _find_intermediate_craft(target, inventory):
    """
    Ищет промежуточный предмет, который нужно скрафтить перед target.
    Например, если нужен wooden_pickaxe но нет палок — сначала крафтим stick.
    """
    missing = knowledge.find_missing_ingredients(target, inventory)
    if not missing:
        return None
    
    # Для каждого недостающего ингредиента проверяем, можем ли его скрафтить
    for ing, need in missing.items():
        # Если это log -> planks (специальная логика)
        if ing in knowledge.get_planks():
            # Ищем соответствующий log
            for log in knowledge.get_logs():
                if log.replace("_log", "_planks") == ing:
                    if inventory.get(log, 0) > 0:
                        return ing
        # Если это stick — проверяем доски
        elif ing == "stick":
            if knowledge.can_craft("stick", inventory):
                return "stick"
        # Общий случай: проверяем есть ли рецепт
        elif knowledge.can_craft(ing, inventory):
            return ing
    
    return None

def _do_craft(item, inventory):
    """Выполняет команду крафта предмета."""
    recipe = knowledge.get_recipe(item)
    if not recipe:
        return None
    
    rtype, rdata = recipe
    amount = rdata.get("output", 1)
    
    return {
        "action": "CRAFT",
        "item": item,
        "amount": amount,
        "reason": f"Crafting: {item}"
    }

def _find_table_place_pos(world_map, pos):
    """Ищет подходящее место для установки верстака."""
    px, py, pz = int(pos.get('x', 0)), int(pos.get('y', 0)), int(pos.get('z', 0))
    for dx, dz in [(1,0), (-1,0), (0,1), (0,-1), (1,1), (1,-1), (-1,1), (-1,-1)]:
        tx, ty, tz = px + dx, py, pz + dz
        block = world_map.get_block(tx, ty, tz)
        ground = world_map.get_block(tx, ty - 1, tz)
        if block and block[0] == 0 and ground and ground[0] != 0:
            return (tx, ty, tz)
    return None

def reset_state():
    """Сбрасывает состояние модуля (например, при смене цели)."""
    global _craft_state
    _craft_state = {
        "target_item": None,
        "phase": None,
        "table_pos": None
    }
