const mineflayer = require('mineflayer');
const fs = require('fs');

// --- НАСТРОЙКИ ---
const config = {
    host: 'localhost',
    port: 25255,
    version: '1.21.4',
    username: 'SuperBot',
    auth: 'offline',
    delay: 500,
    startDelay: 2500
};

// --- ДАННЫЕ АРХИТЕКТУРЫ (Для программных этапов) ---
const architecture = {
    floorsY: [71, 78, 85, 92, 99, 106, 113, 120, 127],   // было [103,110,117,...] минус 32
    center: { x: 155, z: -249 },
    bounds: { xMin: 128, xMax: 180, zMin: -276, zMax: -222 },
    lighting: {
        step: 4,
        wallBlock: 'andesite_wall',
        lightBlock: 'lantern'
    }
};

let allCommands = []; // Общая очередь всех команд

// 1. Загрузка базовых команд из файла
try {
    const fileCmds = fs.readFileSync('commandsV2.txt', 'utf8')
        .split('\n')
        .map(line => line.trim())
        .filter(line => line.length > 0 && line.startsWith('/'));
    allCommands.push(...fileCmds);
    console.log(`✅ Загружено базовых команд из файла: ${fileCmds.length}`);
} catch (err) {
    console.error('❌ Ошибка при чтении commands.txt:', err.message);
    process.exit(1);
}

// 2. ГЕНЕРАЦИЯ ЭТАПА 7: ОСВЕЩЕНИЕ (ФИНАЛЬНАЯ ВЕРСИЯ)
console.log('🛠 Генерация системы освещения (Премиум-размещение)...');
architecture.floorsY.forEach(y => {
    // ИГНОРИРУЕМ всё, что ниже 78 (было 110), чтобы фонари не были на полу
    if (y < 78) return;

    const yNext = y ; // Опора будет здесь

    // --- УГЛЫ БАШЕН (По 2 фонаря вокруг обсидианового ребра, снаружи) ---
    // Обсидианы стоят в точках: (124, -218), (184, -218), (124, -280), (184, -280)
    const towerCorners = [
        { x: 123, z: -218 }, { x: 124, z: -217 }, // СЗ угол (снаружи обсидиана)
        { x: 185, z: -221 }, { x: 181, z: -217 }, // СВ угол
        { x: 123, z: -281 }, { x: 124, z: -280 }, // ЮЗ угол (смещение по Z) -> исправлено ниже
        { x: 185, z: -281 }, { x: 181, z: -277 }  // ЮВ угол
    ];

    /// Точные центры внешних граней 7x7 башен (снаружи обсидианового ребра)
const finalCorners = [
    // СЗ Башня (X: 124-130, Z: -218 to -224)
    { x: 123, z: -221 }, // Центр западной грани (снаружи)
    { x: 127, z: -217 }, // Центр северной грани (снаружи)
    
    // СВ Башня (X: 178-184, Z: -218 to -224)
    { x: 185, z: -221 }, // Центр восточной грани (снаружи)
    { x: 181, z: -217 }, // Центр северной грани (снаружи)
    
    // ЮЗ Башня (X: 124-130, Z: -280 to -274)
    { x: 123, z: -277 }, // Центр западной грани (снаружи)
    { x: 127, z: -281 }, // Центр южной грани (снаружи)
    
    // ЮВ Башня (X: 178-184, Z: -280 to -274)
    { x: 185, z: -277 }, // Центр восточной грани (снаружи)
    { x: 181, z: -281 }  // Центр южной грани (снаружи)
];
    finalCorners.forEach(p => {
    allCommands.push(`/setblock ${p.x} ${yNext} ${p.z} ${architecture.lighting.wallBlock}`); // Опора сверху (y + 1)
    allCommands.push(`/setblock ${p.x} ${y-1} ${p.z} ${architecture.lighting.lightBlock}`);    // Фонарь на уровне пола (y), висит на заборе
});

    // --- СТЕНЫ (Только между башнями, чтобы не заменять гранит башен) ---
    // Координаты внешней стороны стен: Z=-220 и -278 / X=126 и 182

    // Северная и Южная стены: X от 131 до 177 (пропуск башен по краям)
const outerZ = [-220, -278];
for (let x = 132; x <= 178; x += architecture.lighting.step) {
    outerZ.forEach(z => {
        allCommands.push(`/setblock ${x} ${yNext} ${z} ${architecture.lighting.wallBlock}`);
        allCommands.push(`/setblock ${x} ${y-1} ${z} ${architecture.lighting.lightBlock}`); // ИСПРАВЛЕНО: было ${y}
    });
}

// Западная и Восточная стены: Z от -225 до -273 (пропуск башен по краям)
const outerX = [126, 182];
for (let z = -225; z >= -273; z -= architecture.lighting.step) {
    outerX.forEach(x => {
        allCommands.push(`/setblock ${x} ${yNext} ${z} ${architecture.lighting.wallBlock}`);
        allCommands.push(`/setblock ${x} ${y-1} ${z} ${architecture.lighting.lightBlock}`); // ИСПРАВЛЕНО: было ${y}
    });
}
});


const bot = mineflayer.createBot({
    host: config.host,
    port: config.port,
    version: config.version,
    username: config.username,
    auth: config.auth
});

let commandIndex = 0;

function sendNextCommand() {
    if (commandIndex < allCommands.length) {
        const cmd = allCommands[commandIndex];

        if (!bot.entity) {
            console.log('⚠️ Бот не в мире, остановка рассылки.');
            return;
        }

        console.log(`[${commandIndex + 1}/${allCommands.length}] Отправка: ${cmd}`);
        bot.chat(cmd);

        commandIndex++;
        setTimeout(sendNextCommand, config.delay);
    } else {
        console.log('✅ Весь проект завершен! Бот отключается через 2 секунды...');
        setTimeout(() => bot.quit(), 2000);
    }
}

bot.on('spawn', () => {
    console.log('🚀 Бот заспавнился! Начинаю строительство всего комплекса...');
    setTimeout(sendNextCommand, config.startDelay);
});

bot.on('message', (jsonMsg) => {
    const msg = jsonMsg.toString();
    if (msg.toLowerCase().includes('unknown') || msg.toLowerCase().includes('error') ||
        msg.toLowerCase().includes('прав') || msg.toLowerCase().includes('permission')) {
        console.log('⚠️ Ответ сервера:', msg);
    }
});

bot.on('error', err => console.error('❌ Ошибка Mineflayer:', err.message));
bot.on('kicked', reason => console.log('⚠️ Бот был кикнут. Причина:', reason));