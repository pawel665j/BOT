const mineflayer = require('mineflayer');
const fs = require('fs');

// --- НАСТРОЙКИ УНИВЕРСАЛЬНОСТИ ---
const config = {
    host: 'localhost',
    port: 25255,
    version: '1.21.4',
    username: 'UniversalBot',
    auth: 'offline',
    delay: 30,
    startDelay: 2500,

    // ТОЧКА СТАРТА (Куда поставить угол здания)
    origin: {
        x: -22, // Введи любое X для новой карты
        y: 69,   // Введи любое Y для новой карты
        z: -17  // Введи любое Z для новой карты
    },

    // --- ЭТАЛОННЫЕ КООРДИНАТЫ (Точка привязки из твоего проекта) ---
    basePoint: {
        x: 128,
        y: 103,
        z: -222
    }
};

// Функция для пересчета координаты из абсолютной в относительную
function offset(val, axis) {
    if (axis === 'x') return config.origin.x + (val - config.basePoint.x);
    if (axis === 'y') return config.origin.y + (val - config.basePoint.y);
    if (axis === 'z') return config.origin.z + (val - config.basePoint.z);
}

// Функция для замены всех чисел в команде на смещенные координаты
function processCommand(cmd) {
    const parts = cmd.split(' ');
    const coords = cmd.match(/-?\d+/g);

    if (!coords) return cmd;

    let coordIndex = 0;
    let newCmd = cmd;

    // Находим все числа в команде и заменяем их по порядку
    const numbers = coords.map(Number);
    const newNumbers = [];

    for (let i = 0; i < numbers.length; i++) {
        const val = numbers[i];
        // Проверяем, является ли это координатой (не числом в блоке/состоянии)
        // В командах /setblock и /fill координаты идут подряд
        if (i % 3 === 0) newNumbers.push(offset(val, 'x'));
        else if (i % 3 === 1) newNumbers.push(offset(val, 'y'));
        else if (i % 3 === 2) newNumbers.push(offset(val, 'z'));
        else newNumbers.push(val);
    }

    // Заменяем все числа в строке на новые
    let result = cmd;
    for (let i = 0; i < numbers.length; i++) {
        const oldNum = numbers[i];
        const newNum = newNumbers[i];
        // Заменяем только первое вхождение (итеративно)
        const index = result.indexOf(String(oldNum));
        if (index !== -1) {
            const before = result.substring(0, index);
            const after = result.substring(index + String(oldNum).length);
            // Проверяем, что это действительно число, а не часть слова
            if (before.length > 0 && /[a-zA-Z_]/.test(before.charAt(before.length - 1))) {
                continue; // Пропускаем, если это часть названия
            }
            if (after.length > 0 && /[a-zA-Z_]/.test(after.charAt(0))) {
                continue;
            }
            result = before + String(newNum) + after;
        }
    }

    return result;
}

// --- ДАННЫЕ АРХИТЕКТУРЫ (С пересчетом координат) ---
const architecture = {
    floorsY: [103, 110, 117, 124, 131, 138, 145, 152, 159].map(y => offset(y, 'y')),
    center: { x: offset(155, 'x'), z: offset(-249, 'z') },
    bounds: {
        xMin: offset(128, 'x'), xMax: offset(180, 'x'),
        zMin: offset(-276, 'z'), zMax: offset(-222, 'z')
    },
    lighting: {
        step: 4,
        wallBlock: 'andesite_wall',
        lightBlock: 'lantern'
    }
};

let allCommands = [];

// 1. Загрузка и пересчет команд из файла
try {
    const fileCmds = fs.readFileSync('commands.txt', 'utf8')
        .split('\n')
        .map(line => line.trim())
        .filter(line => line.length > 0 && line.startsWith('/'));

    const shiftedCmds = fileCmds.map(cmd => processCommand(cmd));
    allCommands.push(...shiftedCmds);
    console.log(`✅ Загружено и смещено команд из файла: ${shiftedCmds.length}`);
} catch (err) {
    console.error('❌ Ошибка при чтении commands.txt:', err.message);
    process.exit(1);
}

// 2. ГЕНЕРАЦИЯ СИСТЕМЫ ОСВЕЩЕНИЯ
console.log('🛠 Генерация системы освещения (Премиум-размещение)...');

