import heapq
import json
import os
import math

def block_coord(v):
    """Преобразует float-координату в целую координату блока.
    Использует math.floor как в Mineflayer (JS), чтобы избежать
    расхождений для отрицательных координат."""
    return math.floor(v)

# Загружаем ID блоков
BLOCK_IDS = {}
_BIDS_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'block_ids.json')
if os.path.exists(_BIDS_PATH):
    with open(_BIDS_PATH, 'r', encoding='utf-8') as f:
        BLOCK_IDS = json.load(f)
ID_TO_NAME = {v: k for k, v in BLOCK_IDS.items()}

# 1. Проходимые блоки (сквозь них можно идти, они не мешают движению)
PASSABLE_NAMES = {
    'air', 'water', 'short_grass', 'fern', 'dead_bush', 'seagrass', 'tall_seagrass',
    'vine', 'glow_lichen', 'snow', 'lily_pad', 'cobweb', 'string', 'void_air', 'cave_air',
    'wheat', 'carrots', 'potatoes', 'beetroots', 'sugar_cane'
}

# 2. Опасные блоки
DANGEROUS_NAMES = {'lava', 'fire', 'cactus', 'sweet_berry_bush', 'wither_rose'}

# 3. Калитки и двери — проходимы если открыты (metadata & 0x4)
GATE_IDS = {334, 592, 593, 594, 595, 596, 597, 598, 599, 600, 848, 849}
DOOR_IDS = {204, 244, 610, 611, 612, 613, 614, 615, 616, 617, 618, 854, 855, 1002, 1003, 1004, 1005, 1006, 1007, 1008, 1009}
TRAPDOOR_IDS = {297, 298, 299, 300, 301, 302, 303, 304, 305, 306, 490, 846, 847, 1010, 1011, 1012, 1013, 1014, 1015, 1016, 1017}

# Блоки на которые можно стоять (включая листву, заборы и т.д.)
STANDABLE_NAMES = {
    'oak_leaves', 'spruce_leaves', 'birch_leaves', 'jungle_leaves', 'acacia_leaves', 'dark_oak_leaves',
    'mangrove_leaves', 'azalea_leaves', 'flowering_azalea_leaves', 'cherry_leaves', 'pale_oak_leaves',
    'oak_log', 'spruce_log', 'birch_log', 'jungle_log', 'acacia_log', 'dark_oak_log',
    'mangrove_log', 'cherry_log', 'pale_oak_log', 'stripped_oak_log', 'stripped_spruce_log',
    'stone', 'dirt', 'grass_block', 'farmland', 'cobblestone', 'planks', 'gravel', 'sand',
    'red_sand', 'terracotta', 'orange_terracotta', 'netherrack', 'end_stone', 'bedrock',
    'granite', 'diorite', 'andesite', 'deepslate', 'tuff', 'calcite', 'dripstone_block',
    'moss_block', 'moss_carpet', 'rooted_dirt', 'podzol', 'mycelium', 'coarse_dirt',
    'snow_block', 'ice', 'packed_ice', 'blue_ice', 'frosted_ice',
    'oak_planks', 'spruce_planks', 'birch_planks', 'jungle_planks', 'acacia_planks', 'dark_oak_planks',
    'mangrove_planks', 'cherry_planks', 'bamboo_planks', 'crimson_planks', 'warped_planks',
    'cobblestone', 'mossy_cobblestone', 'stone_bricks', 'mossy_stone_bricks', 'cracked_stone_bricks',
    'chiseled_stone_bricks', 'deepslate_bricks', 'deepslate_tiles', 'polished_deepslate',
    'bricks', 'mud_bricks', 'sandstone', 'red_sandstone', 'prismarine', 'dark_prismarine',
    'nether_bricks', 'red_nether_bricks', 'blackstone', 'polished_blackstone', 'end_stone_bricks',
    'purpur_block', 'purpur_pillar', 'quartz_block', 'smooth_quartz', 'cut_copper',
    'exposed_cut_copper', 'weathered_cut_copper', 'oxidized_cut_copper',
    'oak_fence', 'spruce_fence', 'birch_fence', 'jungle_fence', 'acacia_fence', 'dark_oak_fence',
    'mangrove_fence', 'cherry_fence', 'bamboo_fence', 'crimson_fence', 'warped_fence',
    'nether_brick_fence', 'jungle_fence', 'oak_fence_gate', 'spruce_fence_gate',
    'chest', 'trapped_chest', 'barrel', 'crafting_table', 'furnace', 'blast_furnace', 'smoker',
    'composter', 'note_block', 'jukebox', 'enchanting_table', 'brewing_stand', 'cauldron',
    'anvil', 'chipped_anvil', 'damaged_anvil', 'grindstone', 'smithing_table', 'loom',
    'cartography_table', 'fletching_table', 'smoker', 'blast_furnace', 'stonecutter',
    'bell', 'lantern', 'soul_lantern', 'torch', 'soul_torch', 'redstone_torch',
    'glowstone', 'sea_lantern', 'shroomlight', 'froglight', 'ochre_froglight', 'verdant_froglight', 'pearlescent_froglight',
    'end_rod', 'lightning_rod', 'chain', 'iron_bars', 'glass', 'glass_pane',
    'white_stained_glass', 'orange_stained_glass', 'magenta_stained_glass',
    'hay_block', 'dried_kelp_block', 'sponge', 'wet_sponge', 'slime_block', 'honey_block',
    'observer', 'dispenser', 'dropper', 'hopper', 'piston', 'sticky_piston',
    'tnt', 'bookshelf', 'chiseled_bookshelf', 'melon', 'pumpkin', 'carved_pumpkin',
    'jack_o_lantern', 'cocoa', 'vine', 'lily_pad', 'big_dripleaf', 'small_dripleaf',
    'bamboo', 'bamboo_block', 'stripped_bamboo_block', 'cactus', 'sugar_cane',
    'wheat', 'carrots', 'potatoes', 'beetroots', 'nether_wart', 'sweet_berry_bush',
    'cave_vines', 'cave_vines_plant', 'glow_lichen', 'sculk', 'sculk_catalyst',
    'sculk_shrieker', 'sculk_sensor', 'sculk_vein', 'reinforced_deepslate',
    'dirt_path', 'grass_path'
}

