import struct
import os
import json
import hashlib

MAP_FILE = "world.map"
BLOCK_IDS_FILE = "block_ids.json"


class WorldMap:
    def __init__(self):
        self.chunks = {}  # (cx, cy, cz) -> {"hash": bytes(16), "blocks": {(x,y,z): (id, metadata)}}
        self.block_names = {}  # id -> name (для отладки)
        # Spatial index: block_id -> set((x,y,z))
        self.index_by_id = {}
        self._load_block_ids()
        self._load_map()

    def _load_block_ids(self):
        """Загружает таблицу id->name из JSON"""
        if os.path.exists(BLOCK_IDS_FILE):
            with open(BLOCK_IDS_FILE, 'r', encoding='utf-8') as f:
                name_to_id = json.load(f)
            self.block_names = {v: k for k, v in name_to_id.items()}

    def _load_map(self):
        """Загружает карту с диска и строит spatial index"""
        if not os.path.exists(MAP_FILE):
            return

        with open(MAP_FILE, 'rb') as f:
            header = f.read(6)
            if header != b'MCMAP\x00':
                print(f"[MAP] Invalid map file header", file=__import__('sys').stderr)
                return

            version = struct.unpack('B', f.read(1))[0]
            if version != 2:
                print(f"[MAP] Unknown version: {version}, expected 2", file=__import__('sys').stderr)
                return

            chunk_count = struct.unpack('I', f.read(4))[0]

            for _ in range(chunk_count):
                cx, cy, cz = struct.unpack('hhh', f.read(6))
                chunk_hash = f.read(16)
                block_count = struct.unpack('H', f.read(2))[0]

                blocks = {}
                for _ in range(block_count):
                    x, y, z = struct.unpack('hhh', f.read(6))
                    block_id = struct.unpack('H', f.read(2))[0]
                    metadata = struct.unpack('B', f.read(1))[0]
                    blocks[(x, y, z)] = (block_id, metadata)

                self.chunks[(cx, cy, cz)] = {
                    "hash": chunk_hash,
                    "blocks": blocks
                }

        self._rebuild_index()
        print(f"[MAP] Loaded {len(self.chunks)} chunks from disk", file=__import__('sys').stderr)

    def _save_map(self):
        """Сохраняет карту на диск"""
        with open(MAP_FILE, 'wb') as f:
            f.write(b'MCMAP\x00')
            f.write(struct.pack('B', 2))
            f.write(struct.pack('I', len(self.chunks)))

            for (cx, cy, cz), chunk in self.chunks.items():
                f.write(struct.pack('hhh', cx, cy, cz))
                f.write(chunk["hash"])
                f.write(struct.pack('H', len(chunk["blocks"])))

                for (x, y, z), (block_id, metadata) in chunk["blocks"].items():
                    f.write(struct.pack('hhh', x, y, z))
                    f.write(struct.pack('H', block_id))
                    f.write(struct.pack('B', metadata))

    def _calc_chunk_hash(self, blocks):
        """Считает полный MD5 хэш чанка. Возвращает bytes (16)."""
        data = b''.join(
            struct.pack('hhhHB', x, y, z, bid, meta)
            for x, y, z, bid, meta in sorted(blocks)
        )
        return hashlib.md5(data).digest()

    def _rebuild_index(self):
        """Полностью перестраивает spatial index из всех чанков"""
        self.index_by_id.clear()
        for chunk in self.chunks.values():
            for (x, y, z), (bid, _meta) in chunk["blocks"].items():
                self.index_by_id.setdefault(bid, set()).add((x, y, z))

    def _update_index_for_chunk(self, cx, cy, cz, old_blocks, new_blocks):
        """Инкрементально обновляет spatial index для одного чанка"""
        # Удаляем старые блоки из индекса
        if old_blocks:
            for (x, y, z), (bid, _meta) in old_blocks.items():
                if bid in self.index_by_id:
                    self.index_by_id[bid].discard((x, y, z))
                    if not self.index_by_id[bid]:
                        del self.index_by_id[bid]
        # Добавляем новые блоки
        for (x, y, z), (bid, _meta) in new_blocks.items():
            self.index_by_id.setdefault(bid, set()).add((x, y, z))

    def update_chunk(self, chunk_data):
        """
        Обновляет чанк. Мержит новые блоки с существующими (старые не удаляются).
        Возвращает True если чанк изменился.
        """
        cx = chunk_data["cx"]
        cy = chunk_data["cy"]
        cz = chunk_data["cz"]
        blocks = chunk_data["blocks"]

        # Мержим с существующими блоками
        if (cx, cy, cz) in self.chunks:
            block_dict = dict(self.chunks[(cx, cy, cz)]["blocks"])
            old_blocks = dict(self.chunks[(cx, cy, cz)]["blocks"])
        else:
            block_dict = {}
            old_blocks = {}

        # Добавляем/обновляем новые блоки
        for x, y, z, bid, meta in blocks:
            block_dict[(x, y, z)] = (bid, meta)

        # Пересчитываем хэш от полного набора
        full_blocks = [(x, y, z, bid, meta) for (x, y, z), (bid, meta) in block_dict.items()]
        new_hash = self._calc_chunk_hash(full_blocks)

        # Проверяем, изменился ли чанк
        if (cx, cy, cz) in self.chunks:
            if self.chunks[(cx, cy, cz)]["hash"] == new_hash:
                return False

        self.chunks[(cx, cy, cz)] = {
            "hash": new_hash,
            "blocks": block_dict
        }

        self._update_index_for_chunk(cx, cy, cz, old_blocks, block_dict)
        return True

    def get_block(self, x, y, z):
        """Возвращает (id, metadata) блока или None"""
        cx, cy, cz = x // 16, y // 16, z // 16
        if (cx, cy, cz) not in self.chunks:
            return None
        return self.chunks[(cx, cy, cz)]["blocks"].get((x, y, z))

    def get_block_name(self, x, y, z):
        """Возвращает имя блока (для отладки)"""
        result = self.get_block(x, y, z)
        if result is None:
            return None
        block_id, _ = result
        return self.block_names.get(block_id, f"unknown_{block_id}")

    def get_chunk_blocks(self, cx, cy, cz):
        """Возвращает все блоки чанка как dict"""
        if (cx, cy, cz) not in self.chunks:
            return {}
        return self.chunks[(cx, cy, cz)]["blocks"]

    # === SPATIAL INDEX METHODS ===

    def find_blocks_by_id(self, block_id):
        """Возвращает множество координат (x,y,z) блоков с данным id"""
        return set(self.index_by_id.get(block_id, set()))

    def find_blocks_by_name(self, name):
        """Возвращает множество координат блоков с данным именем"""
        bid = None
        # Ищем id по имени в block_names (id->name)
        for id_val, id_name in self.block_names.items():
            if id_name == name:
                bid = id_val
                break
        if bid is None:
            return set()
        return self.find_blocks_by_id(bid)

    def find_nearest(self, pos, block_id_or_name, max_dist=None):
        """
        Находит ближайший блок к позиции.
        pos = {'x': float, 'y': float, 'z': float} или (x, y, z)
        block_id_or_name = int (id) или str (name)
        max_dist = максимальное расстояние (евклидово) или None
        Возвращает (x, y, z, distance) или None
        """
        if isinstance(pos, dict):
            px, py, pz = pos['x'], pos['y'], pos['z']
        else:
            px, py, pz = pos

        if isinstance(block_id_or_name, int):
            coords = self.index_by_id.get(block_id_or_name, set())
        else:
            coords = self.find_blocks_by_name(block_id_or_name)

        if not coords:
            return None

        nearest = None
        best_dist = float('inf')

        for x, y, z in coords:
            dx = x - px
            dy = y - py
            dz = z - pz
            dist = (dx * dx + dy * dy + dz * dz) ** 0.5

            if max_dist is not None and dist > max_dist:
                continue
            if dist < best_dist:
                best_dist = dist
                nearest = (x, y, z)

        if nearest is None:
            return None
        return (*nearest, best_dist)

    def find_in_radius(self, pos, block_id_or_name, radius):
        """
        Находит все блоки данного типа в радиусе.
        Возвращает список [(x, y, z, distance), ...] отсортированный по расстоянию.
        """
        if isinstance(pos, dict):
            px, py, pz = pos['x'], pos['y'], pos['z']
        else:
            px, py, pz = pos

        if isinstance(block_id_or_name, int):
            coords = self.index_by_id.get(block_id_or_name, set())
        else:
            coords = self.find_blocks_by_name(block_id_or_name)

        result = []
        r2 = radius * radius
        for x, y, z in coords:
            dx = x - px
            dy = y - py
            dz = z - pz
            dist2 = dx * dx + dy * dy + dz * dz
            if dist2 <= r2:
                dist = dist2 ** 0.5
                result.append((x, y, z, dist))

        result.sort(key=lambda t: t[3])
        return result

    def save(self):
        """Сохраняет карту на диск"""
        self._save_map()
        print(f"[MAP] Saved {len(self.chunks)} chunks to disk", file=__import__('sys').stderr)