// Вспомогательная функция для создания массива углов
function getTowerCorners(y) {
    const yNext = y;
    const yLight = y - 1;

    const corners = [
        // СЗ Башня
        { x: offset(123, 'x'), z: offset(-218, 'z') },
        { x: offset(124, 'x'), z: offset(-217, 'z') },
        // СВ Башня
        { x: offset(185, 'x'), z: offset(-221, 'z') },
        { x: offset(181, 'x'), z: offset(-217, 'z') },
        // ЮЗ Башня
        { x: offset(123, 'x'), z: offset(-281, 'z') },
        { x: offset(124, 'x'), z: offset(-280, 'z') },
        // ЮВ Башня
        { x: offset(185, 'x'), z: offset(-281, 'z') },
        { x: offset(181, 'x'), z: offset(-277, 'z') }
    ];

    const finalCorners = [
        // СЗ Башня
        { x: offset(123, 'x'), z: offset(-221, 'z') },
        { x: offset(127, 'x'), z: offset(-217, 'z') },
        // СВ Башня
        { x: offset(185, 'x'), z: offset(-221, 'z') },
        { x: offset(181, 'x'), z: offset(-217, 'z') },
        // ЮЗ Башня
        { x: offset(123, 'x'), z: offset(-277, 'z') },
        { x: offset(127, 'x'), z: offset(-281, 'z') },
        // ЮВ Башня
        { x: offset(185, 'x'), z: offset(-277, 'z') },
        { x: offset(181, 'x'), z: offset(-281, 'z') }
    ];

    return { corners, finalCorners, yNext, yLight };
}

// Генерация освещения для всех этажей
architecture.floorsY.forEach(y => {
    if (y < offset(110, 'y')) return;

    const { finalCorners, yNext, yLight } = getTowerCorners(y);

    // Углы башен
    finalCorners.forEach(p => {
        allCommands.push(`/setblock ${p.x} ${yNext} ${p.z} ${architecture.lighting.wallBlock}`);
        allCommands.push(`/setblock ${p.x} ${yLight} ${p.z} ${architecture.lighting.lightBlock}`);
    });

    // Северная и Южная стены
    const outerZ = [offset(-220, 'z'), offset(-278, 'z')];
    for (let x = offset(132, 'x'); x <= offset(178, 'x'); x += architecture.lighting.step) {
        outerZ.forEach(z => {
            allCommands.push(`/setblock ${x} ${yNext} ${z} ${architecture.lighting.wallBlock}`);
            allCommands.push(`/setblock ${x} ${yLight} ${z} ${architecture.lighting.lightBlock}`);
        });
    }

    // Западная и Восточная стены
    const outerX = [offset(126, 'x'), offset(182, 'x')];
    for (let z = offset(-225, 'z'); z >= offset(-273, 'z'); z -= architecture.lighting.step) {
        outerX.forEach(x => {
            allCommands.push(`/setblock ${x} ${yNext} ${z} ${architecture.lighting.wallBlock}`);
            allCommands.push(`/setblock ${x} ${yLight} ${z} ${architecture.lighting.lightBlock}`);
        });
    }
});

// 3. ВНУТРЕННЕЕ ОСВЕЩЕНИЕ
console.log('🛠 Генерация внутреннего освещения (Сетчатая структура)...');

const interiorLightConfig = {
    step: 6,
    lightBlock: 'lantern',
    innerBounds: {
        xMin: architecture.bounds.xMin + 1,
        xMax: architecture.bounds.xMax - 1,
        zMin: architecture.bounds.zMin + 1,
        zMax: architecture.bounds.zMax - 1
    }
};

architecture.floorsY.forEach(yCeiling => {
    const yLight = yCeiling - 1;
    const centerX = architecture.center.x;
    const centerZ = architecture.center.z;

    const maxDeltaX = Math.max(
        Math.abs(centerX - interiorLightConfig.innerBounds.xMin),
        Math.abs(centerX - interiorLightConfig.innerBounds.xMax)
    );
    const maxDeltaZ = Math.max(
        Math.abs(centerZ - interiorLightConfig.innerBounds.zMin),
        Math.abs(centerZ - interiorLightConfig.innerBounds.zMax)
    );

    for (let dx = -maxDeltaX; dx <= maxDeltaX; dx += interiorLightConfig.step) {
        for (let dz = -maxDeltaZ; dz <= maxDeltaZ; dz += interiorLightConfig.step) {
            const targetX = centerX + dx;
            const targetZ = centerZ + dz;

            if (
                targetX >= interiorLightConfig.innerBounds.xMin &&
                targetX <= interiorLightConfig.innerBounds.xMax &&
                targetZ >= interiorLightConfig.innerBounds.zMin &&
                targetZ <= interiorLightConfig.innerBounds.zMax
            ) {
                allCommands.push(`/setblock ${targetX} ${yLight} ${targetZ} ${interiorLightConfig.lightBlock}`);
            }
        }
    }
});
console.log(`✅ Добавлено внутреннее освещение: ${architecture.floorsY.length} этажей по сетке.`);

// 4. ОСВЕЩЕНИЕ ПОДЗЕМНЫХ ЭТАЖЕЙ
console.log('🛠 Генерация освещения для подземных этажей (Y < 103)...');

const undergroundFloors = [75, 82, 89, 96].map(y => offset(y, 'y'));

