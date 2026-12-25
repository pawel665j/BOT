import heapq
import json
import os
import sys

# Загружаем ID блоков
BLOCK_IDS = {}
if os.path.exists('block_ids.json'):
    with open('block_ids.json', 'r') as f:
        BLOCK_IDS = json.load(f)
    ID_TO_NAME = {v: k for k, v in BLOCK_IDS.items()}
else:
    ID_TO_NAME = {}

# 1. Проходимые блоки (сквозь них можно идти, они не мешают движению)
PASSABLE_NAMES = {
    'air', 'water', 'short_grass', 'fern', 'dead_bush', 'seagrass', 'tall_seagrass',
    'vine', 'glow_lichen', 'snow', 'lily_pad', 'cobweb', 'string', 'void_air', 'cave_air',
    'wheat', 'carrots', 'potatoes', 'beetroots' # Культуры тоже проходимы
}

# 2. Опасные блоки (по ним нельзя ходить и сквозь них нельзя)
DANGEROUS_NAMES = {'lava', 'fire', 'cactus', 'sweet_berry_bush', 'wither_rose'}

# 3. Калитки и двери — проходимы если открыты (metadata & 0x4)
GATE_IDS = {334, 592, 593, 594, 595, 596, 597, 598, 599, 600, 848, 849}
DOOR_IDS = {204, 244, 610, 611, 612, 613, 614, 615, 616, 617, 618, 854, 855, 1002, 1003, 1004, 1005, 1006, 1007, 1008, 1009}
TRAPDOOR_IDS = {297, 298, 299, 300, 301, 302, 303, 304, 305, 306, 490, 846, 847, 1010, 1011, 1012, 1013, 1014, 1015, 1016, 1017}

def is_open_gate(block_data):
    """Проверяет открыта ли калитка/дверь по metadata. block_data = (id, metadata)"""
    if block_data is None:
        return False
    bid, meta = block_data
    if bid in GATE_IDS or bid in DOOR_IDS or bid in TRAPDOOR_IDS:
        # Бит 0x4 = открыто (для калиток и дверей)
        return (meta & 0x4) != 0
    return False

def get_block_name(bid):
    return ID_TO_NAME.get(bid, f"unknown_{bid}")

def is_passable(bid):
    """Можно ли пройти сквозь этот блок (воздух, трава, вода)"""
    if bid == 0: return True
    name = get_block_name(bid)
    return name in PASSABLE_NAMES

def is_dangerous(bid):
    """Опасен ли блок (лава, огонь)"""
    name = get_block_name(bid)
    return name in DANGEROUS_NAMES

def is_water(bid):
    """Вода или лава — бот не умеет плавать"""
    if bid is None: return False
    name = get_block_name(bid)
    return name in ('water', 'lava', 'bubble_column')

def is_solid(bid_or_data):
    """Является ли блок твердым препятствием (стена, земля, забор). 
    На нем можно стоять, но сквозь него пройти нельзя.
    Принимает int (id) или tuple (id, metadata) для калиток/дверей."""
    if isinstance(bid_or_data, tuple):
        bid, meta = bid_or_data
        # Открытая калитка/дверь — не препятствие
        if is_open_gate(bid_or_data):
            return False
    else:
        bid = bid_or_data
    
    if bid == 0: return False
    if is_passable(bid): return False
    if is_dangerous(bid): return False
    return True

# Глобальный набор заблокированных позиций
BLOCKED_POSITIONS = set()

def add_blocked_position(x, y, z):
    BLOCKED_POSITIONS.add((int(x), int(y), int(z)))

def clear_blocked_positions():
    BLOCKED_POSITIONS.clear()

def can_stand_at(world_map, x, y, z, allow_unknown=True):
    """
    Может ли бот стоять в точке (x,y,z)?
    Условия:
    1. Под ногами (y-1) должен быть ТВЕРДЫЙ блок (земля, камень).
    2. На уровне ног (y) и головы (y+1) должно быть ПРОХОДИМОЕ пространство (воздух, трава).
    3. Никаких опасных блоков в зоне тела.
    
    allow_unknown=True: если чанк неизвестен, считаем что можно стоять
    (для навигации через неисследованную территорию).
    """
    ix, iy, iz = int(x), int(y), int(z)
    
    # Проверка черного списка
    if (ix, iy, iz) in BLOCKED_POSITIONS:
        return False

    # 1. Опора (под ногами)
    below = world_map.get_block(ix, iy - 1, iz)
    if below is None:
        if not allow_unknown:
            return False
        # Неизвестно — предполагаем твёрдую землю
    else:
        if not is_solid(below):
            return False

    # 2. Пространство для тела (ноги)
    feet = world_map.get_block(ix, iy, iz)
    if feet is not None:
        if is_solid(feet) or is_dangerous(feet[0]) or is_water(feet[0]):
            return False

    # 3. Пространство для головы
    head = world_map.get_block(ix, iy + 1, iz)
    if head is not None:
        if is_solid(head) or is_dangerous(head[0]) or is_water(head[0]):
            return False
            
    return True

