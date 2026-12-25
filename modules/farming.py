#!/usr/bin/env python3
"""
FARMING MODULE — Модуль земледелия (v4).
Использует семантические теги из Knowledge Base.
"""
from knowledge import knowledge

def get_utility_score(state):
    inventory = state.get("inventory", {})
    has_seeds = any(knowledge.is_plantable(item) for item in inventory)
    
    # Проверяем, есть ли рядом спелый урожай (быстрый чек в радиусе 16)
    # Для экономии ресурсов core.py вызывает это не каждый тик
    return 0.6 if has_seeds else 0.2

def execute(state, world_map):
    inventory = state.get("inventory", {})
    pos = state.get("pos", {})
    
    # 1. Ищем спелый урожай для сбора
    for crop_name in knowledge.get_all_crop_blocks():
        target = world_map.find_nearest(pos, crop_name, max_dist=16)
        if target:
            tx, ty, tz, dist = target
            block_data = world_map.get_block(tx, ty, tz)
            if block_data and knowledge.is_ripe(crop_name, block_data[1]):
                if dist < 4:
                    return {
                        "action": "DIG",
                        "x": tx, "y": ty, "z": tz,
                        "reason": f"Farming: Harvesting ripe {crop_name}"
                    }
                else:
                    return {
                        "action": "ROUTE",
                        "steps": [{"x": tx, "y": ty, "z": tz}],
                        "reason": "Farming: Moving to harvest"
                    }

    # 2. Если собирать нечего, пробуем посадить
    # 1. Выбираем семена
    seed_item = None
    for item in inventory:
        if knowledge.is_plantable(item):
            seed_item = item
            break
    
    if not seed_item:
        return None
        
    # 2. Ищем ближайшую свободную грядку (farmland)
    farmland = world_map.find_nearest(pos, "farmland", max_dist=16)
    if farmland:
        fx, fy, fz, dist = farmland
        # Проверяем, не занята ли грядка чем-то (блоком сверху)
        block_above = world_map.get_block(fx, fy + 1, fz)
        if block_above and block_above[0] == 0: # air
            if dist < 4:
                return {
                    "action": "PLACE",
                    "x": fx, "y": fy, "z": fz,
                    "item": seed_item,
                    "face": 1, # Вверх
                    "reason": f"Farming: Planting {seed_item}"
                }
            else:
                return {
                    "action": "ROUTE",
                    "steps": [{"x": fx, "y": fy, "z": fz}],
                    "reason": "Farming: Moving to farmland"
                }
                
    return None