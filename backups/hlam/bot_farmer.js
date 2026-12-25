const mineflayer = require('mineflayer');
const { pathfinder, Movements, goals } = require('mineflayer-pathfinder');
const { Vec3 } = require('vec3');

// ======================= КОНФИГУРАЦИЯ =======================
const BOT_NAME = 'FarmerBot';
const SERVER = { host: 'localhost', port: 12525, version: '1.21.4' };

// Поле – многоугольник (список вершин, Y одинаков)
const FIELD_POLYGON = [
  new Vec3(-11, 67, 1),
  new Vec3(-11, 67, -10),
  new Vec3(-18, 67, -10),
  new Vec3(-18, 67, 1)
];

// Сундуки
const CHESTS = {
  supply: new Vec3(-13, 68, 2),    // мотыги, семена, вёдра
  harvest: new Vec3(-8, 68, 1),    // только пшеница
  compost: new Vec3(-15, 68, -9)   // излишки семян
};

const TIMEOUT_GOTO = 10000; // Уменьшил до 10 сек, чтобы быстрее понимал что путь закрыт
const TIMEOUT_CONTAINER = 5000;
const TIMEOUT_DIG = 5000;

let fieldBlocks = [];
let movements = null;
const bot = mineflayer.createBot({
  host: SERVER.host,
  port: SERVER.port,
  username: BOT_NAME,
  auth: 'offline',
  version: SERVER.version
});
bot.loadPlugin(pathfinder);

function log(msg) { console.log(`[🌾 ${new Date().toLocaleTimeString()}] ${msg}`); }
function sleep(ms) { return new Promise(r => setTimeout(r, ms)); }

function withTimeout(promise, ms, errorMessage = 'Timeout') {
  return Promise.race([
    promise,
    new Promise((_, reject) => setTimeout(() => reject(new Error(errorMessage)), ms))
  ]);
}

// ==================== ГЕОМЕТРИЯ ====================
function isPointInPolygon(point, vertices) {
  let inside = false;
  for (let i = 0, j = vertices.length - 1; i < vertices.length; j = i++) {
    const xi = vertices[i].x, zi = vertices[i].z;
    const xj = vertices[j].x, zj = vertices[j].z;
    const intersect = ((zi > point.z) !== (zj > point.z)) &&
      (point.x < (xj - xi) * (point.z - zi) / (zj - zi) + xi);
    if (intersect) inside = !inside;
  }
  return inside;
}

function generateFieldBlocks() {
  const blocks = [];
  const y = FIELD_POLYGON[0].y;
  const minX = Math.min(...FIELD_POLYGON.map(p => p.x));
  const maxX = Math.max(...FIELD_POLYGON.map(p => p.x));
  const minZ = Math.min(...FIELD_POLYGON.map(p => p.z));
  const maxZ = Math.max(...FIELD_POLYGON.map(p => p.z));
  for (let x = minX; x <= maxX; x++) {
    for (let z = minZ; z <= maxZ; z++) {
      const pos = new Vec3(x, y, z);
      if (isPointInPolygon(pos, FIELD_POLYGON)) blocks.push(pos);
    }
  }
  log(`🌾 Поле: ${blocks.length} блоков`);
  return blocks;
}

// ==================== УМНОЕ ДВИЖЕНИЕ (ИСПРАВЛЕНО) ====================
async function smartGoto(targetPos) {
  await bot.waitForChunksToLoad();
  await sleep(100);
  
  // Если уже рядом - не идем
  const dist = bot.entity.position.distanceTo(targetPos);
  if (dist <= 3) return true;

  try {
    // Пытаемся подойти
    await withTimeout(bot.pathfinder.goto(new goals.GoalNear(targetPos.x, targetPos.y, targetPos.z, 1.5)), TIMEOUT_GOTO);
    
    // ГЛАВНАЯ ПРОВЕРКА: Если после попытки пути мы все еще далеко (> 4.5 блоков) - значит путь заблокирован
    const finalDist = bot.entity.position.distanceTo(targetPos);
    if (finalDist > 4.5) {
        // log(`⚠️ Блок ${targetPos} недоступен (забор/стена), пропускаю.`);
        return false;
    }
    return true;
  } catch (err) {
    // Если pathfinder упал с ошибкой - тоже считаем что путь невозможен
    return false;
  }
}

