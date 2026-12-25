#!/usr/bin/env python3
"""
GOAL SYSTEM — Дерево зависимостей и рецепты (v5 AI).
Универсальные рецепты: принимают ЛЮБЫЕ planks, ЛЮБЫЕ logs, ЛЮБОЙ камень.
"""
from knowledge import knowledge

MAX_DEPTH = 8

class GoalSystem:
    def __init__(self, knowledge_base):
        self.kb = knowledge_base
        self._recipe_cache = {}

    def _inventory_hash(self, inventory):
        if not inventory:
            return "empty"
        items = sorted(inventory.items())
        return hash(tuple(items))

    def resolve_goal(self, goal_name, inventory, visited=None, depth=0):
        if visited is None:
            visited = set()
        if goal_name in visited:
            return {"error": f"Circular dependency: {goal_name}"}
        if depth > MAX_DEPTH:
            return {"error": f"Depth limit: {goal_name}"}
        
        inv_hash = self._inventory_hash(inventory)
        cache_key = (goal_name, inv_hash)
        if cache_key in self._recipe_cache:
            return self._recipe_cache[cache_key]
        
        visited.add(goal_name)
        
        try:
            # 1. Проверяем, есть ли цель уже в инвентаре
            if goal_name in inventory and inventory[goal_name] > 0:
                return []
            
            # 2. Получаем рецепт
            recipe = self._get_recipe(goal_name)
            if not recipe:
                # Базовый ресурс — добыть
                plan = [{"action": "ACQUIRE", "target": goal_name, "reason": f"Need {goal_name}"}]
                self._recipe_cache[cache_key] = plan
                return plan
            
            # 3. Разрешаем зависимости с симуляцией инвентаря
            # При добавлении каждого шага обновляем виртуальный инвентарь,
            # чтобы не крафтить лишние промежуточные предметы.
            sim_inventory = dict(inventory)
            plan = []
            for ingredient in recipe:
                ing_name = ingredient["item"]
                count = ingredient.get("count", 1)
                yield_per = ingredient.get("yield", 1)
                
                # УНИВЕРСАЛЬНО: проверяем наличие с альтернативами
                have, actual_item = self._check_inventory_with_alternatives(sim_inventory, ing_name)
                
                if have >= count:
                    continue
                
                needed = count - have
                ops = (needed + yield_per - 1) // yield_per
                
                for _ in range(ops):
                    # Используем actual_item (конкретный предмет из инвентаря) или ing_name
                    target_item = actual_item if actual_item else ing_name
                    sub_plan = self.resolve_goal(target_item, sim_inventory, visited.copy(), depth + 1)
                    
                    if isinstance(sub_plan, dict) and "error" in sub_plan:
                        return sub_plan
                    if sub_plan:
                        plan.extend(sub_plan)
                        # Симулируем добавление полученного предмета в инвентарь
                        added = self._get_item_yield(target_item)
                        sim_inventory[target_item] = sim_inventory.get(target_item, 0) + added
            
            # 4. Финальный шаг — крафт
            plan.append({"action": "CRAFT", "target": goal_name, "reason": f"Craft {goal_name}"})
            self._recipe_cache[cache_key] = plan
            return plan
            
        except Exception as e:
            print(f"[GOAL_SYSTEM] Error: {e}")
            return {"error": f"Exception: {e}"}

    def _check_inventory_with_alternatives(self, inventory, item_name):
        """
        Универсальная проверка инвентаря с альтернативами.
        Возвращает (количество, конкретный_предмет).
        """
        # Прямая проверка
        if item_name in inventory:
            return inventory[item_name], item_name
        
        # Проверяем альтернативы
        alternates = self._get_alternate_ingredients(item_name)
        for alt in alternates:
            if alt in inventory:
                return inventory[alt], alt
        
        return 0, None

    def _get_recipe(self, item_name):
        """Универсальные рецепты с тегами."""
        recipes = {
            # --- Деревянные инструменты (любые planks) ---
            "wooden_pickaxe": [
                {"item": "<planks>", "count": 3},
                {"item": "stick", "count": 2}
            ],
            "wooden_axe": [
                {"item": "<planks>", "count": 3},
                {"item": "stick", "count": 2}
            ],
            "wooden_sword": [
                {"item": "<planks>", "count": 2},
                {"item": "stick", "count": 1}
            ],
            "wooden_shovel": [
                {"item": "<planks>", "count": 1},
                {"item": "stick", "count": 2}
            ],
            "wooden_hoe": [
                {"item": "<planks>", "count": 2},
                {"item": "stick", "count": 2}
            ],
            # --- Каменные инструменты ---
            "stone_pickaxe": [
                {"item": "<stone>", "count": 3},
                {"item": "stick", "count": 2}
            ],
            "stone_axe": [
                {"item": "<stone>", "count": 3},
                {"item": "stick", "count": 2}
            ],
            "stone_sword": [
                {"item": "<stone>", "count": 2},
                {"item": "stick", "count": 1}
            ],
            "stone_shovel": [
                {"item": "<stone>", "count": 1},
                {"item": "stick", "count": 2}
            ],
            "stone_hoe": [
                {"item": "<stone>", "count": 2},
                {"item": "stick", "count": 2}
            ],
            # --- Железные ---
            "iron_pickaxe": [
                {"item": "iron_ingot", "count": 3},
                {"item": "stick", "count": 2}
            ],
            "iron_axe": [
                {"item": "iron_ingot", "count": 3},
                {"item": "stick", "count": 2}
            ],
            "iron_sword": [
                {"item": "iron_ingot", "count": 2},
                {"item": "stick", "count": 1}
            ],
            # --- Алмазные ---
            "diamond_pickaxe": [
                {"item": "diamond", "count": 3},
                {"item": "stick", "count": 2}
            ],
            "diamond_axe": [
                {"item": "diamond", "count": 3},
                {"item": "stick", "count": 2}
            ],
            "diamond_sword": [
                {"item": "diamond", "count": 2},
                {"item": "stick", "count": 1}
            ],
            # --- Базовые материалы ---
            "stick": [
                {"item": "<planks>", "count": 2, "yield": 4}
            ],
            "<planks>": [
                {"item": "<log>", "count": 1, "yield": 4}
            ],
            # --- Блоки ---
            "crafting_table": [
                {"item": "<planks>", "count": 4}
            ],
            "furnace": [
                {"item": "<stone>", "count": 8}
            ],
            "chest": [
                {"item": "<planks>", "count": 8}
            ],
            "bed": [
                {"item": "wool", "count": 3},
                {"item": "<planks>", "count": 3}
            ],
            "torch": [
                {"item": "coal", "count": 1, "yield": 4},
                {"item": "stick", "count": 1, "yield": 4}
            ],
        }
        
        # Разворачиваем теги в конкретные рецепты
        recipe = recipes.get(item_name)
        if recipe:
            return self._expand_recipe(recipe, item_name)
        
        # Проверяем: это planks из log?
        if item_name.endswith("_planks"):
            wood_type = item_name.replace("_planks", "")
            log_name = wood_type + "_log"
            if wood_type in ["crimson", "warped"]:
                log_name = wood_type + "_stem"
            return [
                {"item": log_name, "count": 1, "yield": 4}
            ]
        
        return None

    def _expand_recipe(self, recipe, target_item):
        """Разворачивает теги <planks>, <log>, <stone> в конкретные предметы."""
        expanded = []
        for ing in recipe:
            item = ing["item"]
            if item == "<planks>":
                # Находим любые planks
                expanded.append({
                    "item": "oak_planks",  # По умолчанию, но _check_inventory_with_alternatives найдёт любые
                    "count": ing["count"],
                    "yield": ing.get("yield", 1)
                })
            elif item == "<log>":
                expanded.append({
                    "item": "oak_log",  # По умолчанию
                    "count": ing["count"],
                    "yield": ing.get("yield", 1)
                })
            elif item == "<stone>":
                expanded.append({
                    "item": "cobblestone",  # По умолчанию
                    "count": ing["count"],
                    "yield": ing.get("yield", 1)
                })
            else:
                expanded.append(ing)
        return expanded

    def _get_item_yield(self, item_name):
        """Возвращает количество предметов, получаемых при крафте/добыче."""
        recipe = self._get_recipe(item_name)
        if recipe:
            if isinstance(recipe, tuple):
                _, rdata = recipe
                return rdata.get("output", 1)
            if isinstance(recipe, list) and recipe:
                # GoalSystem внутренние рецепты хранят yield в первом ингредиенте
                return recipe[0].get("yield", 1)
        return 1

    def _get_alternate_ingredients(self, item_name):
        """Возвращает альтернативные ингредиенты."""
        # Любые planks
        if item_name.endswith("_planks") or item_name == "<planks>":
            return knowledge.get_planks()
        
        # Любые logs
        if item_name.endswith("_log") or item_name.endswith("_stem") or item_name == "<log>":
            return knowledge.get_logs()
        
        # Любой камень
        if item_name in ["cobblestone", "stone", "deepslate", "cobbled_deepslate"] or item_name == "<stone>":
            return ["cobblestone", "stone", "cobbled_deepslate", "deepslate"]
        
        # Специфичные альтернативы
        alternates = {
            "oak_planks": knowledge.get_planks(),
            "oak_log": knowledge.get_logs(),
            "cobblestone": ["stone", "cobbled_deepslate", "deepslate"],
        }
        return alternates.get(item_name, [])

    def clear_cache(self):
        self._recipe_cache.clear()

    def get_tier_requirements(self, tier):
        tier_goals = {
            0: ["wooden_pickaxe", "crafting_table"],
            1: ["stone_pickaxe", "furnace"],
            2: ["iron_pickaxe", "iron_helmet", "chest"],
            3: ["diamond_pickaxe", "diamond_helmet"]
        }
        return tier_goals.get(tier, [])