# Дополнительно: блоки которые можно ломать рукой чтобы пройти
BREAKABLE_NAMES = {
    'oak_leaves', 'spruce_leaves', 'birch_leaves', 'jungle_leaves', 'acacia_leaves', 'dark_oak_leaves',
    'mangrove_leaves', 'azalea_leaves', 'flowering_azalea_leaves', 'cherry_leaves', 'pale_oak_leaves',
    'short_grass', 'fern', 'dead_bush', 'seagrass', 'tall_seagrass', 'vine', 'glow_lichen',
    'snow', 'lily_pad', 'cobweb', 'string', 'wheat', 'carrots', 'potatoes', 'beetroots',
    'cactus', 'sugar_cane', 'bamboo', 'sweet_berry_bush', 'cave_vines', 'cave_vines_plant',
    'big_dripleaf', 'small_dripleaf', 'nether_wart'
}

def is_open_gate(block_data):
    if block_data is None:
        return False
    bid, meta = block_data
    if bid in GATE_IDS or bid in DOOR_IDS or bid in TRAPDOOR_IDS:
        return (meta & 0x4) != 0
    return False

def get_block_name(bid):
    return ID_TO_NAME.get(bid, f"unknown_{bid}")

def is_passable(bid):
    if bid == 0: return True
    name = get_block_name(bid)
    return name in PASSABLE_NAMES

def is_dangerous(bid):
    name = get_block_name(bid)
    return name in DANGEROUS_NAMES

def is_water(bid):
    if bid is None: return False
    name = get_block_name(bid)
    return name in ('water', 'lava', 'bubble_column')

def is_solid(bid_or_data):
    if isinstance(bid_or_data, tuple):
        bid, meta = bid_or_data
        if is_open_gate(bid_or_data):
            return False
    else:
        bid = bid_or_data
    
    if bid == 0: return False
    if is_passable(bid): return False
    if is_dangerous(bid): return False
    return True

def is_standable(bid_or_data):
    """Можно ли стоять на этом блоке (он держит бота)."""
    if bid_or_data is None:
        return True  # Неизвестно — предполагаем можно
    if isinstance(bid_or_data, tuple):
        bid, meta = bid_or_data
    else:
        bid = bid_or_data
    if bid == 0:
        return False
    name = get_block_name(bid)
    if name in DANGEROUS_NAMES:
        return False
    if is_water(bid):
        return False
    # Почти всё остальное можно считать опорой (листва, заборы, камень, земля)
    return True

