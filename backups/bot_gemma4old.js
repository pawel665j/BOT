const mineflayer = require('mineflayer');
const fs = require('fs');

// --- НАСТРОЙКИ ---
const config = {
    host: 'localhost',
    port: 25255,
    version: '1.21.4',
    username: 'SuperBot',
    auth: 'offline',
    delay: 660, // Задержка между командами в мс (чуть увеличил для безопасности)
    startDelay: 3000 // Задержка перед первой командой после спавна
};

// Чтение команд из файла
let commands = [];
try {
    commands = fs.readFileSync('commands.txt', 'utf8')
        .split('\n')
        .map(line => line.trim())
        .filter(line => line.length > 0 && line.startsWith('/'));
    console.log(`✅ Загружено команд: ${commands.length}`);
} catch (err) {
    console.error('❌ Ошибка при чтении commands.txt:', err.message);
    process.exit(1);
}

const bot = mineflayer.createBot({
    host: config.host,
    port: config.port,
    version: config.version,
    username: config.username,
    auth: config.auth
});

let commandIndex = 0;

function sendNextCommand() {
    if (commandIndex < commands.length) {
        const cmd = commands[commandIndex];

        // Проверяем, не кикнули ли бота перед отправкой
        if (!bot.entity) {
            console.log('⚠️ Бот не в мире, остановка рассылки.');
            return;
        }

        console.log(`[${commandIndex + 1}/${commands.length}] Отправка: ${cmd}`);
        bot.chat(cmd);

        commandIndex++;
        setTimeout(sendNextCommand, config.delay);
    } else {
        console.log('✅ Все команды выполнены. Бот отключается через 2 секунды...');
        setTimeout(() => bot.quit(), 2000);
    }
}

// ВАЖНО: Используем 'spawn' вместо 'login'
bot.on('spawn', () => {
    console.log('🚀 Бот заспавнился в мире! Старт через несколько секунд...');
    setTimeout(sendNextCommand, config.startDelay);
});

bot.on('message', (jsonMsg) => {
    const msg = jsonMsg.toString();
    // Логируем ошибки от сервера (права, синтаксис и т.д.)
    if (msg.toLowerCase().includes('unknown') ||
        msg.toLowerCase().includes('error') ||
        msg.toLowerCase().includes('прав') ||
        msg.toLowerCase().includes('permission')) {
        console.log('⚠️ Ответ сервера:', msg);
    }
});

bot.on('error', err => console.error('❌ Ошибка Mineflayer:', err.message));
bot.on('kicked', reason => console.log('⚠️ Бот был кикнут. Причина:', reason));
