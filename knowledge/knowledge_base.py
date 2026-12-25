#!/usr/bin/env python3
import json
import os
import time

class KnowledgeBase:
    def __init__(self, json_path=None):
        if json_path is None:
            # Auto-detect path: same dir as this file
            base_dir = os.path.dirname(os.path.abspath(__file__))
            # Try parent directory first (if called from knowledge/ subdirectory)
            parent_json = os.path.join(base_dir, '..', 'minecraft_knowledge_base.json')
            root_json = os.path.join(base_dir, 'minecraft_knowledge_base.json')
            data_json = os.path.join(base_dir, 'data', 'minecraft_knowledge_base.json')
            if os.path.exists(data_json):
                json_path = data_json
            elif os.path.exists(parent_json):
                json_path = parent_json
            elif os.path.exists(root_json):
                json_path = root_json
            else:
                # Fallback to project root
                project_root = os.path.dirname(os.path.dirname(os.path.dirname(base_dir)))
                json_path = os.path.join(project_root, 'minecraft_knowledge_base.json')
        self.json_path = json_path
        self.data = self._load_data()
        self.hypotheses = {}  # Динамические знания (item, action, context) -> confidence
        self.blacklist_zones = {} # (x,y,z) -> expiry_time

    def _load_data(self):
        if os.path.exists(self.json_path):
            try:
                with open(self.json_path, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except Exception:
                return self._get_default_data()
        return self._get_default_data()

    def _get_default_data(self):
        return {"food_stats": {}, "categories": {}, "tools": {}, "entity_roles": {}}

    # --- FOOD LOGIC ---
    def is_food(self, item_name):
        return item_name in self.data.get("food_stats", {})

    def get_food_priority(self, item_name):
        """
        Рассчитывает приоритетность еды.
        Формула: Питательность + Насыщение. Штраф за ядовитость.
        """
        stats = self.data.get("food_stats", {}).get(item_name, {})
        if not stats: return 0
        
        score = stats.get("nutrition", 0) + stats.get("saturation", 0)
        if stats.get("poisonous"):
            score -= 20 # Почти всегда в конец списка
        
        return score + stats.get("priority_bonus", 0)

    # --- CATEGORY LOGIC ---
    def get_category_items(self, category):
        return self.data.get("categories", {}).get(category, [])

    def get_logs(self):
        return self.get_category_items("LOGS")

    def get_planks(self):
        return self.get_category_items("PLANKS")

    # --- TOOL LOGIC ---
    def has_any_tool(self, tool_type, inventory):
        tool_map = self.data.get("tools", {}).get(tool_type, {})
        return any(tool in inventory for tool in tool_map)

    def get_best_tool(self, tool_type, inventory, equipped_item=None):
        """Находит инструмент с наивысшим тиром в инвентаре."""
        tool_map = self.data.get("tools", {}).get(tool_type, {})
        best_tool = None
        max_tier = -1

        for item, count in inventory.items():
            if item in tool_map:
                tier = tool_map[item]
                if tier > max_tier:
                    max_tier = tier
                    best_tool = item
        
        return best_tool

    # --- FARMING LOGIC ---
    def is_plantable(self, item_name):
        # Проверка по JSON + логический вывод (семена/саженцы)
        if item_name in self.get_category_items("PLANTABLE"):
            return True
        return item_name.endswith("_seeds") or item_name.endswith("_sapling")

    def is_ripe(self, block_name, meta):
        """Проверяет, созрело ли растение на основе метаданных."""
        crops = self.data.get("categories", {}).get("CROPS", {})
        if block_name in crops:
            return meta >= crops[block_name]["ripe"]
        return False

    def get_crop_seeds(self, block_name):
        """Возвращает название семян для конкретного растения."""
        crops = self.data.get("categories", {}).get("CROPS", {})
        return crops.get(block_name, {}).get("seeds")

    def get_all_crop_blocks(self):
        return list(self.data.get("categories", {}).get("CROPS", {}).keys())

    # --- ENTITY LOGIC ---
    def get_entity_role(self, entity_name):
        roles = self.data.get("entity_roles", {})
        for role, members in roles.items():
            if entity_name in members:
                return role
        return "unknown"
        
    def get_tier_goal(self, tier):
        """Возвращает цель для заданного Tier."""
        return self.data.get("tier_goals", {}).get(str(tier))

    def has_any_planks(self, inventory):
        """Проверяет, есть ли в инвентаре любые доски."""
        for plank in self.get_category_items("PLANKS"):
            if inventory.get(plank, 0) > 0:
                return True
        return False

    # --- CRAFTING LOGIC ---
    def get_recipe(self, item_name):
        """Возвращает рецепт для предмета (shapeless или shaped)."""
        recipes = self.data.get("recipes", {})
        if item_name in recipes.get("shapeless", {}):
            return ("shapeless", recipes["shapeless"][item_name])
        if item_name in recipes.get("shaped", {}):
            return ("shaped", recipes["shaped"][item_name])
        return None

    def can_craft(self, item_name, inventory):
        """Проверяет, можно ли скрафтить предмет с текущим инвентарём."""
        recipe = self.get_recipe(item_name)
        if not recipe:
            return False
        rtype, rdata = recipe
        if rtype == "shapeless":
            for ing, need in rdata.get("ingredients", {}).items():
                if inventory.get(ing, 0) < need:
                    return False
            return True
        elif rtype == "shaped":
            # Подсчитываем необходимые ингредиенты из pattern
            needed = {}
            for row in rdata.get("pattern", []):
                for cell in row:
                    if cell:
                        needed[cell] = needed.get(cell, 0) + 1
            for ing, need in needed.items():
                if inventory.get(ing, 0) < need:
                    return False
            return True
        return False

    def requires_crafting_table(self, item_name):
        """Проверяет, нужен ли верстак для крафта предмета."""
        return item_name in self.data.get("recipes", {}).get("requires_table", [])

    def get_craft_priority(self, item_name):
        """Возвращает приоритет крафта предмета."""
        return self.data.get("craft_priority", {}).get(item_name, 0)

    def get_all_craftable_items(self):
        """Возвращает список всех предметов, для которых есть рецепты."""
        recipes = self.data.get("recipes", {})
        items = list(recipes.get("shapeless", {}).keys())
        items.extend(recipes.get("shaped", {}).keys())
        return items

    def find_missing_ingredients(self, item_name, inventory):
        """Возвращает словарь недостающих ингредиентов для крафта."""
        recipe = self.get_recipe(item_name)
        if not recipe:
            return {}
        rtype, rdata = recipe
        missing = {}
        if rtype == "shapeless":
            for ing, need in rdata.get("ingredients", {}).items():
                have = inventory.get(ing, 0)
                if have < need:
                    missing[ing] = need - have
        elif rtype == "shaped":
            needed = {}
            for row in rdata.get("pattern", []):
                for cell in row:
                    if cell:
                        needed[cell] = needed.get(cell, 0) + 1
            for ing, need in needed.items():
                have = inventory.get(ing, 0)
                if have < need:
                    missing[ing] = need - have
        return missing

    # --- DYNAMIC LEARNING (Hypotheses) ---
    def record_hypothesis(self, item, action, target_block, context=None):
        """Реализует Шаг 1.2: Запись гипотезы для обучения."""
        key = (item, action, target_block)
        if key not in self.hypotheses:
            self.hypotheses[key] = {
                "confidence": 0.5, 
                "status": "Tentative", 
                "timestamp": time.time(),
                "attempts": 0,
                "context": context
            }
        
        self.hypotheses[key]["attempts"] += 1
        self.hypotheses[key]["timestamp"] = time.time()

    def verify_hypothesis(self, item, action, target_block, success):
        """Проверяет результат действия и обновляет уверенность (Confidence)."""
        key = (item, action, target_block)
        if key not in self.hypotheses:
            return # Нельзя верифицировать то, что не было гипотезой

        hypo = self.hypotheses[key]
        if success:
            hypo["confidence"] += 0.3
            if hypo["confidence"] > 0.8:
                hypo["status"] = "Confirmed"
        else:
            hypo["confidence"] -= 0.5
            if hypo["confidence"] < 0.2:
                # Удаляем из гипотез, если слишком много ошибок
                del self.hypotheses[key]
                return

        hypo["confidence"] = max(0.0, min(1.0, hypo["confidence"]))
        
        # Если гипотеза подтверждена, можно попробовать сохранить её в основной JSON
        if hypo["status"] == "Confirmed":
            self._persist_confirmed_knowledge(item, action, target_block)

    def _persist_confirmed_knowledge(self, item, action, target_block):
        """Сохраняет подтвержденное знание в JSON файл."""
        # Это пример реализации: добавляем в категорию или создаем новую секцию 'dynamic_knowledge'
        if "dynamic_knowledge" not in self.data:
            self.data["dynamic_knowledge"] = []
        
        entry = {"item": item, "action": action, "target": target_block}
        if entry not in self.data["dynamic_knowledge"]:
            self.data["dynamic_knowledge"].append(entry)
            try:
                with open(self.json_path, 'w', encoding='utf-8') as f:
                    json.dump(self.data, f, indent=4, ensure_ascii=False)
            except Exception as e:
                print(f"[KNOWLEDGE] Error saving to disk: {e}")

    # --- BLACKLIST LOGIC ---
    def add_to_blacklist(self, x, y, z, duration=600):
        """Добавляет зону в черный список (напр. если там застряли)."""
        self.blacklist_zones[(int(x), int(y), int(z))] = time.time() + duration

    def is_blacklisted(self, x, y, z):
        pos = (int(x), int(y), int(z))
        if pos in self.blacklist_zones:
            if time.time() < self.blacklist_zones[pos]:
                return True
            else:
                del self.blacklist_zones[pos]
        return False

    def clear_expired_blacklist(self):
        now = time.time()
        expired = [pos for pos, exp in self.blacklist_zones.items() if now > exp]
        for pos in expired:
            del self.blacklist_zones[pos]

knowledge = KnowledgeBase()