def is_breakable(bid):
    if bid == 0: return False
    name = get_block_name(bid)
    return name in BREAKABLE_NAMES

# Глобальный набор заблокированных позиций
BLOCKED_POSITIONS = set()

def add_blocked_position(x, y, z):
    BLOCKED_POSITIONS.add((block_coord(x), block_coord(y), block_coord(z)))

def clear_blocked_positions():
    BLOCKED_POSITIONS.clear()

def can_stand_at(world_map, x, y, z, allow_unknown=True):
    ix, iy, iz = block_coord(x), block_coord(y), block_coord(z)
    
    if (ix, iy, iz) in BLOCKED_POSITIONS:
        return False

    below = world_map.get_block(ix, iy - 1, iz)
    if below is None:
        if not allow_unknown:
            return False
    else:
        if not is_standable(below):
            return False

    feet = world_map.get_block(ix, iy, iz)
    if feet is not None:
        # farmland (ID 192) is passable — bot can walk through crops
        if feet[0] == 192:
            pass
        elif is_solid(feet) or is_dangerous(feet[0]) or is_water(feet[0]):
            return False

    head = world_map.get_block(ix, iy + 1, iz)
    if head is not None:
        if is_solid(head) or is_dangerous(head[0]) or is_water(head[0]):
            return False
    
    # Removed: head2 check — 1.8 block height is enough (feet + head)
    return True

def get_neighbors(world_map, x, y, z):
    neighbors = []
    directions = [(1, 0), (-1, 0), (0, 1), (0, -1)]
    
    ix, iy, iz = block_coord(x), block_coord(y), block_coord(z)

    for dx, dz in directions:
        nx, nz = ix + dx, iz + dz
        
        if can_stand_at(world_map, nx, iy, nz):
            neighbors.append((nx, iy, nz))

        if can_stand_at(world_map, nx, iy + 1, nz):
            above_head = world_map.get_block(nx, iy + 2, nz)
            if above_head is None or is_passable(above_head[0]):
                neighbors.append((nx, iy + 1, nz))

        if can_stand_at(world_map, nx, iy - 1, nz):
            neighbors.append((nx, iy - 1, nz))
            
        if can_stand_at(world_map, nx, iy - 2, nz):
             block_below2 = world_map.get_block(nx, iy - 3, nz)
             if block_below2 is not None and not is_dangerous(block_below2[0]):
                 neighbors.append((nx, iy - 2, nz))

    return neighbors

def heuristic(a, b):
    return abs(a[0] - b[0]) + abs(a[1] - b[1]) + abs(a[2] - b[2])

def find_path(world_map, start, goal, max_iterations=5000, timeout_ms=500):
    import time
    start_time = time.time()
    start = tuple(block_coord(c) for c in start)
    goal = tuple(block_coord(c) for c in goal)

    if not can_stand_at(world_map, start[0], start[1], start[2]):
        found_start = False
        for radius in range(1, 6):
            for dy in range(-radius, radius+1):
                for dx in range(-radius, radius+1):
                    for dz in range(-radius, radius+1):
                        if abs(dx) < radius and abs(dy) < radius and abs(dz) < radius:
                            continue
                        alt = (start[0]+dx, start[1]+dy, start[2]+dz)
                        if can_stand_at(world_map, alt[0], alt[1], alt[2]):
                            start = alt
                            found_start = True
                            break
                    if found_start: break
                if found_start: break
            if found_start: break
        
        if not found_start:
            return None

    margin = 16
    min_x = min(start[0], goal[0]) - margin
    max_x = max(start[0], goal[0]) + margin
    min_y = min(start[1], goal[1]) - margin
    max_y = max(start[1], goal[1]) + margin
    min_z = min(start[2], goal[2]) - margin
    max_z = max(start[2], goal[2]) + margin

    open_set = []
    tie_break = 0
    heapq.heappush(open_set, (0, 0, tie_break, start))
    came_from = {}
    g_score = {start: 0.0}
    
    iterations = 0

    while open_set and iterations < max_iterations:
        # Проверяем таймаут
        if (time.time() - start_time) * 1000 > timeout_ms:
            return None
            
        iterations += 1
        _, _, _, current = heapq.heappop(open_set)

        if current == goal:
            path = [current]
            while current in came_from:
                current = came_from[current]
                path.append(current)
            path.reverse()
            return path

        for neighbor in get_neighbors(world_map, *current):
            nx, ny, nz = neighbor
            if nx < min_x or nx > max_x or ny < min_y or ny > max_y or nz < min_z or nz > max_z:
                continue

            cost = 1.0
            if neighbor[1] > current[1]: cost += 2.0
            elif neighbor[1] < current[1]: cost += 0.5

            tentative = g_score[current] + cost
            if neighbor not in g_score or tentative < g_score[neighbor]:
                came_from[neighbor] = current
                g_score[neighbor] = tentative
                f_score = tentative + heuristic(neighbor, goal)
                tie_break += 1
                heapq.heappush(open_set, (f_score, tentative, tie_break, neighbor))

    return None