def get_neighbors(world_map, x, y, z):
    """Куда можно сделать шаг из (x,y,z)"""
    neighbors = []
    directions = [(1, 0), (-1, 0), (0, 1), (0, -1)]
    
    ix, iy, iz = int(x), int(y), int(z)

    for dx, dz in directions:
        nx, nz = ix + dx, iz + dz
        
        # Вариант 1: Идем прямо (та же высота)
        if can_stand_at(world_map, nx, iy, nz):
            neighbors.append((nx, iy, nz))
            continue

        # Вариант 2: Прыжок вверх (на блок выше)
        # Проверяем, можем ли мы встать на Y+1
        if can_stand_at(world_map, nx, iy + 1, nz):
            # Важно: над головой (Y+2) должно быть пусто, иначе ударимся
            above_head = world_map.get_block(nx, iy + 2, nz)
            if above_head is None or is_passable(above_head[0]):
                neighbors.append((nx, iy + 1, nz))
                continue

        # Вариант 3: Спуск вниз (на блок ниже)
        if can_stand_at(world_map, nx, iy - 1, nz):
            neighbors.append((nx, iy - 1, nz))
            continue
            
        # Вариант 4: Спуск на 2 блока (только если внизу безопасно и нет лавы)
        if can_stand_at(world_map, nx, iy - 2, nz):
             block_below2 = world_map.get_block(nx, iy - 3, nz)
             if block_below2 is not None and not is_dangerous(block_below2[0]):
                 neighbors.append((nx, iy - 2, nz))
                 continue

    return neighbors

def heuristic(a, b):
    return abs(a[0] - b[0]) + abs(a[1] - b[1]) + abs(a[2] - b[2])

def find_path(world_map, start, goal, max_iterations=10000):
    """A* поиск пути с bounding box чтобы не уходить в бесконечность."""
    start = tuple(int(c) for c in start)
    goal = tuple(int(c) for c in goal)

    if not can_stand_at(world_map, start[0], start[1], start[2]):
        found_start = False
        for dy in [0, 1, -1]:
            for dx in [-1, 0, 1]:
                for dz in [-1, 0, 1]:
                    if dx == 0 and dy == 0 and dz == 0: continue
                    alt = (start[0]+dx, start[1]+dy, start[2]+dz)
                    if can_stand_at(world_map, alt[0], alt[1], alt[2]):
                        start = alt
                        found_start = True
                        break
                if found_start: break
            if found_start: break
        
        if not found_start:
            return None

    # Bounding box: не уходить дальше 32 блоков от прямой линии между стартом и целью
    # Это предотвращает "блуждание" A* в неизвестной территории
    margin = 32
    min_x = min(start[0], goal[0]) - margin
    max_x = max(start[0], goal[0]) + margin
    min_y = min(start[1], goal[1]) - margin
    max_y = max(start[1], goal[1]) + margin
    min_z = min(start[2], goal[2]) - margin
    max_z = max(start[2], goal[2]) + margin

    open_set = []
    # Tie-breaker: предпочитаем точки ближе к цели при равном f_score
    # Используем (f, -g, tie_break) чтобы heapq работал корректно
    tie_break = 0
    heapq.heappush(open_set, (0, 0, tie_break, start))
    came_from = {}
    g_score = {start: 0.0}
    
    iterations = 0

    while open_set and iterations < max_iterations:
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
            # Bounding box check
            nx, ny, nz = neighbor
            if nx < min_x or nx > max_x or ny < min_y or ny > max_y or nz < min_z or nz > max_z:
                continue

            cost = 1.0
            if neighbor[1] > current[1]: cost += 2.0 # Прыжок дороже
            elif neighbor[1] < current[1]: cost += 0.5 # Спуск дешевле

            tentative = g_score[current] + cost
            if neighbor not in g_score or tentative < g_score[neighbor]:
                came_from[neighbor] = current
                g_score[neighbor] = tentative
                f_score = tentative + heuristic(neighbor, goal)
                tie_break += 1
                # Добавляем tie-breaker: меньший f первым, при равном f — меньший tie_break
                heapq.heappush(open_set, (f_score, tentative, tie_break, neighbor))

    return None

