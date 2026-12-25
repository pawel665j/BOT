const mineflayer = require('mineflayer');
const { pathfinder, Movements, goals } = require('mineflayer-pathfinder');
const { plugin: collectBlockPlugin } = require('mineflayer-collectblock');
const toolPlugin = require('mineflayer-tool').plugin;
const pvpPlugin = require('mineflayer-pvp').plugin;
const { Vec3 } = require('vec3');
const fs = require('fs');

const BOT_CONFIG = {
  host: 'localhost',
  port: 12525,
  username: 'BuilderBot',
  auth: 'offline'
};

const CHEST_POS = new Vec3(12, 63, 11);
const DELAY_BETWEEN_BLOCKS = 500;

const bot = mineflayer.createBot(BOT_CONFIG);

// Загружаем плагины
bot.loadPlugin(pathfinder);
bot.loadPlugin(collectBlockPlugin);
bot.loadPlugin(toolPlugin);
bot.loadPlugin(pvpPlugin);

// ========== СИСТЕМА ЭКИПИРОВКИ (броня, меч, щит) ==========
const armorMaterialWeight = {
  'leather': 1,
  'golden': 2,
  'chainmail': 3,
  'iron': 4,
  'diamond': 5,
  'netherite': 6
};

function getArmorWeight(item) {
  if (!item || !item.name) return 0;
  for (const [material, weight] of Object.entries(armorMaterialWeight)) {
    if (item.name.includes(material)) return weight;
  }
  return 0;
}

function getSwordDamage(item) {
  if (!item || !item.name.includes('sword')) return 0;
  if (item.name.includes('diamond')) return 7;
  if (item.name.includes('iron')) return 6;
  if (item.name.includes('stone')) return 5;
  if (item.name.includes('golden')) return 4;
  if (item.name.includes('wooden')) return 4;
  return 3;
}

async function equipBestArmor() {
  const armorTypes = [
    { type: 'helmet', slot: 'head' },
    { type: 'chestplate', slot: 'torso' },
    { type: 'leggings', slot: 'legs' },
    { type: 'boots', slot: 'feet' }
  ];
  for (const armor of armorTypes) {
    const items = bot.inventory.items().filter(item => item.name.includes(armor.type));
    if (items.length === 0) continue;
    const best = items.sort((a, b) => getArmorWeight(b) - getArmorWeight(a))[0];
    try {
      await bot.equip(best, armor.slot);
      console.log(`🛡️ Экипировано: ${best.name}`);
    } catch (err) {}
  }
}

async function equipBestSword() {
  const swords = bot.inventory.items().filter(i => i.name.includes('sword'));
  if (swords.length === 0) return;
  const best = swords.sort((a, b) => getSwordDamage(b) - getSwordDamage(a))[0];
  await bot.equip(best, 'hand');
  console.log(`⚔️ Экипирован меч: ${best.name}`);
}

async function equipShield() {
  const shield = bot.inventory.items().find(i => i.name.includes('shield'));
  if (shield) {
    await bot.equip(shield, 'off-hand');
    console.log(`🛡️ Экипирован щит`);
  }
}

async function equipBestGear() {
  await equipBestArmor();
  await equipBestSword();
  await equipShield();
}

// ========== ПОЛУЧЕНИЕ ИНСТРУМЕНТА ИЗ СУНДУКА ==========
async function getToolFromChest(toolType) {
  const chestBlock = bot.blockAt(CHEST_POS);
  if (!chestBlock || chestBlock.name !== 'chest') return false;
  try {
    const chest = await bot.openContainer(chestBlock);
    const tool = chest.containerItems().find(item => item.name.includes(toolType));
    if (tool) {
      await chest.withdraw(tool.type, null, 1);
      await chest.close();
      console.log(`🛠️ Взял ${tool.name} из сундука`);
      return true;
    }
    await chest.close();
  } catch (err) {}
  return false;
}

