const mineflayer = require('mineflayer');
const { pathfinder, Movements, goals } = require('mineflayer-pathfinder');
const { Vec3 } = require('vec3');

const config = {
  host: 'localhost',
  port: 12525,
  username: 'BakerBot',
  version: '1.21.4'
};

const bot = mineflayer.createBot(config);
bot.loadPlugin(pathfinder);

// Координаты
const wheatChestPos = new Vec3(-8, 68, 2);
const craftingTablePos = new Vec3(-6, 68, 6);
const breadChestPos = new Vec3(-7, 68, 14);

let isWorking = false;

bot.on('spawn', async () => {
  console.log('Бот появился');
  
  // Настройки движения
  const movements = new Movements(bot);
  movements.allowParkour = true;
  bot.pathfinder.setMovements(movements);
  
  // Запускаем цикл
  mainLoop();
});

async function mainLoop() {
  while (true) {
    if (isWorking) {
      await sleep(1000);
      continue;
    }
    
    try {
      isWorking = true;
      
      console.log('--- Цикл ---');
      
      // 1. Сдаём хлеб если есть
      await depositBread();
      
      // 2. Берём пшеницу
      await takeWheat();
      
      // 3. Крафтим хлеб если есть 3+ пшеницы
      await craftBreadIfPossible();
      
      // 4. Сдаём хлеб
      await depositBread();
      
      isWorking = false;
      await sleep(3000);
      
    } catch (err) {
      console.log('Ошибка:', err.message);
      isWorking = false;
      await sleep(5000);
    }
  }
}

async function sleep(ms) {
  return new Promise(resolve => setTimeout(resolve, ms));
}

async function goTo(pos) {
  try {
    await bot.pathfinder.goto(new goals.GoalNear(pos.x, pos.y, pos.z, 1));
    return true;
  } catch (err) {
    console.log('Не могу пройти:', err.message);
    return false;
  }
}

async function takeWheat() {
  if (!await goTo(wheatChestPos)) return;
  await sleep(500);
  
  const chestBlock = bot.blockAt(wheatChestPos);
  if (!chestBlock || !chestBlock.name.includes('chest')) {
    console.log('Сундук с пшеницей не найден');
    return;
  }
  
  const chest = await bot.openContainer(chestBlock);
  for (let item of chest.containerItems()) {
    if (item.name === 'wheat') {
      await chest.withdraw(item.type, null, item.count);
      console.log(`Взял ${item.count} пшеницы`);
    }
  }
  chest.close();
}

async function depositBread() {
  if (!await goTo(breadChestPos)) return;
  await sleep(500);
  
  const chestBlock = bot.blockAt(breadChestPos);
  if (!chestBlock || !chestBlock.name.includes('chest')) {
    console.log('Сундук для хлеба не найден');
    return;
  }
  
  const chest = await bot.openContainer(chestBlock);
  for (let item of bot.inventory.items()) {
    if (item.name === 'bread') {
      await chest.deposit(item.type, null, item.count);
      console.log(`Сдал ${item.count} хлеба`);
    }
  }
  chest.close();
}

async function craftBreadIfPossible() {
  // Считаем пшеницу
  let wheatCount = 0;
  for (let item of bot.inventory.items()) {
    if (item.name === 'wheat') wheatCount += item.count;
  }
  
  if (wheatCount < 3) {
    console.log(`Пшеницы мало: ${wheatCount}`);
    return;
  }
  
  if (!await goTo(craftingTablePos)) return;
  await sleep(500);
  
  const tableBlock = bot.blockAt(craftingTablePos);
  if (!tableBlock || tableBlock.name !== 'crafting_table') {
    console.log('Верстак не найден');
    return;
  }
  
  const table = await bot.openContainer(tableBlock);
  const recipe = bot.recipesFor('bread')[0];
  
  if (!recipe) {
    console.log('Рецепт хлеба не найден');
    table.close();
    return;
  }
  
  const crafts = Math.floor(wheatCount / 3);
  await table.craft(recipe, null, crafts);
  console.log(`Скрафтил ${crafts} хлеба`);
  table.close();
}

bot.on('error', (err) => console.log('Ошибка бота:', err.message));
bot.on('kicked', (reason) => console.log('Кикнут:', reason));