def build_route(world_map, bot_pos, target_pos, max_steps=20, blocked_positions=None):
    """Построение маршрута"""
    if blocked_positions:
        global BLOCKED_POSITIONS
        BLOCKED_POSITIONS = set(tuple(p) for p in blocked_positions)
        
    if isinstance(bot_pos, dict):
        start = (int(bot_pos['x']), int(bot_pos['y']), int(bot_pos['z']))
    else:
        start = tuple(int(c) for c in bot_pos)

    if isinstance(target_pos, dict):
        tx, ty, tz = int(target_pos['x']), int(target_pos['y']), int(target_pos['z'])
    else:
        tx, ty, tz = int(target_pos[0]), int(target_pos[1]), int(target_pos[2])

    # Ищем цель, где можно стоять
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

    # Убираем стартовую точку
    steps = [{"x": x, "y": y, "z": z} for x, y, z in path[1:max_steps+1]]
    
    if not steps:
        return [] 
        
    return steps

def _find_stand_y(world_map, sx, sy, sz, step_x, step_z):
    """Находит Y на котором можно стоять в данной X,Z, или None."""
    # Сначала ищем твердую землю под ногами
    for y_offset in range(-5, 6):
        check_y = int(sy) + y_offset
        below = world_map.get_block(step_x, check_y - 1, step_z)
        if below is not None and is_solid(below):
            # Проверяем можно ли стоять на этой высоте
            if can_stand_at(world_map, step_x, check_y, step_z):
                return check_y
    # Если не нашли твердую землю — пробуем sy и sy±1
    for check_y in [int(sy), int(sy)+1, int(sy)-1]:
        if can_stand_at(world_map, step_x, check_y, step_z):
            return check_y
    return None


def build_blind_route(world_map, bot_pos, target_pos, blocked=False, max_dist=8, blocked_positions=None):
    """Прямой маршрут к цели с обходом препятствий.
    НЕ возвращает текущую позицию бота как шаг."""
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
    max_steps = min(max_dist, int(abs(dx) + abs(dz)) + 2)
    
    # Направление движения
    step_dx = 1 if dx > 0 else -1 if dx < 0 else 0
    step_dz = 1 if dz > 0 else -1 if dz < 0 else 0
    
    for i in range(1, max_steps + 1):
        base_x = int(sx + step_dx * i)
        base_z = int(sz + step_dz * i)
        
        if base_x == int(sx) and base_z == int(sz):
            continue
        
        # Пробуем прямой шаг
        candidates = [(base_x, base_z)]
        
        # Пробуем обход в стороны (перпендикулярно направлению)
        if step_dx != 0 and step_dz != 0:
            # Диагональ — пробуем смещения по X и Z отдельно
            candidates.extend([
                (base_x, int(sz + step_dz * (i-1))),
                (int(sx + step_dx * (i-1)), base_z),
                (base_x, base_z + 1),
                (base_x, base_z - 1),
                (base_x + 1, base_z),
                (base_x - 1, base_z),
            ])
        elif step_dx != 0:
            # Движемся по X — пробуем смещения по Z
            candidates.extend([
                (base_x, base_z + 1),
                (base_x, base_z - 1),
                (base_x, base_z + 2),
                (base_x, base_z - 2),
            ])
        else:
            # Движемся по Z — пробуем смещения по X
            candidates.extend([
                (base_x + 1, base_z),
                (base_x - 1, base_z),
                (base_x + 2, base_z),
                (base_x - 2, base_z),
            ])
        
        found = False
        for cx, cz in candidates:
            # Не добавляем дубликаты
            if any(s['x'] == cx and s['z'] == cz for s in steps):
                continue
            cy = _find_stand_y(world_map, sx, sy, sz, cx, cz)
            if cy is not None:
                steps.append({"x": cx, "y": cy, "z": cz})
                found = True
                break
        
        if not found:
            break
            
    return steps if steps else None

# Экспорт констант
PASSABLE_IDS = [bid for name, bid in BLOCK_IDS.items() if name in PASSABLE_NAMES]
WATER_ID = BLOCK_IDS.get('water', 9)
DANGEROUS_IDS = [bid for name, bid in BLOCK_IDS.items() if name in DANGEROUS_NAMES]