// ==================== РАБОТА С СУНДУКАМИ ====================
// ИСПРАВЛЕНО: Проверяет инвентарь ПЕРЕД походом!
async function takeFromSupply(itemName, count = 1) {
  // 1. Проверяем, есть ли уже это у нас
  const existingItem = bot.inventory.items().find(i => i.name === itemName);
  if (existingItem && existingItem.count >= count) {
    // log(`✅ ${itemName} уже есть (${existingItem.count})`);
    return true;
  }

  // 2. Только если нет - идем к сундуку
  log(`📦 Иду в сундук за ${itemName}...`);
  if (!await smartGoto(CHESTS.supply)) return false;
  
  const block = bot.blockAt(CHESTS.supply);
  if (!block || !block.name.includes('chest')) return false;
  
  try {
    const chest = await withTimeout(bot.openContainer(block), TIMEOUT_CONTAINER);
    const item = chest.containerItems().find(i => i.name === itemName);
    if (item && item.count >= count) {
      await chest.withdraw(item.type, null, count);
      log(`✅ Взял ${count} x ${itemName}`);
      await chest.close();
      await sleep(500);
      return true;
    }
    await chest.close();
  } catch (err) {}
  return false;
}

// Взять ЛЮБУЮ мотыгу (если конкретной нет)
async function takeAnyHoe() {
    if (bot.inventory.items().find(i => i.name.includes('hoe'))) return true;
    
    log(`📦 Иду за любой мотыгой...`);
    if (!await smartGoto(CHESTS.supply)) return false;
    
    const block = bot.blockAt(CHESTS.supply);
    if (!block || !block.name.includes('chest')) return false;
    
    try {
        const chest = await withTimeout(bot.openContainer(block), TIMEOUT_CONTAINER);
        const anyHoe = chest.containerItems().find(i => i.name.includes('hoe'));
        if (anyHoe) {
            await chest.withdraw(anyHoe.type, null, 1);
            log(`✅ Взял мотыгу: ${anyHoe.name}`);
            await chest.close();
            await sleep(500);
            return true;
        }
        await chest.close();
    } catch (err) {}
    return false;
}

async function ensureHoe() {
  // Если мотыга есть - просто берем в руку и выходим. К сундуку НЕ ИДЕМ.
  const hoe = bot.inventory.items().find(i => i.name.includes('hoe'));
  if (hoe) {
    if (bot.heldItem !== hoe) await bot.equip(hoe, 'hand');
    return true;
  }
  // Если нет - пробуем взять любую
  return await takeAnyHoe();
}

async function ensureWaterBucket() {
  const existing = bot.inventory.items().find(i => i.name === 'water_bucket');
  if (existing) return true;
  return await takeFromSupply('water_bucket', 1);
}

async function depositWheatOnly() {
  const wheat = bot.inventory.items().filter(i => i.name === 'wheat');
  if (wheat.length === 0) return false; // Нечего сдавать

  log(`📦 Иду сдавать пшеницу...`);
  if (!await smartGoto(CHESTS.harvest)) return false;
  
  const block = bot.blockAt(CHESTS.harvest);
  if (!block || !block.name.includes('chest')) return false;
  
  try {
    const chest = await withTimeout(bot.openContainer(block), TIMEOUT_CONTAINER);
    for (const item of wheat) {
      await chest.deposit(item.type, null, item.count);
    }
    log(`✅ Сдал пшеницу`);
    await chest.close();
    await sleep(500);
    return true;
  } catch (err) {
    return false;
  }
}

async function depositExcessSeeds() {
  const seedsItem = bot.inventory.items().find(i => i.name === 'wheat_seeds');
  if (!seedsItem || seedsItem.count <= 64) return false; // Храним запас
  
  const excess = seedsItem.count - 64;
  log(`📦 Сдаю лишние семена (${excess})...`);
  if (!await smartGoto(CHESTS.compost)) return false;
  
  const block = bot.blockAt(CHESTS.compost);
  if (!block || !block.name.includes('chest')) return false;
  
  try {
    const chest = await withTimeout(bot.openContainer(block), TIMEOUT_CONTAINER);
    await chest.deposit(seedsItem.type, null, excess);
    log(`✅ Сдал излишки`);
    await chest.close();
    await sleep(500);
    return true;
  } catch (err) {
    return false;
  }
}