// ========== ДОБЫЧА БЛОКА С ПРОВЕРКОЙ ИНСТРУМЕНТА ==========
async function mineBlockSmart(block) {
  if (!block) return false;
  
  // Проверяем, есть ли подходящий инструмент для этого блока
  let hasTool = false;
  try {
    // Пробуем экипировать инструмент
    await bot.tool.equipForBlock(block, { requireHarvest: true });
    hasTool = true;
  } catch (err) {
    // Нет инструмента – пытаемся взять из сундука
    console.log(`⚠️ Нет инструмента для ${block.name}. Ищу в сундуке...`);
    let neededTool = 'pickaxe'; // по умолчанию
    if (block.name.includes('dirt') || block.name.includes('grass') || block.name.includes('sand')) neededTool = 'shovel';
    if (block.name.includes('log') || block.name.includes('wood')) neededTool = 'axe';
    const got = await getToolFromChest(neededTool);
    if (!got) {
      console.log(`❌ Нет ${neededTool} ни в инвентаре, ни в сундуке. Добыть ${block.name} невозможно.`);
      return false;
    }
    // Пробуем снова после получения инструмента
    try {
      await bot.tool.equipForBlock(block, { requireHarvest: true });
    } catch (err2) {
      console.log(`❌ Всё равно нет инструмента для ${block.name}`);
      return false;
    }
  }
  
  console.log(`⛏️ Добываю ${block.name}`);
  try {
    await bot.collectBlock.collect(block);
    console.log(`✅ Добыл ${block.name}`);
    return true;
  } catch (err) {
    console.log(`❌ Ошибка добычи: ${err.message}`);
    return false;
  }
}

// ========== ЗАЩИТА ОТ МОБОВ ==========
const hostileMobs = [
  'zombie', 'skeleton', 'spider', 'creeper', 'enderman',
  'witch', 'pillager', 'vindicator', 'ravager', 'evoker',
  'husk', 'stray', 'phantom', 'drowned', 'guardian'
];

function guardHostileMobs() {
  const entity = bot.nearestEntity(e => 
    hostileMobs.includes(e.name) && 
    e.position.distanceTo(bot.entity.position) < 16 &&
    e.position.distanceTo(bot.entity.position) > 1
  );
  if (entity && !bot.pvp.target) {
    console.log(`⚔️ Атакую: ${entity.name}`);
    bot.pvp.attack(entity);
    return true;
  }
  return false;
}

// ========== АВТОПОДБОР ПРЕДМЕТОВ ==========
bot.on('entitySpawn', (entity) => {
  if (entity.name === 'item' && entity.position.distanceTo(bot.entity.position) <= 5) {
    setTimeout(() => {
      bot.collectBlock.collect(entity).catch(() => {});
    }, 200);
  }
});

// ========== ПОЛУЧЕНИЕ БЛОКА (сундук -> добыча) ==========
async function obtainBlock(blockName, timeoutMs = 60000) {
  const cleanName = blockName.replace('minecraft:', '');
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    // 1. Сундук
    const chestBlock = bot.blockAt(CHEST_POS);
    if (chestBlock && chestBlock.name === 'chest') {
      try {
        const chest = await bot.openContainer(chestBlock);
        const item = chest.containerItems().find(i => i.name === cleanName);
        if (item && item.count > 0) {
          await chest.withdraw(item.type, null, 1);
          await chest.close();
          console.log(`✅ Взял ${cleanName} из сундука`);
          return true;
        }
        await chest.close();
      } catch (err) {}
    }
    // 2. Добыча
    const blockType = bot.registry.blocksByName[cleanName];
    if (blockType) {
      const block = bot.findBlock({ matching: blockType.id, maxDistance: 32 });
      if (block) {
        if (await mineBlockSmart(block)) return true;
      }
    }
    console.log(`😴 Жду ${cleanName}...`);
    await new Promise(r => setTimeout(r, 5000));
  }
  return false;
}

