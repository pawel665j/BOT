import struct
import os
import json
import hashlib
import time

MAP_FILE = "world.map"
BLOCK_IDS_FILE = "block_ids.json"
MAX_CHUNKS_IN_MEMORY = 500  # Лимит чанков в RAM (LRU-кэш)

class WorldMap:
    def __init__(self):
        self.chunks = {}  # (cx, cy, cz) -> {"hash": bytes(16), "blocks": {(x,y,z): (id, metadata)}}
        self.block_names = {} # name -> id
        self.index_by_id = {} # Spatial index: block_id -> set((x,y,z))
        self.chunk_access_time = {}  # LRU: (cx,cy,cz) -> timestamp последнего доступа
        self.risk_map = {}  # (x,y,z) -> risk_score (слоёй опасностей)
        self._disk_chunks = set()  # Чанки, которые есть на диске (для загрузки)
        self._load_block_ids()
        self._load_map()

    def _load_block_ids(self):
        if os.path.exists(BLOCK_IDS_FILE):
            with open(BLOCK_IDS_FILE, 'r', encoding='utf-8') as f:
                name_to_id = json.load(f)
            # Важно: сохраняем как { "stone": 1, "dirt": 2 }
            self.block_names = name_to_id 
        else:
            print(f"[MAP] WARNING: {BLOCK_IDS_FILE} not found! Binary saving will use ID 0 for all blocks.")

    def _load_map(self):
        if not os.path.exists(MAP_FILE):
            return
        try:
            with open(MAP_FILE, 'rb') as f:
                header = f.read(6)
                if header != b'MCMAP\x00': return
                version = struct.unpack('B', f.read(1))[0]
                if version != 2: return
                chunk_count = struct.unpack('I', f.read(4))[0]

                for _ in range(chunk_count):
                    cx, cy, cz = struct.unpack('hhh', f.read(6))
                    chunk_hash = f.read(16)
                    block_count = struct.unpack('H', f.read(2))[0]
                    blocks = {}
                    for _ in range(block_count):
                        x, y, z = struct.unpack('hhh', f.read(6))
                        bid = struct.unpack('H', f.read(2))[0]
                        meta = struct.unpack('B', f.read(1))[0]
                        blocks[(x, y, z)] = (bid, meta)
                    self.chunks[(cx, cy, cz)] = {"hash": chunk_hash, "blocks": blocks}
                    self._disk_chunks.add((cx, cy, cz))
            self._rebuild_index()
            print(f"[MAP] Loaded {len(self.chunks)} chunks from disk.")
        except Exception as e:
            print(f"[MAP] Load error: {e}", file=__import__('sys').stderr)

    def _rebuild_index(self):
        self.index_by_id.clear()
        for chunk in self.chunks.values():
            for (x, y, z), (bid, _meta) in chunk["blocks"].items():
                self.index_by_id.setdefault(bid, set()).add((x, y, z))

    def _incremental_index_update(self, chunk_key, old_blocks, new_blocks):
        """Инкрементальное обновление индекса при изменении одного чанка."""
        # Удаляем старые блокы из индекса
        for coord, (bid, _meta) in old_blocks.items():
            if bid in self.index_by_id:
                self.index_by_id[bid].discard(coord)
                if not self.index_by_id[bid]:
                    del self.index_by_id[bid]
        # Добавляем новые блоки в индекс
        for coord, (bid, _meta) in new_blocks.items():
            self.index_by_id.setdefault(bid, set()).add(coord)

    def _load_chunk_from_disk(self, chunk_key):
        """Загружает чанк с диска в RAM."""
        if chunk_key not in self._disk_chunks:
            return None
        if not os.path.exists(MAP_FILE):
            return None
        try:
            with open(MAP_FILE, 'rb') as f:
                header = f.read(6)
                if header != b'MCMAP\x00': return None
                version = struct.unpack('B', f.read(1))[0]
                if version != 2: return None
                chunk_count = struct.unpack('I', f.read(4))[0]

                for _ in range(chunk_count):
                    cx, cy, cz = struct.unpack('hhh', f.read(6))
                    chunk_hash = f.read(16)
                    block_count = struct.unpack('H', f.read(2))[0]
                    if (cx, cy, cz) == chunk_key:
                        blocks = {}
                        for _ in range(block_count):
                            x, y, z = struct.unpack('hhh', f.read(6))
                            bid = struct.unpack('H', f.read(2))[0]
                            meta = struct.unpack('B', f.read(1))[0]
                            blocks[(x, y, z)] = (bid, meta)
                        return {"hash": chunk_hash, "blocks": blocks}
                    else:
                        # Пропускаем блоки этого чанка
                        f.seek(block_count * 9, 1)  # 9 байт на блок
            return None
        except Exception as e:
            print(f"[MAP] Error loading chunk from disk: {e}")
            return None

    def get_block(self, x, y, z):
        cx, cy, cz = x // 16, y // 16, z // 16
        key = (cx, cy, cz)
        
        # Если чанк в RAM — возвращаем
        if key in self.chunks:
            self.chunk_access_time[key] = time.time()
            return self.chunks[key]["blocks"].get((x, y, z))
        
        # Если чанк на диске — подгружаем в RAM
        if key in self._disk_chunks:
            chunk_data = self._load_chunk_from_disk(key)
            if chunk_data:
                # Проверяем LRU перед добавлением
                if len(self.chunks) >= MAX_CHUNKS_IN_MEMORY:
                    self._evict_oldest_chunk()
                self.chunks[key] = chunk_data
                self.chunk_access_time[key] = time.time()
                # Инкрементально обновляем индекс
                self._incremental_index_update(key, {}, chunk_data["blocks"])
                print(f"[MAP] Loaded chunk {key} from disk to RAM.")
                return chunk_data["blocks"].get((x, y, z))
        
        return None

    def update_chunk(self, chunk_data):
        cx = chunk_data["cx"]
        cy = chunk_data["cy"]
        cz = chunk_data["cz"]
        new_blocks_list = chunk_data["blocks"]

        key = (cx, cy, cz)
        
        # Если чанк на диске — подгружаем
        if key not in self.chunks and key in self._disk_chunks:
            old_chunk = self._load_chunk_from_disk(key)
            if old_chunk:
                self.chunks[key] = old_chunk
            else:
                self.chunks[key] = {"hash": b'\x00'*16, "blocks": {}}
            self._disk_chunks.discard(key)
        elif key not in self.chunks:
            self.chunks[key] = {"hash": b'\x00'*16, "blocks": {}}
        
        # LRU: фиксируем время доступа
        self.chunk_access_time[key] = time.time()
        
        # Выталкивание старых чанков если превышен лимит
        if len(self.chunks) > MAX_CHUNKS_IN_MEMORY:
            self._evict_oldest_chunk()
        
        chunk_entry = self.chunks[key]
        # Полная замена: старые блоки заменяются новыми данными от JS
        old_blocks = dict(chunk_entry["blocks"])  # Копия для инкрементального обновления
        block_dict = {}  # НОВЫЙ словарь — полная замена!
        changed = False

        for x, y, z, bid, meta in new_blocks_list:
            if isinstance(bid, str):
                actual_id = self.block_names.get(bid, 0)
            else:
                actual_id = bid

            coord = (x, y, z)
            block_dict[coord] = (actual_id, meta)
            if old_blocks.get(coord) != (actual_id, meta):
                changed = True
        
        # Проверяем удалённые блоки (были в old_blocks, нет в new_blocks)
        if set(old_blocks.keys()) != set(block_dict.keys()):
            changed = True

        chunk_entry["blocks"] = block_dict

        if changed:
            # Инкрементальное обновление индекса
            self._incremental_index_update(key, old_blocks, block_dict)
            full_blocks = sorted([(x, y, z, bid, meta) for (x, y, z), (bid, meta) in block_dict.items()])
            chunk_entry["hash"] = self._calc_chunk_hash(full_blocks)
            return True
        return False

    def _evict_oldest_chunk(self):
        """Выталкивает самый старый чанк на диск (LRU)."""
        if not self.chunk_access_time:
            return
        # Находим чанк с минимальным timestamp
        oldest_key = min(self.chunk_access_time, key=self.chunk_access_time.get)
        # Сохраняем на диск
        self._save_chunk_to_disk(oldest_key)
        # Удаляем из RAM
        if oldest_key in self.chunks:
            # Удаляем блоки из индекса перед удалением чанка
            old_blocks = self.chunks[oldest_key]["blocks"]
            for coord, (bid, _meta) in old_blocks.items():
                if bid in self.index_by_id:
                    self.index_by_id[bid].discard(coord)
                    if not self.index_by_id[bid]:
                        del self.index_by_id[bid]
            del self.chunks[oldest_key]
        del self.chunk_access_time[oldest_key]
        self._disk_chunks.add(oldest_key)
        print(f"[MAP] Evicted chunk {oldest_key} to disk (LRU). RAM chunks: {len(self.chunks)}")

    def _save_chunk_to_disk(self, chunk_key):
        """Дописывает один чанк в конец world.map (append mode)."""
        if chunk_key not in self.chunks:
            return
        cx, cy, cz = chunk_key
        chunk = self.chunks[chunk_key]
        try:
            with open(MAP_FILE, 'ab') as f:
                f.write(struct.pack('hhh', cx, cy, cz))
                f.write(chunk["hash"])
                f.write(struct.pack('H', len(chunk["blocks"])))
                for (x, y, z), (bid, meta) in chunk["blocks"].items():
                    f.write(struct.pack('hhhHB', x, y, z, bid, meta))
        except Exception as e:
            print(f"[MAP] Error saving chunk to disk: {e}")

    def _compact_map(self):
        """Пересоздаёт world.map, удаляя дубликаты чанков."""
        # Собираем все чанки (RAM + диск)
        all_chunks = {}
        for key, chunk in self.chunks.items():
            all_chunks[key] = chunk
        
        # Загружаем чанки с диска, которых нет в RAM
        for key in self._disk_chunks:
            if key not in all_chunks:
                chunk = self._load_chunk_from_disk(key)
                if chunk:
                    all_chunks[key] = chunk
        
        # Перезаписываем файл
        with open(MAP_FILE, 'wb') as f:
            f.write(b'MCMAP\x00')
            f.write(struct.pack('B', 2))
            f.write(struct.pack('I', len(all_chunks)))
            for (cx, cy, cz), chunk in all_chunks.items():
                f.write(struct.pack('hhh', cx, cy, cz))
                f.write(chunk["hash"])
                f.write(struct.pack('H', len(chunk["blocks"])))
                for (x, y, z), (bid, meta) in chunk["blocks"].items():
                    f.write(struct.pack('hhhHB', x, y, z, bid, meta))
        
        self._disk_chunks = set(all_chunks.keys()) - set(self.chunks.keys())
        print(f"[MAP] Compacted map: {len(all_chunks)} total chunks.")

    def add_risk(self, x, y, z, amount=1):
        """Увеличивает risk_score в радиусе 3 блоков от координат."""
        for dx in range(-3, 4):
            for dy in range(-3, 4):
                for dz in range(-3, 4):
                    coord = (x + dx, y + dy, z + dz)
                    self.risk_map[coord] = self.risk_map.get(coord, 0) + amount
        print(f"[MAP] Risk added at ({x},{y},{z}) +{amount}. Radius 3.")

    def get_risk(self, x, y, z):
        """Возвращает risk_score для координаты (0 если нет записи)."""
        return self.risk_map.get((x, y, z), 0)

    def get_risk_penalty(self, x, y, z):
        """Возвращает штраф для pathfinding (0.0 - 1.0) на основе risk_score."""
        risk = self.get_risk(x, y, z)
        # Штраф: risk_score / 10, максимум 1.0
        return min(risk / 10.0, 1.0)

    def _calc_chunk_hash(self, blocks):
        # Теперь здесь гарантированно будут числа (bid в формате 'H' - unsigned short)
        data = b''.join(struct.pack('hhhHB', x, y, z, bid, meta) for x, y, z, bid, meta in blocks)
        return hashlib.md5(data).digest()

    def find_blocks_by_id(self, block_id):
        return set(self.index_by_id.get(block_id, set()))

    def find_blocks_by_name(self, name):
        # Конвертируем имя в ID для поиска по индексу
        bid = self.block_names.get(name)
        if bid is not None:
            return self.find_blocks_by_id(bid)
        return set()

    def find_nearest(self, pos, block_id_or_name, max_dist=None):
        if isinstance(pos, dict): px, py, pz = pos['x'], pos['y'], pos['z']
        else: px, py, pz = pos

        if isinstance(block_id_or_name, int): 
            coords = self.index_by_id.get(block_id_or_name, set())
        else: 
            coords = self.find_blocks_by_name(block_id_or_name)

        if not coords: return None

        nearest = None
        best_dist = float('inf')
        for x, y, z in coords:
            dist = ((x-px)**2 + (y-py)**2 + (z-pz)**2)**0.5
            if max_dist is not None and dist > max_dist: continue
            if dist < best_dist:
                best_dist = dist
                nearest = (x, y, z)
        return (*nearest, best_dist) if nearest else None

    def find_in_radius(self, pos, block_id_or_name, radius):
        if isinstance(pos, dict): px, py, pz = pos['x'], pos['y'], pos['z']
        else: px, py, pz = pos

        if isinstance(block_id_or_name, int): 
            coords = self.index_by_id.get(block_id_or_name, set())
        else: 
            coords = self.find_blocks_by_name(block_id_or_name)

        result = []
        r2 = radius * radius
        for x, y, z in coords:
            dist2 = (x-px)**2 + (y-py)**2 + (z-pz)**2
            if dist2 <= r2: result.append((x, y, z, dist2**0.5))
        result.sort(key=lambda t: t[3])
        return result

    def save(self):
        """Полное сохранение: RAM чанки + компакция диска."""
        self._compact_map()