// ==================== СЕМЕНА (СТРОГАЯ ЛОГИКА) ====================
async function getSeeds(neededCount) {
  // 1. Проверяем карман
  let seeds = bot.inventory.items().find(i => i.name === 'wheat_seeds');
  if (seeds && seeds.count >= neededCount) {
      // log(`✅ Семян достаточно (${seeds.count})`);
      return true;
  }

  // 2. Пробуем взять из сундука
  log(`⚠️ Мало семян (${seeds?.count || 0}), иду в сундук...`);
  if (await takeFromSupply('wheat_seeds', neededCount)) {
      return true;
  }

  // 3. Только если в сундуке нет - косим траву
  log(`⚠️ В сундуке нет семян, иду косить траву...`);
  const grassBlocks = bot.findBlocks({
    matching: (b) => ['tall_grass', 'short_grass', 'grass', 'fern'].includes(b.name),
    maxDistance: 30,
    count: 50
  });
  
  for (const pos of grassBlocks) {
    const currentSeeds = bot.inventory.items().find(i => i.name === 'wheat_seeds')?.count || 0;
    if (currentSeeds >= neededCount) return true;
    
    if (await smartGoto(pos)) {
      const block = bot.blockAt(pos);
      if (block) {
        try {
          await withTimeout(bot.dig(block), TIMEOUT_DIG);
          await sleep(200);
        } catch (err) {}
      }
    }
  }
  
  // Финальная проверка
  const finalSeeds = bot.inventory.items().find(i => i.name === 'wheat_seeds')?.count || 0;
  return finalSeeds >= neededCount;
}

// ==================== ВОДА ====================
async function setupWater() {
  if (!await ensureWaterBucket()) return false;
  const center = new Vec3(-14.5, 67, -4.5); // Центр поля (-11 до -18, 1 до -10)
  if (bot.blockAt(center)?.name === 'water') return true;
  
  if (!await smartGoto(center)) return false;
  
  const block = bot.blockAt(center);
  if (block && block.name !== 'air') {
    try {
      await withTimeout(bot.dig(block), TIMEOUT_DIG);
      await sleep(500);
    } catch (err) { return false; }
  }
  
  const bucket = bot.inventory.items().find(i => i.name === 'water_bucket');
  if (!bucket) return false;
  await bot.equip(bucket, 'hand');
  const ground = bot.blockAt(center.offset(0, -1, 0));
  if (ground) {
    await bot.placeBlock(ground, new Vec3(0, 1, 0));
    log('💧 Вода установлена');
    return true;
  }
  return false;
}

// ==================== РАБОТА НА ПОЛЕ ====================
async function harvestField() {
  let harvested = 0;
  for (const pos of fieldBlocks) {
    const cropPos = pos.offset(0, 1, 0);
    const crop = bot.blockAt(cropPos);
    if (crop && crop.name === 'wheat' && crop.metadata === 7) {
      if (!await smartGoto(cropPos)) continue;
      try {
        await withTimeout(bot.dig(crop), TIMEOUT_DIG);
        harvested++;
        await sleep(300);
      } catch (err) {}
    }
  }
  if (harvested > 0) log(`✅ Собрано ${harvested} пшеницы`);
}

async function plowField() {
  if (!await ensureHoe()) return false;
  
  let plowed = 0;
  for (const pos of fieldBlocks) {
    const block = bot.blockAt(pos);
    // Пропускаем воду, пашню и всё, что не земля/трава
    if (!block || block.name === 'water' || block.name === 'farmland') continue;
    if (block.name !== 'dirt' && block.name !== 'grass_block') continue;

    if (await smartGoto(pos)) {
        const current = bot.blockAt(pos);
        if (current && current.name !== 'farmland') {
          try {
            await withTimeout(bot.activateBlock(current), 5000);
            plowed++;
            await sleep(300);
          } catch (err) {}
        }
    }
  }
  if (plowed > 0) log(`✅ Вспахано ${plowed} блоков`);
}