undergroundFloors.forEach(yCeiling => {
    const yLight = yCeiling - 1;
    const centerX = architecture.center.x;
    const centerZ = architecture.center.z;

    for (let dx = -30; dx <= 30; dx += interiorLightConfig.step) {
        for (let dz = -30; dz <= 30; dz += interiorLightConfig.step) {
            const targetX = centerX + dx;
            const targetZ = centerZ + dz;

            if (
                targetX >= interiorLightConfig.innerBounds.xMin &&
                targetX <= interiorLightConfig.innerBounds.xMax &&
                targetZ >= interiorLightConfig.innerBounds.zMin &&
                targetZ <= interiorLightConfig.innerBounds.zMax
            ) {
                allCommands.push(`/setblock ${targetX} ${yLight} ${targetZ} ${interiorLightConfig.lightBlock}`);
            }
        }
    }
});

// 5. ГЕНЕРАЦИЯ ЛЕСТНИЦ
console.log('🛠 Строю лестницы по единой формуле: от 68 до 169...');

function buildPerfectSpiral(centerX, centerZ, startY, endY) {
    const material = 'polished_diorite_slab';

    const masterCycle = [
        {
            pts: [{ x: 1, z: 2 }, { x: 1, z: 1 }, { x: 2, z: 2 }, { x: 2, z: 1 }],
            yOff: 0, type: 'top'
        },
        {
            pts: [{ x: 1, z: 0 }, { x: 2, z: 0 }],
            yOff: 1, type: 'bottom'
        },
        {
            pts: [{ x: 1, z: -1 }, { x: 1, z: -2 }, { x: 2, z: -1 }, { x: 2, z: -2 }],
            yOff: 1, type: 'top'
        },
        {
            pts: [{ x: 0, z: -1 }, { x: 0, z: -2 }],
            yOff: 2, type: 'bottom'
        },
        {
            pts: [{ x: -1, z: -1 }, { x: -1, z: -2 }, { x: -2, z: -1 }, { x: -2, z: -2 }],
            yOff: 2, type: 'top'
        },
        {
            pts: [{ x: -1, z: 0 }, { x: -2, z: 0 }],
            yOff: 3, type: 'bottom'
        },
        {
            pts: [{ x: -1, z: 1 }, { x: -1, z: 2 }, { x: -2, z: 1 }, { x: -2, z: 2 }],
            yOff: 3, type: 'top'
        },
        {
            pts: [{ x: 0, z: 1 }, { x: 0, z: 2 }],
            yOff: 4, type: 'bottom'
        }
    ];

    let currentBaseY = startY;
    const totalHeight = endY - startY;

    while (currentBaseY < endY) {
        for (let s = 0; s < masterCycle.length; s++) {
            const step = masterCycle[s];
            const finalY = currentBaseY + step.yOff;

            if (finalY > endY) break;

            step.pts.forEach(p => {
                allCommands.push(`/setblock ${centerX + p.x} ${finalY} ${centerZ + p.z} ${material}[type=${step.type}]`);
            });
        }
        currentBaseY += 4;
    }
}

// ЦЕНТРЫ КОЛОНН (с пересчетом координат)
const staircases = [
    { cx: offset(127, 'x'), cz: offset(-277, 'z') },
    { cx: offset(181, 'x'), cz: offset(-277, 'z') },
    { cx: offset(181, 'x'), cz: offset(-221, 'z') },
    { cx: offset(127, 'x'), cz: offset(-221, 'z') },
    { cx: offset(154, 'x'), cz: offset(-249, 'z') }
];

const BOTTOM_Y = offset(68, 'y');
const TOP_Y = offset(169, 'y');

staircases.forEach((s, index) => {
    console.log(`🌀 Строю лестницу №${index + 1} от ${BOTTOM_Y} до ${TOP_Y}...`);
    buildPerfectSpiral(s.cx, s.cz, BOTTOM_Y, TOP_Y);
});

console.log(`✅ Все готово. Всего команд: ${allCommands.length}`);

// --- ЗАПУСК БОТА ---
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
    console.log(`🚀 Бот заспавнился в точке (${config.origin.x}, ${config.origin.y}, ${config.origin.z})!`);
    console.log(`🏗️ Начинаю строительство всего комплекса...`);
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

console.log('=== УНИВЕРСАЛЬНЫЙ БОТ-СТРОИТЕЛЬ ===');
console.log(`📐 Точка привязки: (${config.basePoint.x}, ${config.basePoint.y}, ${config.basePoint.z})`);
console.log(`📍 Новая позиция: (${config.origin.x}, ${config.origin.y}, ${config.origin.z})`);
console.log(`📊 Смещение: X=${config.origin.x - config.basePoint.x}, Y=${config.origin.y - config.basePoint.y}, Z=${config.origin.z - config.basePoint.z}`);