def build_route(world_map, bot_pos, target_pos, max_steps=20, blocked_positions=None):
    if blocked_positions:
        global BLOCKED_POSITIONS
        old_blocked = BLOCKED_POSITIONS.copy()
        BLOCKED_POSITIONS = set(tuple(p) for p in blocked_positions)
    else:
        old_blocked = None
        
    if isinstance(bot_pos, dict):
        start = (block_coord(bot_pos['x']), block_coord(bot_pos['y']), block_coord(bot_pos['z']))
    else:
        start = tuple(block_coord(c) for c in bot_pos)

    if isinstance(target_pos, dict):
        tx, ty, tz = block_coord(target_pos['x']), block_coord(target_pos['y']), block_coord(target_pos['z'])
    else:
        tx, ty, tz = block_coord(target_pos[0]), block_coord(target_pos[1]), block_coord(target_pos[2])

    goal = None
    if can_stand_at(world_map, tx, ty, tz):
        goal = (tx, ty, tz)
    else:
        for r in range(1, 6):
            for dx in range(-r, r+1):
                for dz in range(-r, r+1):
                    for dy in [0, 1, -1]:
                        nx, ny, nz = tx+dx, ty+dy, tz+dz
                        if can_stand_at(world_map, nx, ny, nz):
                            goal = (nx, ny, nz)
                            break
                    if goal: break
                if goal: break
            if goal: break

    if not goal:
        return None

    path = find_path(world_map, start, goal)
    
    if not path:
        return None

    # Проверяем: не слишком ли высокий маршрут?
    max_y_diff = 8
    for i, (x, y, z) in enumerate(path):
        if abs(y - start[1]) > max_y_diff:
            # Слишком высоко — бот не допрыгнет
            return None

    steps = [{"x": x, "y": y, "z": z} for x, y, z in path[1:max_steps+1]]
    
    if blocked_positions and old_blocked is not None:
        BLOCKED_POSITIONS = old_blocked
    
    if not steps:
        return [] 
        
    return steps

def _find_stand_y(world_map, sx, sy, sz, step_x, step_z, max_descent=3, safe_mode=False, allow_climb=False):
    sy_int = block_coord(sy)
    for y_offset in range(0, -max_descent - 1, -1):
        check_y = sy_int + y_offset
        if check_y < 0:
            continue
        below = world_map.get_block(step_x, check_y - 1, step_z)
        if below is not None and is_standable(below):
            if can_stand_at(world_map, step_x, check_y, step_z):
                return check_y
    if allow_climb:
        for y_offset in [1]:
            check_y = sy_int + y_offset
            below = world_map.get_block(step_x, check_y - 1, step_z)
            if below is not None and is_standable(below):
                if can_stand_at(world_map, step_x, check_y, step_z):
                    return check_y
    for check_y in [sy_int, sy_int - 1]:
        if can_stand_at(world_map, step_x, check_y, step_z):
            return check_y
    if allow_climb:
        if can_stand_at(world_map, step_x, sy_int + 1, step_z):
            return sy_int + 1
    if not safe_mode:
        if can_stand_at(world_map, step_x, sy_int, step_z):
            return sy_int
    return None