async function plantSeeds() {
  // Ждём обновления чанков после вспашки
  await bot.waitForChunksToLoad();
  await sleep(500);
  
  // Считаем свободные грядки
  let need = 0;
  for (const pos of fieldBlocks) {
    const ground = bot.blockAt(pos);
    const above = bot.blockAt(pos.offset(0, 1, 0));
    if (ground && ground.name === 'farmland' && above && above.name === 'air') {
      need++;
    }
  }
  
  if (need === 0) return false;
  
  log(`🌱 Нужно семян: ${need}`);
  
  // ИСПРАВЛЕНО: Используем строгую функцию getSeeds
  if (!await getSeeds(need)) {
      log(`❌ Не удалось найти семена`);
      return false;
  }
  
  const seedsItem = bot.inventory.items().find(i => i.name === 'wheat_seeds');
  if (!seedsItem) return false;
  await bot.equip(seedsItem, 'hand');
  
  let planted = 0;
  for (const pos of fieldBlocks) {
    const ground = bot.blockAt(pos);
    const above = bot.blockAt(pos.offset(0, 1, 0));
    
    // Пропускаем воду и занятые блоки
    if (!ground || ground.name === 'water') continue;
    if (above && above.name !== 'air') continue;
    if (ground.name !== 'farmland') continue;

    if (await smartGoto(pos)) {
        try {
            await withTimeout(bot.placeBlock(ground, new Vec3(0, 1, 0)), 5000);
            planted++;
            await sleep(200);
        } catch (err) {}
    }
  }
  if (planted > 0) log(`✅ Посажено ${planted} семян`);
}

// ==================== ОЖИДАНИЕ РОСТА ====================
async function waitForGrowth() {
  log(`⏳ Ожидание роста...`);
  while (true) {
    await sleep(10000); // Проверка каждые 10 сек
    for (const pos of fieldBlocks) {
      const crop = bot.blockAt(pos.offset(0, 1, 0));
      if (crop && crop.name === 'wheat' && crop.metadata === 7) {
        log(`🌾 Обнаружена спелая пшеница!`);
        return;
      }
    }
  }
}

// ==================== ОСНОВНОЙ ЦИКЛ ====================
async function run() {
  // ПОДГОТОВКА ПРИ СТАРТЕ
  log(`🚀 ПОДГОТОВКА...`);
  await takeAnyHoe();
  await takeFromSupply('water_bucket');
  await setupWater();
  
  // Берем семена один раз при старте
  await takeFromSupply('wheat_seeds', 128);
  
  log(`✅ БОТ ГОТОВ`);
  
  // ОСНОВНОЙ ЦИКЛ
  while (true) {
    try {
      log('🔄 === НАЧАЛО ЦИКЛА ===');
      
      await harvestField();      // Сбор
      await depositWheatOnly();  // Сдача пшеницы
      await depositExcessSeeds(); // Сдача лишних семян
      
      await plowField();         // Вспашка
      await plantSeeds();        // Посадка
      
      await waitForGrowth();     // Ожидание роста
      
    } catch (err) {
      log(`❌ Ошибка: ${err.message}`);
      await sleep(10000);
    }
  }
}

// ==================== СТАРТ ====================
bot.once('spawn', async () => {
  log(`🤖 ${BOT_NAME} в игре`);
  movements = new Movements(bot);
  movements.allowParkour = true;
  movements.allowSprinting = true;
  movements.canDig = false; // НЕ ЛОМАТЬ ЗАБОРЫ!
  bot.pathfinder.setMovements(movements);
  fieldBlocks = generateFieldBlocks();
  if (fieldBlocks.length === 0) {
    log(`❌ Поле не сгенерировано`);
    return;
  }
  run().catch(err => log(`Фатальная ошибка: ${err.message}`));
});

bot.on('error', err => log(`Ошибка: ${err.message}`));
bot.on('kicked', reason => log(`Кикнут: ${reason}`));
bot.on('end', () => log('Отключён'));