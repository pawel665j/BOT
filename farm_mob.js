const mineflayer = require('mineflayer');
const fs = require('fs');

// --- КОНФИГУРАЦИЯ ---
const config = {
    host: 'localhost',
    port: 25255,
    version: '1.21.4',
    username: 'Farm_mob',
    auth: 'offline',
    delay: 200,        // Задержка между командами (увеличена для стабильности)
    startDelay: 2500   // Пауза после захода на сервер
};

const building = {
    x1: 126, x2: 182,
    z1: -278, z2: -218,
    floorsY: [179, 183, 187, 191, 195, 199, 203],
    material: "polished_andesite",
    waitAfterBuild: 50000, // Ожидание после постройки (50 сек)
    cycleRemoveWait: 60000, // Ждать перед удалением/восстановлением (1 мин)
    cycleRestoreWait: 2000   // Пауза между удалением и восстановлением (2 сек)
};

const bot = mineflayer.createBot({
    host: config.host,
    port: config.port,
    username: config.username,
    version: config.version,
    auth: config.auth
});

// Функция отправки команд с задержкой
async function sendCommands(commands) {
    for (const cmd of commands) {
        bot.chat(cmd);
        await new Promise(resolve => setTimeout(resolve, config.delay));
    }
}

bot.once('spawn', async () => {
    console.log(`✅ Бот ${config.username} зашел на сервер!`);

    // 1. Стартовая пауза
    console.log(`⏳ Ожидание старта: ${config.startDelay}ms...`);
    await new Promise(resolve => setTimeout(resolve, config.startDelay));

    // 2. СТРОИТЕЛЬСТВО (по файлу)
    try {
        if (!fs.existsSync('commands3.txt')) {
            throw new Error('Файл commands3.txt не найден!');
        }

        const fileCmds = fs.readFileSync('commands3.txt', 'utf8')
            .split(/\r?\n/)
            .map(line => line.trim())
            .filter(line => line.length > 0 && line.startsWith('/'));

        if (fileCmds.length === 0) {
            throw new Error('Файл commands3.txt пуст или не содержит валидных команд!');
        }

        console.log(`🛠️ Начинаю полноценную постройку... Команд: ${fileCmds.length}`);
        await sendCommands(fileCmds);
        console.log('✅ Здание полностью построено по файлу!');
    } catch (err) {
        console.error(`❌ ОШИБКА СТРОИТЕЛЬСТВА: ${err.message}`);
        return; // Останавливаем всё, если база не построена
    }

    // 3. ПАУЗА ПОСЛЕ ПОСТРОЙКИ (50 секунд)
    console.log(`⏳ Ожидание перед началом цикла перекрытий: ${building.waitAfterBuild / 1000} сек...`);
    await new Promise(resolve => setTimeout(resolve, building.waitAfterBuild));

    // 4. БЕСКОНЕЧНЫЙ ЦИКЛ ПЕРЕКРЫТИЙ
    startFloorCycle();
});

async function startFloorCycle() {
    console.log('🚀 Цикл управления перекрытиями запущен!');
    while (true) {
        try {
            // 1. ПЕРЕКРЫТИЯ СТОЯТ (Ждем 50 секунд)
            // Здание уже построено, плиты на месте. Просто ждем.
            console.log(`⏳ Перекрытия установлены. Ждем ${building.waitAfterBuild / 1000} сек перед удалением...`);
            await new Promise(resolve => setTimeout(resolve, building.waitAfterBuild));

            // 2. УДАЛЕНИЕ перекрытий
            console.log("🕒 Действие: УДАЛЕНИЕ перекрытий...");
            const deleteCmds = building.floorsY.map(y =>
                `/fill ${building.x1} ${y} ${building.z1} ${building.x2} ${y} ${building.z2} air`
            );
            await sendCommands(deleteCmds);

            // 3. ПРОСТРАНСТВО ПУСТО (Ждем 2 секунды)
            console.log(`⏳ Пространство пусто. Ждем ${building.cycleRestoreWait / 1000} сек перед восстановлением...`);
            await new Promise(resolve => setTimeout(resolve, building.cycleRestoreWait));

            // 4. ВОССТАНОВЛЕНИЕ перекрытий
            console.log("🕒 Действие: ВОССТАНОВЛЕНИЕ перекрытий...");
            const restoreCmds = building.floorsY.map(y =>
                `/fill ${building.x1} ${y} ${building.z1} ${building.x2} ${y} ${building.z2} ${building.material}`
            );
            await sendCommands(restoreCmds);

            console.log('✅ Цикл завершен. Перекрытия снова на месте.');

        } catch (e) {
            console.error("❌ Ошибка в цикле:", e);
            await new Promise(resolve => setTimeout(resolve, 5000));
        }
    }
}


bot.on('kicked', console.log);
bot.on('error', console.log);