// ========== ПОСТАНОВКА БЛОКА ==========
async function placeBlockAt(targetPos, blockName) {
  // Проверка мобов рядом
  const nearby = bot.nearestEntity(e => hostileMobs.includes(e.name) && e.position.distanceTo(bot.entity.position) < 10);
  if (nearby && !bot.pvp.target) {
    console.log(`⚠️ Моб рядом: ${nearby.name}, защищаюсь!`);
    await bot.pvp.attack(nearby);
    await new Promise(r => setTimeout(r, 2000));
  }

  const cleanName = blockName.replace('minecraft:', '');
  const item = bot.registry.itemsByName[cleanName];
  if (!item) return false;
  const itemId = item.id;

  if (bot.inventory.count(itemId) === 0) {
    const got = await obtainBlock(cleanName, 120000);
    if (!got) return false;
  }

  const slot = bot.inventory.findInventoryItem(itemId);
  if (!slot) return false;
  bot.setQuickBarSlot(slot);

  console.log(`🚶 Иду к ${targetPos}`);
  await bot.pathfinder.goto(new goals.GoalBlock(targetPos.x, targetPos.y, targetPos.z));

  const directions = [
    new Vec3(0, -1, 0), new Vec3(0, 1, 0),
    new Vec3(-1, 0, 0), new Vec3(1, 0, 0),
    new Vec3(0, 0, -1), new Vec3(0, 0, 1)
  ];
  for (const dir of directions) {
    const refBlock = bot.blockAt(targetPos.plus(dir));
    if (refBlock && refBlock.name !== 'air' && refBlock.name !== 'water') {
      try {
        await bot.placeBlock(refBlock, dir.scaled(-1));
        console.log(`✅ Поставил ${cleanName}`);
        return true;
      } catch (err) {}
    }
  }
  console.log(`⚠️ Не могу поставить ${cleanName} – нет опоры`);
  return false;
}

// ========== НОЧНОЙ СОН ==========
async function sleepAtNight() {
  while (true) {
    const time = bot.time.timeOfDay;
    if (time > 13000 && time < 24000 && !bot.sleeping) {
      const bed = bot.findBlock({ matching: ['white_bed', 'red_bed', 'bed'], maxDistance: 10 });
      if (bed) {
        console.log('🌙 Ночь, ложусь спать...');
        try {
          await bot.sleep(bed);
          await new Promise(r => setTimeout(r, 11000));
          await bot.wake();
          console.log('☀️ Проснулся!');
        } catch (err) {}
      } else {
        await new Promise(r => setTimeout(r, 20000));
      }
    } else {
      await new Promise(r => setTimeout(r, 20000));
    }
  }
}

// ========== ГЛАВНЫЙ ПОТОК ==========
bot.once('spawn', async () => {
  console.log('✅ Бот в мире! Загружаю план...');
  const movements = new Movements(bot);
  movements.allowParkour = true;
  movements.canDig = true;
  bot.pathfinder.setMovements(movements);

  // Экипируем всё лучшее
  await equipBestGear();

  // Защита от мобов
  setInterval(() => {
    if (!bot.pvp.target && !bot.sleeping) guardHostileMobs();
  }, 2000);

  // Сон
  sleepAtNight();

  // Читаем план
  let planLines;
  try {
    const content = fs.readFileSync('plan.txt', 'utf8');
    planLines = content.split('\n').map(l => l.trim()).filter(l => l && !l.startsWith('#'));
  } catch (err) {
    console.log('❌ Нет plan.txt');
    return;
  }

  // Бесконечный цикл
  while (true) {
    let allDone = true;
    for (const line of planLines) {
      const [x, y, z, blockName] = line.split(' ');
      const targetPos = new Vec3(parseInt(x), parseInt(y), parseInt(z));
      console.log(`\n🔨 Задача: ${blockName} на ${targetPos}`);
      const success = await placeBlockAt(targetPos, blockName);
      if (!success) allDone = false;
      await new Promise(r => setTimeout(r, DELAY_BETWEEN_BLOCKS));
    }
    if (allDone) {
      console.log('🎉 ВСЁ ПОСТРОЕНО! Бот ждёт...');
      await new Promise(r => setTimeout(r, 30000));
    } else {
      console.log('🔄 Повтор через 10 секунд...');
      await new Promise(r => setTimeout(r, 10000));
    }
  }
});

bot.on('error', console.error);
bot.on('end', reason => console.log(`🔚 Отключён: ${reason}`));