# Тест
if __name__ == "__main__":
    import sys

    wm = WorldMap()

    # Тестовый чанк с разными блоками
    test_blocks = []
    for x in range(16):
        for z in range(16):
            for y in range(64, 68):
                if y == 64:
                    test_blocks.append((x, y, z, 1, 0))  # stone
                elif y == 65:
                    test_blocks.append((x, y, z, 192, 0))  # farmland
                elif y == 66:
                    if x == 5 and z == 5:
                        test_blocks.append((x, y, z, 191, 7))  # wheat mature
                    else:
                        test_blocks.append((x, y, z, 0, 0))  # air

    changed = wm.update_chunk({
        "cx": 0, "cy": 4, "cz": 0,
        "blocks": test_blocks
    })
    print(f"Chunk changed: {changed}")

    # Spatial index tests
    print(f"Farmland count: {len(wm.find_blocks_by_id(192))}")
    print(f"Wheat count: {len(wm.find_blocks_by_name('wheat'))}")

    nearest_wheat = wm.find_nearest({'x': 0, 'y': 66, 'z': 0}, 191)
    print(f"Nearest wheat: {nearest_wheat}")

    in_radius = wm.find_in_radius({'x': 0, 'y': 66, 'z': 0}, 'farmland', 10)
    print(f"Farmland in radius 10: {len(in_radius)}")

    wm.save()