def build_blind_route(world_map, bot_pos, target_pos, blocked=False, max_dist=8, blocked_positions=None):
    if blocked_positions:
        global BLOCKED_POSITIONS
        old_blocked = BLOCKED_POSITIONS.copy()
        BLOCKED_POSITIONS = set(tuple(p) for p in blocked_positions)
    else:
        old_blocked = None
    if not target_pos: return None
    if isinstance(bot_pos, dict):
        sx, sy, sz = bot_pos['x'], bot_pos['y'], bot_pos['z']
    else:
        sx, sy, sz = bot_pos
    if isinstance(target_pos, dict):
        tx, ty, tz = target_pos['x'], target_pos['y'], target_pos['z']
    else:
        tx, ty, tz = target_pos
        
    dx = tx - sx
    dz = tz - sz
    
    if abs(dx) < 1.5 and abs(dz) < 1.5:
        return None
    
    steps = []
    visited = set()
    max_steps = min(max_dist, int(abs(dx) + abs(dz)) + 10)
    
    for i in range(1, max_steps + 1):
        dx = tx - sx
        dz = tz - sz
        
        if abs(dx) < 1.5 and abs(dz) < 1.5:
            break
        
        preferred_ndx = []
        if dx > 0.5:
            preferred_ndx.append(1)
        elif dx < -0.5:
            preferred_ndx.append(-1)
        else:
            preferred_ndx.append(0)
            
        preferred_ndz = []
        if dz > 0.5:
            preferred_ndz.append(1)
        elif dz < -0.5:
            preferred_ndz.append(-1)
        else:
            preferred_ndz.append(0)
        
        candidates = []
        for ndx in preferred_ndx:
            for ndz in preferred_ndz:
                if ndx == 0 and ndz == 0:
                    continue
                candidates.append((ndx, ndz, 0))
        
        for ndx in preferred_ndx:
            if ndx == 0:
                continue
            for ndz in [-1, 1]:
                if (ndx, ndz) not in [(c[0], c[1]) for c in candidates]:
                    candidates.append((ndx, ndz, 1))
        
        for ndz in preferred_ndz:
            if ndz == 0:
                continue
            for ndx in [-1, 1]:
                if (ndx, ndz) not in [(c[0], c[1]) for c in candidates]:
                    candidates.append((ndx, ndz, 1))
        
        for ndx in [-1, 0, 1]:
            for ndz in [-1, 0, 1]:
                if ndx == 0 and ndz == 0:
                    continue
                if (ndx, ndz) not in [(c[0], c[1]) for c in candidates]:
                    if dx > 0.5 and ndx == -1:
                        continue
                    if dx < -0.5 and ndx == 1:
                        continue
                    if dz > 0.5 and ndz == -1:
                        continue
                    if dz < -0.5 and ndz == 1:
                        continue
                    candidates.append((ndx, ndz, 2))
        
        scored_candidates = []
        for ndx, ndz, priority in candidates:
            cx = block_coord(sx) + ndx
            cz = block_coord(sz) + ndz
            use_safe = abs(ty - block_coord(sy)) > 20
            cy = _find_stand_y(world_map, sx, sy, sz, cx, cz, max_descent=3, safe_mode=use_safe, allow_climb=True)
            if cy is not None:
                pos_key = (cx, cy, cz)
                if pos_key in visited:
                    continue
                if pos_key in BLOCKED_POSITIONS:   # ПУНКТ 4: не ходим в забаненные блоки
                    continue
                last_y = steps[-1]['y'] if steps else block_coord(sy)
                if last_y - cy > 3:
                    continue
                dist_to_target = abs(cx - tx) + abs(cz - tz)
                height_penalty = 0
                if ty < cy:
                    height_penalty = (cy - ty) * 2
                descent_bonus = 0
                if last_y > cy:
                    descent_bonus = (last_y - cy) * 2
                score = priority * 100 + dist_to_target * 5 + height_penalty - descent_bonus
                scored_candidates.append((score, cx, cy, cz))
        
        scored_candidates.sort(key=lambda x: x[0])
        
        found = False
        for score, cx, cy, cz in scored_candidates:
            steps.append({"x": cx, "y": cy, "z": cz})
            visited.add((cx, cy, cz))
            sx, sy, sz = cx, cy, cz
            found = True
            break
        
        if not found:
            break
            
    if blocked_positions and old_blocked is not None:
        BLOCKED_POSITIONS = old_blocked
            
    return steps if steps else None

# Экспорт констант
PASSABLE_IDS = [bid for name, bid in BLOCK_IDS.items() if name in PASSABLE_NAMES]
WATER_ID = BLOCK_IDS.get('water', 9)
DANGEROUS_IDS = [bid for name, bid in BLOCK_IDS.items() if name in DANGEROUS_NAMES]
